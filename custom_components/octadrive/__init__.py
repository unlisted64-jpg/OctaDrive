"""Vehicle status and explicitly delegated door actions over Home Assistant HTTPS."""

from datetime import timedelta
from pathlib import Path

from aiohttp import web
from homeassistant.auth.permissions.const import POLICY_READ
from homeassistant.components.http import (
    KEY_HASS,
    KEY_HASS_REFRESH_TOKEN_ID,
    KEY_HASS_USER,
    HomeAssistantView,
    StaticPathConfig,
)
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_time_interval

from .access import add_door_controls, handle_door_request, pair_device
from .demo import demo_cars
from .direct import DRIVER_ONLY, DriverSession
from .drive_history import VehicleHistory
from .logins import SavedLogin, android_devices
from .vehicle import DOMAIN, snapshot


async def async_setup(hass, config):
    # Only the UI shell is public. User-installed artwork requires an HA session.
    card = Path(__file__).with_name("octadrive-card.js")
    await hass.http.async_register_static_paths(
        [
            StaticPathConfig("/octadrive/octadrive-card.js", str(card), False),
            StaticPathConfig(
                "/octadrive/app.html", str(card.with_name("app.html")), False
            ),
        ]
    )
    hass.data[DOMAIN] = {}
    hass.data["octadrive_sessions"] = {}
    hass.data["octadrive_history"] = {}
    hass.http.register_view(ArtworkView())
    hass.http.register_view(GarageView())
    return True


async def async_setup_entry(hass, entry):
    if "owner" in entry.data:
        session = DriverSession(hass, entry.data["model"] == DRIVER_ONLY, entry)
        await session.restore()
        hass.data["octadrive_sessions"][entry.entry_id] = session

        async def stop(event):
            await session.close()

        entry.async_on_unload(
            hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, stop)
        )
        if not session.driver_only and getattr(entry, "options", {}).get(
            "background_history"
        ):
            history = VehicleHistory(hass, entry.entry_id, session)
            await history.load()
            hass.data["octadrive_history"][entry.entry_id] = history
            entry.async_on_unload(
                async_track_time_interval(
                    hass,
                    history.collect,
                    timedelta(minutes=10),
                    cancel_on_shutdown=True,
                )
            )
    if entry.data.get("demo") or entry.data.get("sensors"):
        await hass.config_entries.async_forward_entry_setups(entry, ["sensor"])
    data = entry.data
    if (
        "owner" in data
        and data["model"] != DRIVER_ONLY
        and "viewers" in getattr(entry, "options", {})
    ):
        data = {**data, "viewers": sorted({data["owner"], *entry.options["viewers"]})}
    hass.data[DOMAIN][entry.entry_id] = data
    return True


async def async_unload_entry(hass, entry):
    if (
        entry.data.get("demo") or entry.data.get("sensors")
    ) and not await hass.config_entries.async_unload_platforms(entry, ["sensor"]):
        return False
    hass.data[DOMAIN].pop(entry.entry_id, None)
    hass.data["octadrive_history"].pop(entry.entry_id, None)
    if session := hass.data["octadrive_sessions"].pop(entry.entry_id, None):
        await session.close()
    return True


async def async_remove_entry(hass, entry):
    if "owner" in entry.data:
        await hass.async_add_executor_job(SavedLogin(hass, entry).remove)


class ArtworkView(HomeAssistantView):
    url = "/api/octadrive/artwork"
    name = "api:octadrive:artwork"
    requires_auth = True

    async def get(self, request):
        user = request.get(KEY_HASS_USER)
        if (
            not request.secure
            or not user
            or not user.is_active
            or user.system_generated
        ):
            raise web.HTTPForbidden()
        hass = request.app[KEY_HASS]
        # HACS replaces the component folder during updates. Prefer the local pack.
        for path in (
            Path(hass.config.path("octadrive", "vehicle-art.json")),
            Path(__file__).with_name("vehicle-art.json"),
        ):
            if await hass.async_add_executor_job(path.is_file):
                return web.FileResponse(
                    path, headers={"Cache-Control": "private, no-store"}
                )
        return self.json({}, headers={"Cache-Control": "private, no-store"})


