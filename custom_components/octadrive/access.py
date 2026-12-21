"""Owner controls and time-limited sharing. Each driver uses their own MG session."""

import asyncio
import hashlib
import re
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, time
from time import monotonic

from saic_ismart_client_ng.api.vehicle.climate import HeatedSeat
from saic_ismart_client_ng.api.vehicle.windows.schema import DoorWindowsAction
from saic_ismart_client_ng.api.vehicle_charging import (
    ChargeCurrentLimitCode,
    ScheduledChargingMode,
    TargetBatteryCode,
)

from .direct import PRIVATE_REQUEST, charge_details, live_details, vehicle_capabilities

ACTIONS = ("lock", "unlock")
REPORTS = {"read_details": live_details, "read_charge": charge_details}
OWNER_COMMANDS = {
    "start_ac": ("start_ac", {"temperature_idx": 8}),
    "stop_ac": ("stop_ac", {}),
    "ventilate": ("start_ac_blowing", {}),
    "defrost": ("start_front_defrost", {}),
    "rear_on": ("control_rear_window_heat", {"enable": True}),
    "rear_off": ("control_rear_window_heat", {"enable": False}),
    "wheel_on": ("control_heated_steering_wheel", {"enable": True}),
    "wheel_off": ("control_heated_steering_wheel", {"enable": False}),
    "start_charge": ("control_charging", {"stop_charging": False}),
    "stop_charge": ("control_charging", {"stop_charging": True}),
    "battery_heat_on": ("control_battery_heating", {"enable": True}),
    "battery_heat_off": ("control_battery_heating", {"enable": False}),
    "schedule_charge": (
        "set_schedule_charging",
        {"mode": ScheduledChargingMode.UNTIL_CONFIGURED_TIME},
    ),
    "schedule_off": (
        "set_schedule_charging",
        {
            "mode": ScheduledChargingMode.DISABLED,
            "start_time": time.min,
            "end_time": time.min,
        },
    ),
    **{
        f"current_{name}": (
            "set_target_battery_soc",
            {"target_soc": TargetBatteryCode.P_IGNORE, "charge_current_limit": code},
        )
        for name, code in (
            ("6", ChargeCurrentLimitCode.C_6A),
            ("8", ChargeCurrentLimitCode.C_8A),
            ("16", ChargeCurrentLimitCode.C_16A),
            ("max", ChargeCurrentLimitCode.C_MAX),
        )
    },
    "close_windows": ("control_door_windows", {"action": DoorWindowsAction.CLOSE}),
    "flash_lights": ("control_find_my_car", {"with_lights": True, "with_horn": False}),
    "read_details": ("get_vehicle_status", {}),
    "read_charge": ("get_vehicle_charging_management_data", {}),
}
CONFIRM_SECONDS = 45
COOLDOWN_SECONDS = 30


def owner_commands(capabilities):
    """Bind each preset to the action name covered by the single-use confirmation."""
    commands = OWNER_COMMANDS.copy()
    if "no_wheel_control" in capabilities:
        commands.pop("wheel_on")
        commands.pop("wheel_off")
    if "no_window_control" in capabilities:
        commands.pop("close_windows")
    if "ac_temperature" in capabilities:
        # MG4 EH32 and MZS3E both use index 8 for 22 °C.
        for temp in range(17, 29):
            commands[f"ac_{temp}"] = (
                "start_ac",
                {"temperature_idx": temp - 14},
            )
    if "charge_target" in capabilities:
        for percent in range(40, 101, 10):
            commands[f"target_{percent}"] = (
                "set_target_battery_soc",
                {"target_soc": TargetBatteryCode.from_percentage(percent)},
            )
    if "seat_levels" in capabilities or "seat_switch" in capabilities:
        levels = range(4) if "seat_levels" in capabilities else range(2)
        for side, seat in (
            ("left", HeatedSeat.FRONT_LEFT),
            ("right", HeatedSeat.FRONT_RIGHT),
        ):
            for level in levels:
                commands[f"seat_{side}_{level}"] = (
                    "control_heated_seat",
                    {"seat": seat, "level": level},
                )
    return commands


def _charging_window(payload):
    """Two distinct wall-clock times on the car, including overnight intervals."""
    start, end = payload.get("start"), payload.get("end")
    for value in (start, end):
        if not isinstance(value, str) or not re.fullmatch(
            r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", value
        ):
            return None
    if start == end:
        return None
    return time.fromisoformat(start), time.fromisoformat(end)


