"""One EU iSMART session per profile. Poll only SAIC's saved status."""

import asyncio
import hashlib
import logging
import re
import secrets
from collections import deque
from contextlib import suppress
from contextvars import ContextVar
from datetime import UTC, datetime
from time import monotonic

from cryptography.fernet import InvalidToken
from homeassistant.util.file import WriteError
from saic_ismart_client_ng import SaicApi
from saic_ismart_client_ng.api.vehicle_charging import (
    ChargeCurrentLimitCode,
    ScheduledChargingMode,
    TargetBatteryCode,
)
from saic_ismart_client_ng.model import SaicApiConfiguration

from .logins import SavedLogin, active_login

DRIVER_ONLY = "Shared driver only"

# The client can log complete responses, including location, even on errors.
# Limit suppression to work in this integration's context.
PRIVATE_REQUEST = ContextVar("octadrive_private", default=False)


def _safe_log(record):
    return not PRIVATE_REQUEST.get()


for module in (
    "saic_ismart_client_ng.api.base",
    "saic_ismart_client_ng.api.schema",
    "saic_ismart_client_ng.api.serialization_utils",
    "saic_ismart_client_ng.net.client",
    "saic_ismart_client_ng.net.crypto",
    "saic_ismart_client_ng.crypto_utils",
    "httpx",
    "httpcore.http11",
    "httpcore.connection",
):
    logging.getLogger(module).addFilter(_safe_log)


class LoginConfig(SaicApiConfiguration):
    """Do not retain the password in the client's long-lived configuration."""

    def __init__(self, email, password):
        super().__init__(username=email, password="", region="eu")
        self.secret = password

    @property
    def password(self):
        return self.secret


def _between(value, low, high):
    return type(value) is int and low <= value <= high


def _timestamp(stamp):
    if _between(stamp, 946684800, datetime.now(UTC).timestamp() + 300):
        return datetime.fromtimestamp(stamp, UTC).isoformat()
    return None


def _shared_readings(get, updated):
    """The explicit list of readings visible to all authorised viewers."""
    values = {}
    for field, key, limit in (
        ("battery", "extendedData1", 100),
        ("charging", "extendedData2", 1),
        ("range", "fuelRangeElec", 15000),
    ):
        value = get(key)
        if not _between(value, 0, limit):
            continue
        if field == "range":
            value = round(value / 16.09344, 1)
        elif field == "charging":
            value = bool(value)
        values[field] = {"value": value, "updated": updated}
    cabin = get("interiorTemperature")
    if _between(cabin, -40, 85):
        values["cabin"] = {"value": cabin, "updated": updated}
    locked = get("lockStatus")
    if _between(locked, 0, 1):
        values["locked"] = {"value": bool(locked), "updated": updated}
    return values


def cached_readings(response):
    """Never include owner details or location in a normal garage refresh."""
    raw = response.basicVehicleStatus
    updated = _timestamp(response.statusTime)
    if not updated or not isinstance(raw, dict):
        return {}
    return _shared_readings(raw.get, updated)


