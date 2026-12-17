"""Session-scoped door permissions. No fallback to the vehicle owner's MG token."""

import asyncio
import hashlib
import secrets
from dataclasses import dataclass
from time import monotonic

from .direct import PRIVATE_REQUEST

ACTIONS = ("lock", "unlock")
CONFIRM_SECONDS = 45
COOLDOWN_SECONDS = 30


@dataclass(frozen=True)
class DoorRequest:
    vehicle: str
    action: str
    nonce: str
    expires: float
    grant: str

    def still_allowed(self, target, uid):
        # Re-granting access must never revive a pending unlock.
        return (
            self.vehicle == target.handle
            and monotonic() < self.expires
            and target.grants.get(uid) == self.grant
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
        and uid in target.grants
    )


def viewer_key(target, uid):
    return hashlib.sha256((target.handle + uid).encode()).hexdigest()


def add_door_controls(car, target, actor, data, uid, browser, users):
    """Expose only labels and opaque handles. Never send VINs or session IDs."""
    if target.driver_only:
        car["driverOnly"] = True
    if not available(target) or not target.owner_verified:
        return
    if data["owner"] == uid and personal(target, browser):
        car["drivers"] = [
            {
                "key": viewer_key(target, user),
                "name": users[user],
                "allowed": user in target.grants,
            }
            for user in data["viewers"]
            if user in users
        ]
    if authorized(actor, target, uid, browser):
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
    if operation in ("grant", "revoke"):
        if actor is not target or uid != data["owner"]:
            return denied
        for viewer in data["viewers"]:
            if viewer_key(target, viewer) == payload.get("driver"):
                target.grants.pop(viewer, None)
                if operation == "grant":
                    target.grants[viewer] = secrets.token_hex(16)
                return {"status": "updated"}
        return denied

    door = payload.get("door")
    if door not in ACTIONS or not authorized(actor, target, uid, browser):
        return denied
    if operation == "prepare":
        nonce = secrets.token_urlsafe()
        actor.challenge = DoorRequest(
            target.handle, door, nonce, monotonic() + CONFIRM_SECONDS, target.grants[uid]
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
    return await _send_door_request(challenge, actor, target, uid, browser)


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
                or not authorized(actor, target, uid, browser)
            ):
                return {"status": "denied"}
            command = api.lock_vehicle if challenge.action == "lock" else api.unlock_vehicle
            dispatched = True
            result = await command(vin)
            if result is None or result.failureType not in (None, 0):
                return {"status": "unknown"}
            return {"status": "submitted"}
    except Exception:  # noqa: BLE001 - never log the raw vehicle response
        # Never retry a door command on an ambiguous response.
        return {"status": "unknown" if dispatched else "unavailable"}
    finally:
        PRIVATE_REQUEST.reset(token)
        actor.busy = target.busy = False
