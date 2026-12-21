"""Owner-only charging and distance observations from dated cached MG reports."""

from datetime import UTC, datetime, timedelta

from homeassistant.helpers.storage import Store

MAX_AGE = 90 * 86400
MAX_GAP = 12 * 3600


def append_report(state, readings, now):
    """Update a checkpoint only when the vehicle reports a newer sample."""
    charging = readings.get("charging", {})
    odometer = readings.get("odometer", {})
    stamp = charging.get("updated") or odometer.get("updated")
    if not stamp:
        return False
    try:
        seconds = datetime.fromisoformat(stamp).timestamp()
    except (TypeError, ValueError, OverflowError):
        return False
    if not now - MAX_AGE <= seconds <= now + 300:
        return False
    last = state.get("last", {})
    gap = seconds - last.get("time", 0)
    if gap <= 0:
        return False
    if gap > MAX_GAP:
        last = {}
        state.pop("start", None)
    flag = charging.get("value")
    battery = readings.get("battery", {})
    percent = battery.get("value") if battery.get("updated") == stamp else None
    distance = odometer.get("value") if odometer.get("updated") == stamp else None
    rows = state.setdefault("events", [])
    if flag is True and not state.get("start"):
        state["start"] = {"time": seconds, "battery": percent}
    if flag is False and (start := state.pop("start", None)):
        rows.insert(
            0,
            {
                "kind": "charge",
                "time": seconds,
                "from": start["battery"],
                "to": percent,
            },
        )
    previous = last.get("odometer")
    if previous is not None and distance is not None:
        change = distance - previous
        # Ignore rollbacks, resets and jumps faster than 200 km/h.
        if 0 < change <= 200 * gap / 3600 + 0.1:
            rows.insert(
                0, {"kind": "distance", "time": seconds, "km": round(change, 1)}
            )
    state["events"] = [row for row in rows if row["time"] >= now - MAX_AGE][:200]
    state["last"] = {"time": seconds, "odometer": distance}
    return True


WHEELS = ("tyreFrontLeft", "tyreFrontRight", "tyreRearLeft", "tyreRearRight")


def append_pressures(state, readings, now):
    """Keep dated wheel readings separate from journey and charge events."""
    rows = state.get("pressures", [])
    latest = rows[0]["time"] if rows else 0
    samples = {}
    for key in WHEELS:
        item = readings.get(key, {})
        value = item.get("value")
        if type(value) not in (float, int) or not 0 < value <= 10.16:
            continue
        try:
            stamp = datetime.fromisoformat(item.get("updated")).timestamp()
        except (ValueError, TypeError, OverflowError, OSError):
            continue
        if now - MAX_AGE <= stamp <= now + 300 and stamp > latest:
            samples.setdefault(stamp, {"time": stamp})[key] = value
    if not samples:
        return False
    rows = [samples[t] for t in sorted(samples, reverse=True)] + rows
    state["pressures"] = [r for r in rows if r["time"] >= now - MAX_AGE][:200]
    return True


class VehicleHistory:
    def __init__(self, hass, entry_id, session):
        self.session = session
        self.store = Store(hass, 1, f"octadrive.history.{entry_id}", private=True)
        self.state = {}

    async def load(self):
        self.state = await self.store.async_load() or {}

    async def collect(self, now):
        """Read the MG cache using the existing session and its shared rate limit."""
        if not self.session.api or not self.session.vin or self.session.paused:
            return
        key, readings = await self.session.history_report()
        if key is None:
            return
        if self.state.get("car") != key:
            self.state = {"car": key}
        changed = append_pressures(self.state, readings, now.timestamp())
        if append_report(self.state, readings, now.timestamp()) or changed:
            await self.store.async_save(self.state)

    def pressures(self):
        if not self.session.vin or self.session.history_key() != self.state.get("car"):
            return []
        cutoff = datetime.now(UTC).timestamp() - MAX_AGE
        return [row for row in self.state.get("pressures", []) if row["time"] >= cutoff]

    def events(self):
        cutoff = (datetime.now(UTC) - timedelta(days=90)).timestamp()
        if self.session.vin and self.session.history_key() != self.state.get("car"):
            return []
        return [row for row in self.state.get("events", []) if row["time"] >= cutoff]