def _vehicle_readings(basic, updated):
    """Decode the SDK's live BasicVehicleStatus for the requesting owner only."""
    if not updated or basic is None:
        return {}

    def get(key):
        return basic.get(key) if isinstance(basic, dict) else getattr(basic, key, None)

    readings = _shared_readings(get, updated)
    values = {}
    for key, source, low, high, divisor in (
        ("odometer", "mileage", 1, 20_000_000, 10),
        ("journeyKm", "currentJourneyDistance", 0, 65_534, 10),
        ("voltage", "batteryVoltage", 1, 200, 10),
        ("powerMode", "powerMode", 0, 254, 1),
        ("canBusActive", "canBusActive", 0, 1, 1),
        ("vehicleAlarmStatus", "vehicleAlarmStatus", 0, 254, 1),
        ("wheelTyreMonitorStatus", "wheelTyreMonitorStatus", 0, 254, 1),
        ("outside", "exteriorTemperature", -40, 85, 1),
        ("seatFrontLeft", "frontLeftSeatHeatLevel", 0, 3, 1),
        ("seatFrontRight", "frontRightSeatHeatLevel", 0, 3, 1),
        # SAIC transmits tyre pressures in steps of 4 kPa (0.04 bar).
        ("tyreFrontLeft", "frontLeftTyrePressure", 1, 254, 25),
        ("tyreFrontRight", "frontRightTyrePressure", 1, 254, 25),
        ("tyreRearLeft", "rearLeftTyrePressure", 1, 254, 25),
        ("tyreRearRight", "rearRightTyrePressure", 1, 254, 25),
    ):
        raw = get(source)
        if _between(raw, low, high):
            values[key] = raw / divisor if divisor != 1 else raw
    for key, source in (
        ("driverDoor", "driverDoor"),
        ("passengerDoor", "passengerDoor"),
        ("rearLeftDoor", "rearLeftDoor"),
        ("rearRightDoor", "rearRightDoor"),
        ("driverWindow", "driverWindow"),
        ("passengerWindow", "passengerWindow"),
        ("rearLeftWindow", "rearLeftWindow"),
        ("rearRightWindow", "rearRightWindow"),
        ("boot", "bootStatus"),
        ("bonnet", "bonnetStatus"),
        ("parkingBrake", "handBrake"),
        ("sunroof", "sunroofStatus"),
        ("wheelHeat", "steeringHeatLevel"),
        ("seatRearLeft", "secondRowLeftSeatHeatLevel"),
        ("seatRearRight", "secondRowRightSeatHeatLevel"),
        ("rearHeat", "rmtHtdRrWndSt"),
        ("sideLights", "sideLightStatus"),
        ("mainBeam", "mainBeamStatus"),
        ("dippedBeam", "dippedBeamStatus"),
    ):
        # Empty vehicle reports can contain zeros for every window.
        if key.endswith("Window") and "odometer" not in values:
            continue
        raw = get(source)
        if _between(raw, 0, 1):
            values[key] = bool(raw)
    climate = get("remoteClimateStatus")
    modes = {0: "Off", 1: "Ventilation", 2: "On", 5: "Front defrost"}
    if type(climate) is int and climate in modes:
        values["climateMode"] = modes[climate]
    readings.update({k: {"value": v, "updated": updated} for k, v in values.items()})
    return readings


def live_details(response):
    """Select dated readings and a valid GPS fix for a single owner request."""
    readings = _vehicle_readings(
        getattr(response, "basicVehicleStatus", None),
        _timestamp(getattr(response, "statusTime", None)),
    )
    gps = getattr(response, "gpsPosition", None)
    position = getattr(getattr(gps, "wayPoint", None), "position", None)
    lat, lon = getattr(position, "latitude", None), getattr(position, "longitude", None)
    updated = _timestamp(getattr(gps, "timeStamp", None))
    location = None
    if (
        _between(getattr(gps, "gpsStatus", None), 2, 3)
        and _between(lat, -90_000_000, 90_000_000)
        and _between(lon, -180_000_000, 180_000_000)
        and (lat or lon)
        and updated
    ):
        location = {
            "latitude": lat / 1_000_000,
            "longitude": lon / 1_000_000,
            "updated": updated,
        }
    return {"readings": readings, "location": location}


def _charge_schedule(bms):
    mode = getattr(bms, "bmsReserCtrlDspCmd", None)
    if not _between(mode, 1, 3):
        return {}
    if mode == ScheduledChargingMode.DISABLED.value:
        return {"chargeMode": "Off"}
    timed = mode == ScheduledChargingMode.UNTIL_CONFIGURED_TIME.value
    schedule = {"chargeMode": "Timed" if timed else "Until target"}
    for name, field in (("chargeStart", "St"), ("chargeEnd", "Sp")):
        if name == "chargeEnd" and not timed:
            break
        hour = getattr(bms, f"bmsReser{field}HourDspCmd", None)
        # "Mintue" is the spelling in the MG client schema.
        minute = getattr(bms, f"bmsReser{field}MintueDspCmd", None)
        if _between(hour, 0, 23) and _between(minute, 0, 59):
            schedule[name] = f"{hour:02}:{minute:02}"
    return schedule


