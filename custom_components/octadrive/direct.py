"""One volatile EU iSMART session per profile. Poll only SAIC's saved status."""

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
from types import SimpleNamespace

from saic_ismart_client_ng import SaicApi
from saic_ismart_client_ng.model import SaicApiConfiguration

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


def cached_readings(response):
    """Drop GPS, identifiers and everything except validated cached readings."""
    raw = response.basicVehicleStatus or {}
    stamp = response.statusTime
    if type(stamp) is not int or not 946684800 <= stamp <= datetime.now(UTC).timestamp() + 300:
        return {}
    updated = datetime.fromtimestamp(stamp, UTC).isoformat()
    values = {}
    for field, key, limit in (
        ("battery", "extendedData1", 100),
        ("charging", "extendedData2", 1),
        ("range", "fuelRangeElec", 15000),
    ):
        value = raw.get(key)
        if type(value) is not int or not 0 <= value <= limit:
            continue
        if field == "range":
            value = round(value / 16.09344, 1)
        elif field == "charging":
            value = bool(value)
        values[field] = {"value": value, "updated": updated}
    cabin = raw.get("interiorTemperature")
    if type(cabin) is int and -40 <= cabin <= 85:
        values["cabin"] = {"value": cabin, "updated": updated}
    locked = raw.get("lockStatus")
    if type(locked) is int and locked in (0, 1):
        values["locked"] = {"value": bool(locked), "updated": updated}
    return values


def live_details(response):
    """Select dated readings and a valid GPS fix for a single owner request."""
    basic = response.basicVehicleStatus
    values = {
        field: getattr(basic, field, None)
        for field in (
            "extendedData1",
            "extendedData2",
            "fuelRangeElec",
            "interiorTemperature",
            "lockStatus",
        )
    }
    readings = cached_readings(
        SimpleNamespace(basicVehicleStatus=values, statusTime=response.statusTime)
    )
    gps = response.gpsPosition
    position = getattr(getattr(gps, "wayPoint", None), "position", None)
    lat, lon = getattr(position, "latitude", None), getattr(position, "longitude", None)
    stamp = getattr(gps, "timeStamp", None)
    location = None
    if (
        getattr(gps, "gpsStatus", None) in (2, 3)
        and type(lat) is int
        and type(lon) is int
        and abs(lat) <= 90_000_000
        and abs(lon) <= 180_000_000
        and (lat or lon)
        and type(stamp) is int
        and 946684800 <= stamp <= datetime.now(UTC).timestamp() + 300
    ):
        location = {
            "latitude": lat / 1_000_000,
            "longitude": lon / 1_000_000,
            "updated": datetime.fromtimestamp(stamp, UTC).isoformat(),
        }
    return {"readings": readings, "location": location}


class DriverSession:
    def __init__(self, hass, driver_only=False):
        self.hass = hass
        self.driver_only = driver_only
        self.handle = secrets.token_urlsafe()
        self.owner_verified = False
        self.grants = {}
        self.grant_expiry = {}
        self.history = deque(maxlen=30)
        self.paused = False
        self.challenge = None
        self.browser = None
        self.next_action = 0
        self.busy = False
        self.api = self.vin = None
        self.lock = asyncio.Lock()
        self.next_check = self.next_login = 0
        self.values = {}
        self.odometer = None
        self.closed = False
        self.status = "disconnected"

    async def _clear(self):
        self.handle = secrets.token_urlsafe()
        self.owner_verified = False
        self.grants.clear()
        self.grant_expiry.clear()
        self.history.clear()
        self.paused = False
        self.challenge = self.browser = None
        api, self.api = self.api, None
        self.vin = None
        self.values = {}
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

    async def manage(self, payload, browser=None):
        """Only called by the authorised driver through the HTTPS view."""
        async with self.lock:
            if self.closed:
                return "unavailable"
            if payload.get("action") == "disconnect":
                await self._clear()
                return "disconnected"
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
            if monotonic() < self.next_login:
                return "wait"
            self.next_login = monotonic() + 30
            return await self._connect(email, password, suffix, browser)

    async def _connect(self, email, password, suffix, browser):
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
                    v.vin for v in vehicles if v.vin and v.vin.upper().endswith(suffix.upper())
                }
                if len(matches) != 1:
                    return "choose" if len(matches) > 1 else "missing"
                self.vin = matches.pop()
                self.owner_verified = any(
                    v.vin == self.vin and v.isSubaccount is False for v in vehicles
                )
                await self._read()
                return self.status
        except Exception:  # noqa: BLE001 - MG errors may include the full account response
            return "failed"
        finally:
            config.secret = ""
            PRIVATE_REQUEST.reset(token)
            if self.status not in ("connected", "no_data"):
                await self._clear()

    async def _read(self):
        response = await self.api.get_vehicle_status_cached(self.vin)
        self.values = cached_readings(response)
        raw = (response.basicVehicleStatus or {}).get("mileage")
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
        if not self.api or self.closed or self.paused or data["connection"] != "connected":
            return None, {}
        readings = dict(data["readings"])
        if self.odometer:
            readings["odometer"] = self.odometer
        return self.history_key(), readings

    async def snapshot(self, data, owner):
        async with self.lock:
            if self.api and not self.api.is_logged_in:
                await self._clear()
            if self.api and self.vin and monotonic() >= self.next_check:
                token = PRIVATE_REQUEST.set(True)
                try:
                    async with asyncio.timeout(12):
                        await self._read()
                except Exception:  # noqa: BLE001 - MG errors may include the full account response
                    if not self.api.is_logged_in:
                        await self._clear()
                    else:
                        self.status = "offline"
                        self.values = {}
                        self.next_check = monotonic() + 600
                finally:
                    PRIVATE_REQUEST.reset(token)
            return {
                "model": data["model"],
                "readings": self.values,
                "connection": self.status,
                "owner": owner,
            }