class GarageView(HomeAssistantView):
    """Resolve vehicle references only from server-side profiles."""

    url = "/api/octadrive/garage"
    name = "api:octadrive:garage"
    requires_auth = True
    max_body_size = 4096

    async def post(self, request):
        """Use the signed-in driver as the caller, regardless of the requested car."""
        headers = {"Cache-Control": "private, no-store"}
        user = request.get(KEY_HASS_USER)
        if (
            not request.secure
            or not user
            or not user.is_active
            or user.system_generated
            or request.content_type != "application/json"
        ):
            return self.json_message("Access denied", 403, headers=headers)
        hass = request.app[KEY_HASS]
        for key, data in hass.data[DOMAIN].items():
            if data.get("owner") != user.id:
                continue
            session = hass.data["octadrive_sessions"][key]
            try:
                payload = await request.json()
            except ValueError:
                payload = None
            if not isinstance(payload, dict):
                return self.json_message("Invalid request", 400, headers=headers)
            browser = request.get(KEY_HASS_REFRESH_TOKEN_ID)
            if payload.get("action") == "inbox":
                return self.json(await session.inbox(payload, browser), headers=headers)
            if payload.get("action") in ("devices", "sign_out_device"):
                return self.json(
                    android_devices(hass, user, browser, session, payload),
                    headers=headers,
                )
            if payload.get("action") in ("pair_code", "pair_device", "unpair"):
                return self.json(
                    pair_device(session, browser, payload), headers=headers
                )
            if payload.get("action") not in ("connect", "disconnect", "forget"):
                for target_id, target in hass.data["octadrive_sessions"].items():
                    if target.handle == payload.get("target"):
                        output = await handle_door_request(
                            payload,
                            session,
                            target,
                            hass.data[DOMAIN][target_id],
                            user.id,
                            browser,
                        )
                        return self.json(output, headers=headers)
                return self.json_message("Access denied", 403, headers=headers)
            result = await session.manage(payload, browser)
            return self.json({"status": result}, headers=headers)
        return self.json_message("Access denied", 403, headers=headers)

    async def get(self, request):
        headers = {"Cache-Control": "private, no-store"}
        user = request.get(KEY_HASS_USER)
        if (
            not request.secure
            or user is None
            or not user.is_active
            or user.system_generated
        ):
            return self.json_message("Access denied", 403, headers=headers)
        hass = request.app[KEY_HASS]
        if getattr(request, "query", {}).get("session") == "1":
            return self.json({"active": True}, headers=headers)
        if getattr(request, "query", {}).get("demo") == "1":
            enabled = any(d.get("demo") for d in hass.data[DOMAIN].values())
            return self.json(demo_cars() if enabled else [], headers=headers)
        registry = er.async_get(hass)

        def allowed(entity_id):
            return user.permissions.check_entity(entity_id, POLICY_READ)

        cars = []
        sessions = hass.data["octadrive_sessions"]
        actor = next(
            (
                sessions.get(k)
                for k, d in hass.data[DOMAIN].items()
                if d.get("owner") == user.id
            ),
            None,
        )
        users = {}
        if actor:
            users = {
                u.id: u.name or "Unnamed user"
                for u in await hass.auth.async_get_users()
                if u.is_active and not u.system_generated
            }
        for key, data in list(hass.data[DOMAIN].items()):
            if data.get("demo"):
                continue
            if "owner" in data:
                if user.id in data["viewers"]:
                    session = hass.data["octadrive_sessions"].get(key)
                    if session:
                        car = await session.snapshot(data, user.id == data["owner"])
                        if not session.closed:
                            if user.id == data["owner"]:
                                car["remembered"] = session.remembered
                                car["loginError"] = session.login_error
                                car["deviceManagement"] = True
                            if user.id == data["owner"] and not session.driver_only:
                                history = hass.data["octadrive_history"].get(key)
                                car["historyEnabled"] = history is not None
                                if history is not None:
                                    car["recordedHistory"] = history.events()
                                    if session.owner_verified and not session.paused:
                                        car["pressureHistory"] = history.pressures()
                                    car["historyStatus"] = (
                                        "paused" if session.paused else session.status
                                    )
                            add_door_controls(
                                car,
                                session,
                                actor,
                                data,
                                user.id,
                                request.get(KEY_HASS_REFRESH_TOKEN_ID),
                                users,
                            )
                            cars.append(car)
                continue
            car = snapshot(data, user.id, registry.async_get, allowed, hass.states.get)
            if car is not None:
                cars.append(car)
        return self.json(cars, headers=headers)