@dataclass(frozen=True)
class DoorRequest:
    vehicle: str
    action: str
    nonce: str
    expires: float
    grant: str
    browser: str
    owner: bool = False
    window: tuple[time, time] | None = None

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
    return bool(
        session and not session.closed and session.api and session.api.is_logged_in
    )


def personal(actor, browser):
    return bool(
        browser
        and available(actor)
        and (
            actor.browser == browser
            or (
                actor.companion
                and actor.companion[0] == browser
                and monotonic() < actor.companion[1]
            )
        )
    )


def pair_device(session, browser, payload):
    """Pair one additional HA session of this same user, without a second MG login."""
    denied = {"status": "denied"}
    if not browser or not available(session) or not session.browser or session.paused:
        return denied
    primary = session.browser == browser
    operation = payload.get("action")
    if primary and operation == "pair_code":
        code = f"{secrets.randbelow(10**10):010d}"
        session.pairing = (code, monotonic() + 120)
        return {"status": "pair_code", "code": code}
    if primary and operation == "unpair":
        session.pairing = session.companion = session.challenge = None
        return {"status": "updated"}
    if not primary and operation == "pair_device":
        pending, session.pairing = session.pairing, None
        code = payload.get("code")
        if (
            pending
            and monotonic() < pending[1]
            and isinstance(code, str)
            and re.fullmatch(r"[0-9]{10}", code)
            and secrets.compare_digest(pending[0], code)
        ):
            session.companion = (browser, monotonic() + 86400)
            session.challenge = None
            return {"status": "updated"}
    return denied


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
    if (
        actor is target
        and uid == data["owner"]
        and browser
        and target.browser
        and available(target)
        and not target.paused
    ):
        if target.browser == browser:
            car["pairMode"] = "primary"
            car["paired"] = bool(target.companion and monotonic() < target.companion[1])
        else:
            car["pairMode"] = "paired" if personal(target, browser) else "enter"
    if target.driver_only:
        car["driverOnly"] = True
        return
    if not available(target) or not target.owner_verified:
        if data["owner"] == uid:
            if not available(target):
                reason = "Connect MG iSMART from Account → Manage profiles."
            elif target.mg_role == "shared":
                reason = (
                    "MG lists this account as a shared driver. Use the primary MG account "
                    "for this vehicle or ask the owner for door access."
                )
            else:
                reason = (
                    "MG did not confirm the account role for this car. Check the primary "
                    "account and VIN in iSMART. Only saved readings are available."
                )
            car["controlReason"] = reason
        return
    if data["owner"] == uid and not personal(target, browser):
        car["controlReason"] = (
            "MG is connected in another Home Assistant session. In Manage profiles, "
            "pair this device with the session that connected MG."
        )
    own = actor is target and data["owner"] == uid and personal(target, browser)
    shared = actor is not target and authorized(actor, target, uid, browser)
    if own or (shared and uid in target.full_access):
        car["paused"] = target.paused
        if not target.paused:
            car["commands"] = [
                key
                for key, (method, _) in owner_commands(target.capabilities).items()
                if callable(getattr(actor.api, method, None))
            ]
    if own and browser == target.browser:
        car["inboxAvailable"] = not target.paused and callable(
            getattr(target.api, "get_message_list", None)
        )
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
                "scope": "vehicle" if user in target.full_access else "doors",
                "self": user == uid,
                "allowed": user in target.grants
                and target.grant_expiry.get(user, 0) > monotonic(),
            }
            for user in data["viewers"]
            if user in users
        ]
    if (own and not target.paused) or shared:
        car["doors"] = True
    if shared:
        car["access"] = "vehicle" if uid in target.full_access else "doors"
    elif not own and uid != data["owner"]:
        car["controlReason"] = (
            "Ask the owner for access and connect your own shared MG account."
        )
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
    primary = owner and actor.browser == browser
    if operation in ("pause", "resume") and primary:
        target.paused = operation == "pause"
        target.handle = secrets.token_urlsafe()
        target.grants.clear()
        target.grant_expiry.clear()
        target.full_access.clear()
        target.pairing = target.companion = None
        target.challenge = None
        if target.paused and target.remembered and not await target.forget():
            return {"status": "remove_failed"}
        target.history.appendleft(
            (datetime.now(UTC).isoformat(), uid, operation, "updated")
        )
        return {"status": "updated"}
    if target.paused:
        return denied
    if operation in ("grant", "revoke"):
        if not primary:
            return denied
        for viewer in data["viewers"]:
            if viewer_key(target, viewer) == payload.get("driver"):
                if operation == "grant":
                    minutes = payload.get("minutes", 60)
                    scope = payload.get("scope", "doors")
                    if (
                        scope not in ("doors", "vehicle")
                        or type(minutes) is not int
                        or minutes not in (15, 30, 60, 1440)
                    ):
                        return denied
                target.grants.pop(viewer, None)
                target.grant_expiry.pop(viewer, None)
                target.full_access.discard(viewer)
                if operation == "grant":
                    if scope == "vehicle":
                        target.full_access.add(viewer)
                    target.grants[viewer] = secrets.token_hex(16)
                    target.grant_expiry[viewer] = monotonic() + minutes * 60
                target.history.appendleft(
                    (datetime.now(UTC).isoformat(), viewer, operation, "updated")
                )
                return {"status": "updated"}
        return denied

    challenge, actor.challenge = actor.challenge, None
    door = payload.get("door")
    if not isinstance(door, str):
        return denied
    window = None
    extra = payload.keys() - {"target", "door", "nonce", "action"}
    if door == "schedule_charge":
        window = _charging_window(payload)
        if extra != {"start", "end"} or not window:
            return denied
    elif extra:
        return denied
    if door in ACTIONS:
        if not owner and not authorized(actor, target, uid, browser):
            return denied
    else:
        if not owner and not (
            uid in target.full_access and authorized(actor, target, uid, browser)
        ):
            return denied
        command = owner_commands(target.capabilities).get(door)
        if not command:
            return denied
        method, _ = command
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
            browser,
            owner and (door not in ACTIONS or uid not in target.grants),
            window,
        )
        return {"status": "confirm", "nonce": nonce}

    if (
        operation != "confirm"
        or not challenge
        or challenge.browser != browser
        or not challenge.still_allowed(target, uid)
        or challenge.action != door
        or challenge.window != window
        or challenge.nonce != payload.get("nonce")
    ):
        return denied
    result = await _send_door_request(challenge, actor, target, uid, browser)
    if challenge.vehicle == target.handle and door not in REPORTS:
        target.history.appendleft(
            (datetime.now(UTC).isoformat(), uid, door, result["status"])
        )
    return result


