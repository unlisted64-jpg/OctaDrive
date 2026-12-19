"""Session-scoped door permissions. No fallback to the vehicle owner's MG token."""

import asyncio
import hashlib
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime
from time import monotonic

from saic_ismart_client_ng.api.vehicle.windows.schema import DoorWindowsAction

from .direct import PRIVATE_REQUEST, live_details

ACTIONS = ("lock", "unlock")
OWNER_COMMANDS = {
    "start_ac": ("control_climate", {"fan_speed": 2, "ac_on": True, "temperature_idx": 8}),
    "stop_ac": ("stop_ac", {}),
    "ventilate": ("start_ac_blowing", {}),
    "defrost": ("start_front_defrost", {}),
    "rear_on": ("control_rear_window_heat", {"enable": True}),
    "rear_off": ("control_rear_window_heat", {"enable": False}),
    "wheel_on": ("control_heated_steering_wheel", {"enable": True}),
    "wheel_off": ("control_heated_steering_wheel", {"enable": False}),
    "start_charge": ("control_charging", {"stop_charging": False}),
    "stop_charge": ("control_charging", {"stop_charging": True}),
    "close_windows": ("control_door_windows", {"action": DoorWindowsAction.CLOSE}),
    "read_details": ("get_vehicle_status", {}),
}
CONFIRM_SECONDS = 45
COOLDOWN_SECONDS = 30


@dataclass(frozen=True)
class DoorRequest:
    vehicle: str
    action: str
    nonce: str
    expires: float
    grant: str
    owner: bool = False

    def still_allowed(self, target, uid):
        if self.owner:
            return (
                self.vehicle == target.handle
                and monotonic() < self.expires
                and not target.paused
            )
        # Re-granting access must never revive a pending unlock.
        return (
            self.vehicle == target.handle
            and monotonic() < self.expires
            and target.grants.get(uid) == self.grant
            and monotonic() < target.grant_expiry.get(uid, 0)
        )


def available(session):
    return bool(session and not session.closed and session.api and session.api.is_logged_in)


def personal(actor, browser):
    return bool(browser and available(actor) and actor.browser == browser)


def authorized(actor, target, uid, browser):
    return (
        personal(actor, browser)
        and available(target)
        and target.owner_verified
        and target.vin
        and not target.paused
        and monotonic() < target.grant_expiry.get(uid, 0)
        and uid in target.grants
    )


def viewer_key(target, uid):
    return hashlib.sha256((target.handle + uid).encode()).hexdigest()


def add_door_controls(car, target, actor, data, uid, browser, users):
    """Expose only labels and opaque handles. Never send VINs or session IDs."""
    if target.driver_only:
        car["driverOnly"] = True
    if not available(target) or not target.owner_verified:
        if data["owner"] == uid:
            car["controlReason"] = (
                "MG owner authorisation is unavailable. Check the MG account connection."
            )
        return
    if data["owner"] == uid and not personal(target, browser):
        car["controlReason"] = (
            "MG is connected in another Home Assistant session. Reconnect MG from this device to enable controls."
        )
    if data["owner"] == uid and personal(target, browser):
        car["paused"] = target.paused
        if not target.paused:
            car["commands"] = [
                key
                for key, (method, _) in OWNER_COMMANDS.items()
                if callable(getattr(target.api, method, None))
            ]
        car["activity"] = [
            {
                "time": when,
                "driver": users.get(driver, "Former driver"),
                "action": action,
                "result": result,
            }
            for when, driver, action, result in target.history
        ]
        car["drivers"] = [
            {
                "key": viewer_key(target, user),
                "name": users[user],
                "allowed": user in target.grants
                and target.grant_expiry.get(user, 0) > monotonic(),
            }
            for user in data["viewers"]
            if user in users
        ]
    if (actor is target and personal(target, browser) and not target.paused) or authorized(
        actor, target, uid, browser
    ):
        car["doors"] = True
    if "drivers" in car or "doors" in car:
        car["target"] = target.handle


