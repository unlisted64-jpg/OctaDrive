"""Run with pytest and Home Assistant Core. No broker, network or account required."""

import json
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant.core import State
from homeassistant.helpers import entity_registry as er

from custom_components import octadrive as od
from custom_components.octadrive.config_flow import OctaDriveFlow
from custom_components.octadrive.vehicle import MODELS, reading


def entity(name, device):
    return NS(id="registry_" + name, entity_id="sensor." + name, platform="mqtt",
              domain="sensor", device_id=device, disabled=False)


@pytest.fixture
def setup(monkeypatch):
    entries = [entity("battery_a", "A"), entity("range_a", "A"), entity("battery_b", "B")]
    index = {key: e for e in entries for key in (e.id, e.entity_id)}
    monkeypatch.setattr(er, "async_get", lambda hass: NS(async_get=index.get))
    people = [NS(id=name, is_active=True, name=name, system_generated=False)
              for name in ("first", "second", "other")]
    states = {
        e.entity_id: State(e.entity_id, val, {"unit_of_measurement": unit,
                                               "private": "secret_location"})
        for e, val, unit in zip(entries, ["73", "160.9344", "88"], ["%", "km", "%"])
    }
    hass = NS(data={}, http=Mock(), states=states, auth=NS(async_get_users=AsyncMock(return_value=people)))
    return hass, people, index


def profile(i):
    return {"model": MODELS[i], "viewers": ["first", "second"],
            "battery": "sensor.battery_" + "ab"[i]}


async def configure(hass, data):
    flow = OctaDriveFlow()
    flow.hass = hass
    flow.async_set_unique_id = AsyncMock()
    flow._abort_if_unique_id_configured = Mock()
    form = await flow.async_step_user()
    return await flow.async_step_user(form["data_schema"](data))


@pytest.mark.asyncio
async def test_garage(setup):
    hass, people, index = setup
    await od.async_setup(hass, {})
    view = hass.http.register_view.call_args.args[0]
    assert view.requires_auth
    cars = []
    for i in range(2):
        data = profile(i)
        if i == 0:
            data["range"] = "sensor.range_a"
        result = await configure(hass, data)
        entry = NS(entry_id=str(i), data=result["data"])
        cars.append(entry)
        await od.async_setup_entry(hass, entry)

    async def read(user, denied=""):
        user.permissions = NS(check_entity=lambda eid, policy: eid != denied)
        req = NS(secure=True, app={od.KEY_HASS: hass}, get={od.KEY_HASS_USER: user}.get)
        response = await view.get(req)
        assert response.headers["Cache-Control"] == "private, no-store"
        return json.loads(response.body)

    for user in people[:2]:
        data = await read(user)
        assert [item["readings"]["battery"]["value"] for item in data] == [73, 88]
        assert data[0]["readings"]["range"]["value"] == 100
        for private in ("sensor.", "registry_", "secret_location", "first"):
            assert private not in json.dumps(data)
    assert await read(people[2]) == []
    assert "range" not in (await read(people[0], "sensor.range_a"))[0]["readings"]
    assert len(await read(people[0], "sensor.battery_b")) == 1
    hass.states.pop("sensor.battery_b")
    assert (await read(people[0]))[1]["readings"] == {}
    index["registry_battery_b"].device_id = "A"
    assert len(await read(people[0])) == 1
    await od.async_unload_entry(hass, cars[0])
    assert not await read(people[0])


@pytest.mark.asyncio
async def test_reject_mixed_devices_and_users(setup):
    hass, people, _ = setup
    bad = await configure(hass, dict(profile(1), range="sensor.range_a"))
    assert bad["errors"]["base"] == "invalid_sources"
    bad = await configure(hass, dict(profile(0), viewers=[]))
    assert bad["errors"]["base"] == "invalid_viewers"


@pytest.mark.asyncio
@pytest.mark.parametrize("secure,active,system", [
    (False, True, False), (True, False, False), (True, True, True), (True, None, False)
])
async def test_reject_insecure_and_unauthorized_requests(secure, active, system):
    user = NS(is_active=active, system_generated=system) if active is not None else None
    req = NS(secure=secure, get={od.KEY_HASS_USER: user}.get)
    assert (await od.GarageView().get(req)).status == 403


@pytest.mark.parametrize("key,eid,value,unit,expected", [
    ("battery", "sensor.a", "nan", "%", None),
    ("battery", "sensor.a", "101", "%", None),
    ("battery", "sensor.a", "50", "kWh", None),
    ("battery", "sensor.a", "0", "%", 0),
    ("cabin", "sensor.a", "68", "°F", 20),
    ("range", "sensor.a", "100", "mi", 100),
    ("charging", "switch.a", "on", None, True),
    ("locked", "lock.a", "locked", None, True),
    ("locked", "lock.a", "unavailable", None, None),
    ("locked", "binary_sensor.a", "on", None, False),
])
def test_reading(key, eid, value, unit, expected):
    assert reading(key, State(eid, value, {
        "unit_of_measurement": unit, "device_class": "lock"
    })) == expected
