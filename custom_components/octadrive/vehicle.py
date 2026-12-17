"""Strict projection of existing HA states. No attributes or identifiers leave here."""

from math import isfinite

DOMAIN = "octadrive"
MODELS = ("MG4 Trophy (2023)", "IM6 Launch Edition", "Other MG")
FIELDS = {
    "battery": ["sensor"],
    "range": ["sensor"],
    "cabin": ["sensor"],
    "charging": ["binary_sensor", "switch"],
    "locked": ["lock", "binary_sensor"],
}


def reading(field, state):
    """Return a normalised value or None, never guess from unavailable data."""
    value = state.state
    unit = state.attributes.get("unit_of_measurement")
    if field == "charging":
        return {"on": True, "off": False}.get(value)
    if field == "locked":
        if state.domain == "binary_sensor":
            # HA's lock binary sensor uses ON for unlocked.
            if state.attributes.get("device_class") != "lock":
                return None
            return {"on": False, "off": True}.get(value)
        return {"locked": True, "unlocked": False}.get(value)
    try:
        number = float(value)
    except (ValueError, TypeError, OverflowError):
        return None
    if not isfinite(number):
        return None
    if field == "battery" and unit == "%" and 0 <= number <= 100:
        return round(number, 1)
    if field == "range" and unit in ("km", "mi") and number >= 0:
        return round(number / 1.609344 if unit == "km" else number, 1)
    if field == "cabin" and unit in ("°C", "°F"):
        temp = (number - 32) / 1.8 if unit == "°F" else number
        if -80 <= temp <= 100:
            return round(temp, 1)
    return None


def snapshot(data, user_id, resolve, can_read, get_state):
    """Require both the local allowlist and HA read permission on each entity."""
    if user_id not in data["viewers"]:
        return None
    values = {}
    battery_authorized = False
    for field, uid in data["sources"].items():
        entry = resolve(uid)
        if (
            not entry
            or entry.id != uid
            or entry.device_id != data["device"]
            or entry.platform != "mqtt"
            or entry.domain not in FIELDS[field]
            or not can_read(entry.entity_id)
        ):
            continue
        if field == "battery":
            battery_authorized = True
        state = get_state(entry.entity_id)
        value = reading(field, state) if state else None
        if value is not None:
            values[field] = {"value": value, "updated": state.last_updated.isoformat()}
    if not battery_authorized:
        return None
    return {"model": data["model"], "readings": values}