async def _send_door_request(challenge, actor, target, uid, browser):
    if (
        actor.busy
        or target.busy
        or monotonic() < max(actor.next_action, target.next_action)
    ):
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
            vehicle = next(
                (v for v in vehicles if v.vin == vin and v.isSubaccount is shared), None
            )
            if vehicle is None:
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
            if challenge.action in ACTIONS:
                command = (
                    api.lock_vehicle
                    if challenge.action == "lock"
                    else api.unlock_vehicle
                )
            else:
                if shared and (
                    uid not in target.full_access
                    or not authorized(actor, target, uid, browser)
                ):
                    return {"status": "denied"}
                capabilities = vehicle_capabilities(vehicle)
                if not shared:
                    target.capabilities = capabilities
                entry = owner_commands(capabilities).get(challenge.action)
                if not entry:
                    return {"status": "unsupported"}
                method, kwargs = entry
                if challenge.action == "schedule_charge":
                    if not challenge.window:
                        return {"status": "denied"}
                    start, end = challenge.window
                    kwargs = {**kwargs, "start_time": start, "end_time": end}
                command = getattr(api, method, None)
                if not callable(command):
                    return {"status": "unsupported"}
            dispatched = True
            result = await command(vin, **kwargs)
            if challenge.action in REPORTS:
                if (
                    not personal(actor, browser)
                    or actor.api is not api
                    or not challenge.still_allowed(target, uid)
                    or (shared and not authorized(actor, target, uid, browser))
                ):
                    return {"status": "denied"}
                report = REPORTS[challenge.action](result)
                if not report["readings"] and not report.get("location"):
                    return {"status": "no_data"}
                return {"status": "reported", **report}
            if result is None or getattr(result, "failureType", None) not in (None, 0):
                return {"status": "unknown"}
            return {"status": "submitted"}
    except Exception:  # noqa: BLE001 - never log the raw vehicle response
        # Never retry a door command on an ambiguous response.
        return {"status": "unknown" if dispatched else "unavailable"}
    finally:
        PRIVATE_REQUEST.reset(token)
        actor.busy = target.busy = False