def charge_details(response):
    """Return a filtered charge report. MG does not date this response."""
    bms = getattr(response, "chrgMgmtData", None)
    status = getattr(response, "rvsChargeStatus", None)
    values = _charge_schedule(bms)
    target = getattr(bms, "bmsOnBdChrgTrgtSOCDspCmd", None)
    if _between(target, 1, 7):
        values["chargeTarget"] = TargetBatteryCode(target).percentage
    limit = getattr(bms, "bmsAltngChrgCrntDspCmd", None)
    if _between(limit, 1, 4):
        values["currentLimit"] = ChargeCurrentLimitCode(limit).limit
    for key, source in (
        ("batteryHeating", getattr(bms, "bmsPTCHeatReqDspCmd", None)),
        ("cableLocked", getattr(bms, "ccuEleccLckCtrlDspCmd", None)),
        ("pluggedIn", getattr(status, "chargingGunState", None)),
    ):
        if _between(source, 0, 1):
            values[key] = bool(source)
    for key, field in (
        ("todayKm", "mileageOfDay"),
        ("sinceChargeKm", "mileageSinceLastCharge"),
    ):
        raw = getattr(status, field, None)
        if _between(raw, 0, 65_534):
            values[key] = raw / 10
    if _between(getattr(bms, "bmsPackVol", None), 1, 4000):
        values["packVoltage"] = bms.decoded_voltage
    if _between(getattr(bms, "bmsPackCrnt", None), 1, 40_000) and getattr(
        bms, "bmsPackCrntV", None
    ) in (None, 0):
        values["packCurrent"] = round(bms.decoded_current, 2)
        if "packVoltage" in values:
            values["packPower"] = round(bms.decoded_power, 2)
    remaining = getattr(bms, "chrgngRmnngTime", None)
    if (
        _between(remaining, 0, 7 * 24 * 60)
        and getattr(bms, "chrgngRmnngTimeV", None) in (None, 0)
        and bms.is_bms_charging
    ):
        values["chargeMinutes"] = remaining
    now = datetime.now(UTC).isoformat()
    return {
        "timeSource": "retrieved",
        "readings": {k: {"value": v, "updated": now} for k, v in values.items()},
    }


def vehicle_capabilities(vehicle):
    """Keep only the features the MG vehicle list can establish for this VIN."""
    series = str(getattr(vehicle, "series", "")).strip().upper()
    options = {
        str(getattr(item, "itemCode", "")).strip().upper(): str(
            getattr(item, "itemValue", "")
        ).strip()
        for item in getattr(vehicle, "vehicleModelConfiguration", None) or ()
    }
    features = set()
    if series.startswith(("EH32", "MZS3E")):
        features.add("ac_temperature")
    if series.startswith("EH32"):
        if options.get("SWH") != "1":
            features.add("no_wheel_control")
        if options.get("CTRLWIN") != "1":
            features.add("no_window_control")
    if options.get("BTYPE") == "1":
        features.add("charge_target")
    if options.get("HEATEDSEAT") == "1":
        features.add("seat_levels")
    elif options.get("HEATEDSEAT") == "2":
        features.add("seat_switch")
    return frozenset(features)


