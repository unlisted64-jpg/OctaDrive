"""Session-scoped door permissions. No fallback to the vehicle owner's MG token."""

import asyncio
import hashlib
import secrets
from time import monotonic

from .direct import _PRIVATE

ACTIONS = ("lock", "unlock")


def available(session):
    return bool(session and not session.closed and session.api and session.api.is_logged_in)


def personal(actor, browser):
    return bool(browser and available(actor) and actor.browser == browser)


def authorized(actor, target, uid, browser):
    return (personal(actor, browser) and available(target) and target.owner_verified
            and target.vin and uid in target.grants)


def viewer_key(target, uid):
    return hashlib.sha256((target.handle + uid).encode()).hexdigest()


def controls(car, target, actor, data, uid, browser, users):
    """Expose only labels and opaque handles. Never send VINs or session IDs."""
    if target.driver_only:
        car["driverOnly"] = True
    if not available(target) or not target.owner_verified:
        return
    if data["owner"] == uid and personal(target, browser):
        car["drivers"] = [
            {"key": viewer_key(target, user), "name": users[user],
             "allowed": user in target.grants}
            for user in data["viewers"] if user in users
        ]
    if authorized(actor, target, uid, browser):
        car["doors"] = True
    if "drivers" in car or "doors" in car:
        car["target"] = target.handle


async def action(payload, actor, target, data, uid, browser):
    """Check local access again after MG I/O and immediately before dispatch."""
    denied = {"status": "denied"}
    if (not personal(actor, browser) or not available(target)
            or not target.owner_verified or not target.vin
            or target.handle != payload.get("target") or uid not in data["viewers"]):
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
        actor.challenge = (target.handle, door, nonce, monotonic() + 45, target.grants[uid])
        return {"status": "confirm", "nonce": nonce}

    challenge, actor.challenge = actor.challenge, None
    if (operation != "confirm" or not challenge or monotonic() >= challenge[3]
            or target.grants.get(uid) != challenge[4]
            or challenge[:3] != (target.handle, door, payload.get("nonce"))):
        return denied
    if actor.busy or target.busy or monotonic() < max(actor.next_action, target.next_action):
        return {"status": "wait"}
    actor.busy = target.busy = True
    actor.next_action = target.next_action = monotonic() + 30
    token = _PRIVATE.set(True)
    api, vin, handle = actor.api, target.vin, target.handle
    dispatched = False
    try:
        async with asyncio.timeout(35):
            # Verify the requesting driver's MG access, including shared status.
            vehicles = (await api.vehicle_list()).vinList
            if not any(v.vin == vin and v.isSubaccount is (actor is not target)
                       for v in vehicles):
                return {"status": "mg_access"}
            if (actor.api is not api or target.handle != handle or target.vin != vin
                    or target.grants.get(uid) != challenge[4]
                    or monotonic() >= challenge[3]
                    or not authorized(actor, target, uid, browser)):
                return denied
            command = api.lock_vehicle if door == "lock" else api.unlock_vehicle
            dispatched = True
            result = await command(vin)
            if result is None or result.failureType not in (None, 0):
                return {"status": "unknown"}
            return {"status": "submitted"}
    except Exception:
        # Never retry a door command on an ambiguous response.
        return {"status": "unknown" if dispatched else "unavailable"}
    finally:
        _PRIVATE.reset(token)
        actor.busy = target.busy = False
