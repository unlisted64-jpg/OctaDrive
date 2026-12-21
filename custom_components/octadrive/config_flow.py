"""Configure direct iSMART profiles or map existing SAIC MQTT entities."""

try:
    import probatio as vol
except ImportError:
    import voluptuous as vol

from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import selector

from .direct import DRIVER_ONLY
from .vehicle import DOMAIN, FIELDS, MODELS


class OctaDriveFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return BackgroundHistoryOptions()

    async def async_step_user(self, user_input=None):
        return self.async_show_menu(step_id="user", menu_options=["demo", "direct", "mqtt"])

    async def async_step_demo(self, user_input=None):
        if user_input is None:
            return self.async_show_form(step_id="demo", data_schema=vol.Schema({}))
        await self.async_set_unique_id("simulator")
        self._abort_if_unique_id_configured()
        return self.async_create_entry(title="Demo garage", data={"demo": True})

    async def _users(self):
        return {
            user.id: user.name or "Home Assistant user"
            for user in await self.hass.auth.async_get_users()
            if user.is_active and not user.system_generated
        }

    async def async_step_direct(self, user_input=None):
        users = await self._users()
        if not users:
            return self.async_abort(reason="no_users")
        options = [{"value": uid, "label": name} for uid, name in users.items()]
        errors = {}
        if user_input is not None:
            owner = user_input["owner"]
            viewers = sorted(set(user_input.get("viewers", [])) | {owner})
            if user_input["model"] == DRIVER_ONLY:
                viewers = [owner]
            if not set(viewers).issubset(users):
                errors["base"] = "invalid_viewers"
            else:
                await self.async_set_unique_id("direct-" + owner)
                self._abort_if_unique_id_configured()
                model = user_input["model"]
                return self.async_create_entry(
                    title=model,
                    data={
                        "model": model,
                        "owner": owner,
                        "viewers": viewers,
                        "sensors": model != DRIVER_ONLY
                        and user_input.get("sensors", False),
                    },
                )
        return self.async_show_form(
            step_id="direct",
            errors=errors,
            data_schema=vol.Schema(
                {
                    vol.Required("model"): selector.SelectSelector(
                        {"options": [*MODELS, DRIVER_ONLY]}
                    ),
                    vol.Required("owner"): selector.SelectSelector({"options": options}),
                    vol.Optional("sensors", default=False): selector.BooleanSelector(),
                    vol.Optional("viewers"): selector.SelectSelector(
                        {"multiple": True, "options": options}
                    ),
                }
            ),
        )

    async def async_step_mqtt(self, user_input=None):
        users = await self._users()
        if not users:
            return self.async_abort(reason="no_users")

        errors = {}
        if user_input is not None:
            registry = er.async_get(self.hass)
            sources = {}
            device = None
            for key, domains in FIELDS.items():
                if not user_input.get(key):
                    continue
                entity = registry.async_get(user_input[key])
                if (
                    not entity
                    or entity.platform != "mqtt"
                    or entity.disabled
                    or entity.domain not in domains
                    or not entity.device_id
                    or entity.id in sources.values()
                    or (device and device != entity.device_id)
                ):
                    errors["base"] = "invalid_sources"
                    break
                device = entity.device_id
                sources[key] = entity.id

            viewers = user_input.get("viewers", [])
            if not viewers or not set(viewers).issubset(users):
                errors["base"] = "invalid_viewers"
            elif "battery" not in sources:
                errors["base"] = "invalid_sources"
            else:
                battery = self.hass.states.get(user_input["battery"])
                if battery and battery.attributes.get("unit_of_measurement") not in (
                    None,
                    "%",
                ):
                    errors["base"] = "invalid_sources"
            if not errors:
                await self.async_set_unique_id(device)
                self._abort_if_unique_id_configured()
                model = user_input["model"]
                return self.async_create_entry(
                    title=model,
                    data={
                        "model": model,
                        "device": device,
                        "sources": sources,
                        "viewers": viewers,
                    },
                )

        schema = {
            vol.Required("model"): selector.SelectSelector({"options": list(MODELS)}),
            vol.Required("viewers"): selector.SelectSelector(
                {
                    "multiple": True,
                    "options": [
                        {"value": uid, "label": name} for uid, name in users.items()
                    ],
                }
            ),
        }
        for key, domains in FIELDS.items():
            field = vol.Required(key) if key == "battery" else vol.Optional(key)
            schema[field] = selector.EntitySelector(
                {"filter": [{"integration": "mqtt", "domain": domains}]}
            )
        return self.async_show_form(
            step_id="mqtt", data_schema=vol.Schema(schema), errors=errors
        )


class BackgroundHistoryOptions(config_entries.OptionsFlowWithReload):
    async def async_step_init(self, user_input=None):
        entry = self.config_entry
        if "owner" not in entry.data or entry.data["model"] == DRIVER_ONLY:
            return self.async_abort(reason="history_direct_only")
        owner = entry.data["owner"]
        viewers = {
            user.id: user.name or "Home Assistant user"
            for user in await self.hass.auth.async_get_users()
            if user.is_active and not user.system_generated and user.id != owner
        }
        errors = {}
        if user_input is not None:
            selected = user_input.get("viewers", [])
            if set(selected).issubset(viewers):
                return self.async_create_entry(
                    title="", data={**user_input, "viewers": sorted(set(selected))}
                )
            errors["base"] = "invalid_viewers"
        existing = entry.options.get("viewers", entry.data["viewers"])
        return self.async_show_form(
            step_id="init",
            errors=errors,
            data_schema=vol.Schema(
                {
                    vol.Required(
                        "background_history",
                        default=entry.options.get("background_history", False),
                    ): selector.BooleanSelector(),
                    vol.Optional(
                        "viewers", default=[uid for uid in existing if uid in viewers]
                    ): selector.SelectSelector(
                        {
                            "multiple": True,
                            "options": [
                                {"value": uid, "label": name}
                                for uid, name in viewers.items()
                            ],
                        }
                    ),
                }
            ),
        )
