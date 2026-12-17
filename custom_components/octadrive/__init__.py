"""Read-only projection of vehicle states through Home Assistant HTTPS."""

from homeassistant.auth.permissions.const import POLICY_READ
from homeassistant.components.http import KEY_HASS, KEY_HASS_USER, HomeAssistantView
from homeassistant.helpers import entity_registry as er

from .vehicle import DOMAIN, snapshot


async def async_setup(hass, config):
    hass.data[DOMAIN] = {}
    hass.http.register_view(GarageView())
    return True


async def async_setup_entry(hass, entry):
    hass.data[DOMAIN][entry.entry_id] = entry.data
    return True


async def async_unload_entry(hass, entry):
    hass.data[DOMAIN].pop(entry.entry_id, None)
    return True


class GarageView(HomeAssistantView):
    """No client-supplied entity IDs, account identifiers or control commands."""

    url = "/api/octadrive/garage"
    name = "api:octadrive:garage"
    requires_auth = True

    async def get(self, request):
        headers = {"Cache-Control": "private, no-store"}
        user = request.get(KEY_HASS_USER)
        if (not request.secure or user is None or not user.is_active
                or user.system_generated):
            return self.json_message("Access denied", 403, headers=headers)
        hass = request.app[KEY_HASS]
        registry = er.async_get(hass)

        def allowed(entity_id):
            return user.permissions.check_entity(entity_id, POLICY_READ)

        cars = []
        for data in hass.data[DOMAIN].values():
            car = snapshot(data, user.id, registry.async_get, allowed, hass.states.get)
            if car is not None:
                cars.append(car)
        return self.json(cars, headers=headers)
