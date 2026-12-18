"""Opt-in battery, range and charging sensors. MQTT already provides its own entities."""

from datetime import timedelta

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.helpers.device_registry import DeviceInfo

from .demo import demo_cars
from .vehicle import DOMAIN

SCAN_INTERVAL = timedelta(minutes=1)
FIELDS = {
    "battery": ("Battery", SensorDeviceClass.BATTERY, "%"),
    "range": ("Estimated range", SensorDeviceClass.DISTANCE, "mi"),
    "charging": ("Charging", SensorDeviceClass.ENUM, None),
}


async def async_setup_entry(hass, entry, async_add_entities):
    if entry.data.get("demo"):
        cars = [(i, car["model"]) for i, car in enumerate(demo_cars())]
    else:
        cars = [(None, entry.data["model"])]
    async_add_entities(
        [VehicleSensor(entry, index, name, key) for index, name in cars for key in FIELDS],
        True,
    )


class VehicleSensor(SensorEntity):
    _attr_has_entity_name = True

    def __init__(self, entry, index, name, key):
        self.entry = entry
        self.index = index
        self.key = key
        device = entry.entry_id if index is None else f"{entry.entry_id}_{index}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, device)}, name=name)
        self._attr_unique_id = f"{device}_{key}"
        self._attr_name, self._attr_device_class, self._attr_native_unit_of_measurement = (
            FIELDS[key]
        )
        if key == "charging":
            self._attr_options = ["charging", "idle"]
        self._attr_available = False

    async def async_update(self):
        if self.index is not None:
            car = demo_cars()[self.index]
        else:
            session = self.hass.data["octadrive_sessions"].get(self.entry.entry_id)
            # The session serialises reads and limits all consumers to one check per 10 min.
            car = await session.snapshot(self.entry.data, False) if session else {}
        item = car.get("readings", {}).get(self.key)
        self._attr_available = bool(item)
        self._attr_native_value = None
        self._attr_extra_state_attributes = {"simulated": self.index is not None}
        if item:
            self._attr_extra_state_attributes["reported_at"] = item["updated"]
            value = item["value"]
            if self.key == "charging":
                value = "charging" if value else "idle"
            self._attr_native_value = value