class DriverSession:
    def __init__(self, hass, driver_only=False, entry=None):
        self.hass = hass
        self.owner = entry.data["owner"] if entry else None
        self.login = SavedLogin(hass, entry) if entry else None
        self.remembered = False
        self.login_error = None
        self.device_list = {}
        self.unwatch = None
        self.driver_only = driver_only
        self.handle = secrets.token_urlsafe()
        self.owner_verified = False
        self.mg_role = "unknown"
        self.capabilities = frozenset()
        self.grants = {}
        self.grant_expiry = {}
        self.full_access = set()
        self.pairing = self.companion = None
        self.history = deque(maxlen=30)
        self.paused = False
        self.challenge = None
        self.browser = None
        self.next_inbox = 0
        self.next_action = 0
        self.busy = False
        self.api = self.vin = None
        self.lock = asyncio.Lock()
        self.next_check = self.next_login = 0
        self.values = {}
        self.saved_details = {}
        self.odometer = None
        self.closed = False
        self.status = "disconnected"

    async def _clear(self):
        if self.unwatch:
            self.unwatch()
            self.unwatch = None
        self.device_list.clear()
        self.handle = secrets.token_urlsafe()
        self.owner_verified = False
        self.mg_role = "unknown"
        self.capabilities = frozenset()
        self.grants.clear()
        self.grant_expiry.clear()
        self.full_access.clear()
        self.pairing = self.companion = None
        self.history.clear()
        self.paused = False
        self.challenge = self.browser = None
        api, self.api = self.api, None
        self.vin = None
        self.values = {}
        self.saved_details = {}
        self.odometer = None
        self.status = "disconnected"
        if api:
            api.logout()
            with suppress(Exception):
                await api.close()

    async def close(self):
        self.closed = True
        async with self.lock:
            await self._clear()

    async def forget(self):
        if self.login:
            try:
                await self.hass.async_add_executor_job(self.login.remove)
            except OSError:
                self.login_error = "remove_failed"
                return False
        self.remembered = False
        self.login_error = None
        return True

    def watch_login(self):
        if not self.browser or not self.login:
            return
        browser = self.browser

        def revoked():
            # Block all pending actions before yielding for disk or network I/O.
            if self.browser != browser:
                return
            self.browser = self.companion = self.pairing = self.challenge = None
            self.handle = secrets.token_urlsafe()
            self.paused = True
            self.grants.clear()
            self.hass.async_create_task(self._revoked())

        self.unwatch = self.hass.auth.async_register_revoke_token_callback(
            browser, revoked
        )

    async def _revoked(self):
        async with self.lock:
            if self.browser is None:
                await self.forget()
                await self._clear()

    async def restore(self):
        """Re-authenticate once on setup. Never restore grants or pending actions."""
        async with self.lock:
            try:
                saved = await self.hass.async_add_executor_job(self.login.load)
                if saved is None:
                    return
                email, password, vin, browser = saved
                if active_login(self.hass, self.owner, browser):
                    result = await self._connect(email, password, "", browser, vin)
                    if result in ("connected", "no_data") and active_login(
                        self.hass, self.owner, browser
                    ):
                        self.remembered = True
                        self.watch_login()
                        return
            except (InvalidToken, OSError, TypeError, ValueError):
                logging.getLogger(__name__).warning("Could not open a saved MG login")
            await self._clear()
            if await self.forget():
                self.login_error = "restore_failed"

    async def manage(self, payload, browser=None):
        """Only called by the authorised driver through the HTTPS view."""
        async with self.lock:
            if self.closed:
                return "unavailable"
            if payload.get("action") == "disconnect":
                removed = await self.forget()
                await self._clear()
                return "disconnected" if removed else "remove_failed"
            if payload.get("action") == "forget":
                return "forgotten" if await self.forget() else "remove_failed"
            if payload.get("action") != "connect" or self.api:
                return "invalid"
            email = payload.get("email")
            password = payload.get("password")
            suffix = payload.get("suffix", "")
            if (
                not isinstance(email, str)
                or len(email) > 254
                or not re.fullmatch(r"[^@\s]+@[^@\s]+", email)
                or not isinstance(password, str)
                or not 1 <= len(password) <= 512
                or not isinstance(suffix, str)
                or not re.fullmatch("(?:[A-Za-z0-9]{6})?", suffix)
            ):
                return "invalid"
            remember = payload.get("remember", False)
            if type(remember) is not bool or (
                remember
                and (not self.login or not active_login(self.hass, self.owner, browser))
            ):
                return "invalid"
            if monotonic() < self.next_login:
                return "wait"
            if (self.remembered or self.login_error) and not await self.forget():
                return "remove_failed"
            self.next_login = monotonic() + 30
            result = await self._connect(email, password, suffix, browser)
            if result not in ("connected", "no_data"):
                return result
            if (
                self.login
                and browser
                and not active_login(self.hass, self.owner, browser)
            ):
                await self._clear()
                return "failed"
            self.watch_login()
            if remember:
                try:
                    await self.hass.async_add_executor_job(
                        self.login.save, email, password, self.vin, browser
                    )
                    self.remembered = True
                except (OSError, ValueError, WriteError):
                    if await self.forget():
                        self.login_error = "save_failed"
            return result

    async def _connect(self, email, password, suffix, browser, saved_vin=None):
        token = PRIVATE_REQUEST.set(True)
        config = LoginConfig(email, password)
        try:
            # Construct the HTTP client off the event loop (loads system CAs).
            self.api = await self.hass.async_add_executor_job(SaicApi, config)
            async with asyncio.timeout(30):
                await self.api.login()
                config.secret = ""
                vehicles = (await self.api.vehicle_list()).vinList
                self.browser = browser
                if self.driver_only:
                    if not any(v.vin and v.isSubaccount is True for v in vehicles):
                        return "missing"
                    self.status = "connected"
                    return self.status
                matches = {
                    v.vin
                    for v in vehicles
                    if v.vin
                    and (
                        v.vin == saved_vin
                        if saved_vin
                        else v.vin.upper().endswith(suffix.upper())
                    )
                }
                if len(matches) != 1:
                    return "choose" if len(matches) > 1 else "missing"
                self.vin = matches.pop()
                owner_car = next(
                    (
                        v
                        for v in vehicles
                        if v.vin == self.vin and v.isSubaccount is False
                    ),
                    None,
                )
                self.owner_verified = owner_car is not None
                if owner_car:
                    self.mg_role = "owner"
                    self.capabilities = vehicle_capabilities(owner_car)
                elif any(
                    v.vin == self.vin and v.isSubaccount is True for v in vehicles
                ):
                    self.mg_role = "shared"
                await self._read()
                return self.status
        except Exception:  # noqa: BLE001 - MG errors may include the full account response
            return "failed"
        finally:
            config.secret = ""
            PRIVATE_REQUEST.reset(token)
            if self.status not in ("connected", "no_data"):
                await self._clear()

    async def inbox(self, payload, browser):
        """Read only VIN-specific messages on the original owner's session."""
        group = payload.get("group")
        if group not in ("ALARM", "COMMAND"):
            return {"status": "invalid"}
        async with self.lock:
            if (
                not browser
                or browser != self.browser
                or not self.owner_verified
                or self.paused
                or self.closed
                or not self.vin
                or not self.api
                or not self.api.is_logged_in
                or self.driver_only
                or payload.get("target") != self.handle
            ):
                return {"status": "denied"}
            if monotonic() < self.next_inbox:
                return {"status": "wait"}
            self.next_inbox = monotonic() + 5
            token = PRIVATE_REQUEST.set(True)
            try:
                async with asyncio.timeout(12):
                    result = await self.api.get_message_list(
                        page_num=1, page_size=30, message_group=group
                    )
                if (
                    result is None
                    or self.paused
                    or self.closed
                    or self.browser != browser
                ):
                    return {"status": "unavailable"}
                items = []
                for message in result.messages[:30]:
                    if message.vin != self.vin:
                        continue
                    when = message.create_time_utc
                    items.append(
                        {
                            "title": (message.title or "")[:160],
                            "body": (message.content or "")[:800],
                            "time": when.isoformat() if when else None,
                            "unread": message.readStatus == 0,
                        }
                    )
                return {"status": "ok", "items": items}
            except Exception:  # noqa: BLE001 - MG exceptions can contain account details.
                return {"status": "unavailable"}
            finally:
                PRIVATE_REQUEST.reset(token)

    async def _read(self):
        response = await self.api.get_vehicle_status_cached(self.vin)
        self.values = cached_readings(response)
        basic = response.basicVehicleStatus
        raw = basic.get("mileage") if isinstance(basic, dict) else None
        self.saved_details = _vehicle_readings(basic, _timestamp(response.statusTime))
        stamp = next(iter(self.values.values()), {}).get("updated")
        self.odometer = (
            {"value": raw / 10, "updated": stamp}
            if (stamp and type(raw) is int and 0 <= raw <= 20_000_000)
            else None
        )
        self.status = "connected" if self.values else "no_data"
        self.next_check = monotonic() + 600

    def history_key(self):
        return hashlib.sha256(self.vin.encode()).hexdigest() if self.vin else None

    async def history_report(self):
        data = await self.snapshot({"model": ""}, False)
        if (
            not self.api
            or self.closed
            or self.paused
            or data["connection"] != "connected"
        ):
            return None, {}
        readings = dict(data["readings"])
        if self.owner_verified:
            readings.update(
                {
                    key: item
                    for key, item in self.saved_details.items()
                    if key.startswith("tyre")
                }
            )
        if self.odometer:
            readings["odometer"] = self.odometer
        return self.history_key(), readings

    async def snapshot(self, data, owner):
        async with self.lock:
            if self.api and not self.api.is_logged_in:
                if self.remembered:
                    await self.forget()
                await self._clear()
            if self.api and self.vin and monotonic() >= self.next_check:
                token = PRIVATE_REQUEST.set(True)
                try:
                    async with asyncio.timeout(12):
                        await self._read()
                except Exception:  # noqa: BLE001 - MG errors may include the full account response
                    if not self.api.is_logged_in:
                        if self.remembered:
                            await self.forget()
                        await self._clear()
                    else:
                        self.status = "offline"
                        self.values = {}
                        self.saved_details = {}
                        self.odometer = None
                        self.next_check = monotonic() + 600
                finally:
                    PRIVATE_REQUEST.reset(token)
            return {
                "model": data["model"],
                "readings": (
                    {**self.values, **self.saved_details}
                    if owner and self.owner_verified and not self.paused
                    else self.values
                ),
                "connection": self.status,
                "owner": owner,
            }