async def handle_door_request(payload, actor, target, data, uid, browser):
    denied = {"status": "denied"}
    if (
        not personal(actor, browser)
        or not available(target)
        or not target.owner_verified
        or not target.vin
        or target.handle != payload.get("target")
        or uid not in data["viewers"]
    ):
        return denied
    operation = payload.get("action")
    owner = actor is target and uid == data["owner"]
    if operation in ("pause", "resume") and owner:
        target.paused = operation == "pause"
        target.handle = secrets.token_urlsafe()
        target.grants.clear()
        target.grant_expiry.clear()
        target.challenge = None
        target.history.appendleft((datetime.now(UTC).isoformat(), uid, operation, "updated"))
        return {"status": "updated"}
    if target.paused:
        return denied
    if operation in ("grant", "revoke"):
        if actor is not target or uid != data["owner"]:
            return denied
        for viewer in data["viewers"]:
            if viewer_key(target, viewer) == payload.get("driver"):
                target.grants.pop(viewer, None)
                target.grant_expiry.pop(viewer, None)
                if operation == "grant":
                    minutes = payload.get("minutes", 60)
                    if type(minutes) is not int or minutes not in (15, 30, 60, 1440):
                        return denied
                    target.grants[viewer] = secrets.token_hex(16)
                    target.grant_expiry[viewer] = monotonic() + minutes * 60
                target.history.appendleft(
                    (datetime.now(UTC).isoformat(), viewer, operation, "updated")
                )
                return {"status": "updated"}
        return denied

    door = payload.get("door")
    if not isinstance(door, str):
        return denied
    owner_command = owner and (door in OWNER_COMMANDS or door in ACTIONS)
    if not owner_command and (
        door not in ACTIONS or not authorized(actor, target, uid, browser)
    ):
        return denied
    if owner_command and door in OWNER_COMMANDS:
        method, _ = OWNER_COMMANDS[door]
        if not callable(getattr(actor.api, method, None)):
            return {"status": "unsupported"}
    if operation == "prepare":
        nonce = secrets.token_urlsafe()
        actor.challenge = DoorRequest(
            target.handle,
            door,
            nonce,
            monotonic() + CONFIRM_SECONDS,
            target.grants.get(uid, ""),
            owner and (door not in ACTIONS or uid not in target.grants),
        )
        return {"status": "confirm", "nonce": nonce}

    challenge, actor.challenge = actor.challenge, None
    if (
        operation != "confirm"
        or not challenge
        or not challenge.still_allowed(target, uid)
        or challenge.action != door
        or challenge.nonce != payload.get("nonce")
    ):
        return denied
    result = await _send_door_request(challenge, actor, target, uid, browser)
    if challenge.vehicle == target.handle and door != "read_details":
        target.history.appendleft((datetime.now(UTC).isoformat(), uid, door, result["status"]))
    return result


async def _send_door_request(challenge, actor, target, uid, browser):
    if actor.busy or target.busy or monotonic() < max(actor.next_action, target.next_action):
        return {"status": "wait"}
    actor.busy = target.busy = True
    actor.next_action = target.next_action = monotonic() + COOLDOWN_SECONDS
    token = PRIVATE_REQUEST.set(True)
    api, vin = actor.api, target.vin
    dispatched = False
    try:
        async with asyncio.timeout(35):
            vehicles = (await api.vehicle_list()).vinList
            shared = actor is not target
            if not any(v.vin == vin and v.isSubaccount is shared for v in vehicles):
                return {"status": "mg_access"}
            # The owner could have revoked access while we waited for MG.
            if (
                actor.api is not api
                or target.vin != vin
                or not challenge.still_allowed(target, uid)
                or not personal(actor, browser)
                or not available(target)
                or (
                    shared
                    and challenge.action in ACTIONS
                    and not authorized(actor, target, uid, browser)
                )
            ):
                return {"status": "denied"}
            kwargs = {}
            if challenge.action in OWNER_COMMANDS:
                if shared:
                    return {"status": "denied"}
                method, kwargs = OWNER_COMMANDS[challenge.action]
                command = getattr(api, method, None)
                if not callable(command):
                    return {"status": "unsupported"}
            else:
                command = api.lock_vehicle if challenge.action == "lock" else api.unlock_vehicle
            dispatched = True
            result = await command(vin, **kwargs)
            if challenge.action == "read_details" and result is not None:
                if not personal(actor, browser) or not challenge.still_allowed(target, uid):
                    return {"status": "denied"}
                return {"status": "reported", **live_details(result)}
            if result is None or getattr(result, "failureType", None) not in (None, 0):
                return {"status": "unknown"}
            return {"status": "submitted"}
    except Exception:  # noqa: BLE001 - never log the raw vehicle response
        # Never retry a door command on an ambiguous response.
        return {"status": "unknown" if dispatched else "unavailable"}
    finally:
        PRIVATE_REQUEST.reset(token)
        actor.busy = target.busy = False
