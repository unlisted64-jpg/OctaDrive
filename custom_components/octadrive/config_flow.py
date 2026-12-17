"""Map an existing SAIC MQTT device to a private vehicle profile."""

try:
    import probatio as vol
except ImportError:
    import voluptuous as vol

from homeassistant import config_entries
from homeassistant.helpers import entity_registry as er, selector

from .vehicle import DOMAIN, FIELDS, MODELS


class OctaDriveFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input=None):
        users = {
            user.id: user.name or "Home Assistant user"
            for user in await self.hass.auth.async_get_users()
            if user.is_active and not user.system_generated
        }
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
                if (not entity or entity.platform != "mqtt" or entity.disabled
                        or entity.domain not in domains or not entity.device_id
                        or entity.id in sources.values()
                        or (device and device != entity.device_id)):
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
                if battery and battery.attributes.get("unit_of_measurement") not in (None, "%"):
                    errors["base"] = "invalid_sources"
            if not errors:
                await self.async_set_unique_id(device)
                self._abort_if_unique_id_configured()
                model = user_input["model"]
                return self.async_create_entry(
                    title=model,
                    data={"model": model, "device": device, "sources": sources,
                          "viewers": viewers},
                )

        schema = {
            vol.Required("model"): selector.SelectSelector({"options": list(MODELS)}),
            vol.Required("viewers"): selector.SelectSelector({
                "multiple": True,
                "options": [{"value": uid, "label": name} for uid, name in users.items()],
            }),
        }
        for key, domains in FIELDS.items():
            field = vol.Required(key) if key == "battery" else vol.Optional(key)
            schema[field] = selector.EntitySelector({
                "filter": [{"integration": "mqtt", "domain": domains}]
            })
        return self.async_show_form(
            step_id="user", data_schema=vol.Schema(schema), errors=errors
        )
