"""Run with pytest and Home Assistant Core. No broker, network or account required."""

import json
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant.core import State
from homeassistant.helpers import entity_registry as er

from custom_components import octadrive as od
from custom_components.octadrive import direct
from custom_components.octadrive.config_flow import OctaDriveFlow
from custom_components.octadrive.drive_history import append_report
from custom_components.octadrive.vehicle import MODELS, reading


def test_history_records_only_newer_reports_and_ignores_odometer_resets():
    state = {}

    def reading_at(minute, charging, km, battery):
        stamp = f"2026-01-01T00:{minute:02d}:00+00:00"
        return {
            field: {"value": value, "updated": stamp}
            for field, value in (
                ("charging", charging),
                ("odometer", km),
                ("battery", battery),
            )
        }

    now = 1767227400
    first = reading_at(1, True, 1000, 55)
    assert append_report(state, first, now)
    assert not append_report(state, first, now)
    assert append_report(state, reading_at(11, False, 1000, 74), now)
    assert append_report(state, reading_at(21, False, 1010, 72), now)
    assert append_report(state, reading_at(24, False, 12, 72), now)
    assert [event["kind"] for event in state["events"]] == ["distance", "charge"]
    assert state["events"][0]["km"] == 10
    assert (state["events"][1]["from"], state["events"][1]["to"]) == (55, 74)


def entity(name, device):
    return NS(
        id="registry_" + name,
        entity_id="sensor." + name,
        platform="mqtt",
        domain="sensor",
        device_id=device,
        disabled=False,
    )


@pytest.fixture
def setup(monkeypatch):
    entries = [
        entity("battery_a", "A"),
        entity("range_a", "A"),
        entity("battery_b", "B"),
    ]
    index = {key: e for e in entries for key in (e.id, e.entity_id)}
    monkeypatch.setattr(er, "async_get", lambda hass: NS(async_get=index.get))
    people = [
        NS(id=name, is_active=True, name=name, system_generated=False)
        for name in ("first", "second", "other")
    ]
    states = {
        e.entity_id: State(
            e.entity_id,
            val,
            {"unit_of_measurement": unit, "private": "secret_location"},
        )
        for e, val, unit in zip(entries, ["73", "160.9344", "88"], ["%", "km", "%"])
    }
    hass = NS(
        data={},
        http=Mock(async_register_static_paths=AsyncMock()),
        states=states,
        auth=NS(async_get_users=AsyncMock(return_value=people)),
    )
    return hass, people, index


def profile(i):
    return {
        "model": MODELS[i],
        "viewers": ["first", "second"],
        "battery": "sensor.battery_" + "ab"[i],
    }


async def configure(hass, data):
    flow = OctaDriveFlow()
    flow.hass = hass
    flow.async_set_unique_id = AsyncMock()
    flow._abort_if_unique_id_configured = Mock()
    form = await flow.async_step_mqtt()
    return await flow.async_step_mqtt(form["data_schema"](data))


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
    hass, _, _ = setup
    bad = await configure(hass, dict(profile(1), range="sensor.range_a"))
    assert bad["errors"]["base"] == "invalid_sources"
    bad = await configure(hass, dict(profile(0), viewers=[]))
    assert bad["errors"]["base"] == "invalid_viewers"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "secure,active,system",
    [
        (False, True, False),
        (True, False, False),
        (True, True, True),
        (True, None, False),
    ],
)
async def test_reject_insecure_and_unauthorized_requests(secure, active, system):
    user = NS(is_active=active, system_generated=system) if active is not None else None
    req = NS(secure=secure, get={od.KEY_HASS_USER: user}.get)
    assert (await od.GarageView().get(req)).status == 403


@pytest.mark.parametrize(
    "key,eid,value,unit,expected",
    [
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
    ],
)
def test_reading(key, eid, value, unit, expected):
    assert (
        reading(
            key,
            State(eid, value, {"unit_of_measurement": unit, "device_class": "lock"}),
        )
        == expected
    )


def request(hass, person, **payload):
    return NS(
        secure=True,
        content_type="application/json",
        app={od.KEY_HASS: hass},
        get={od.KEY_HASS_USER: person}.get,
        json=AsyncMock(return_value=payload),
    )


class FakeMG:
    def __init__(self, config):
        self.config = config
        self.is_logged_in = False
        self.close = AsyncMock()
        self.get_vehicle_status_cached = AsyncMock(
            return_value=NS(
                basicVehicleStatus={
                    "extendedData1": 75,
                    "fuelRangeElec": 1610,
                    "extendedData2": 0,
                    "vin": "private",
                },
                gpsPosition={"location": "secret"},
                statusTime=1700000000,
            )
        )
        self.vehicle_list = AsyncMock(
            return_value=NS(vinList=[NS(vin="example123456", isSubaccount=False)])
        )

    async def login(self):
        assert self.config.base_uri.startswith("https://gateway-mg-eu.soimt.com/")
        assert self.config.password == "synthetic"
        self.is_logged_in = True

    def logout(self):
        self.is_logged_in = False


@pytest.fixture
def simulated(setup, monkeypatch, tmp_path):
    hass, people, _ = setup
    hass.bus = Mock()
    hass.config = NS(path=lambda *args: str(tmp_path.joinpath(*args)))
    hass.async_add_executor_job = AsyncMock(side_effect=lambda fn, *args: fn(*args))
    hass.auth.async_register_revoke_token_callback = Mock(return_value=Mock())
    hass.auth.async_get_refresh_token = Mock(
        side_effect=lambda key: next(
            (
                NS(user=user, token_type="normal", expire_at=None)
                for user in people
                if user.id == key
            ),
            None,
        )
    )
    monkeypatch.setattr(direct, "SaicApi", FakeMG)
    return hass, people


LOGIN = {
    "action": "connect",
    "email": "driver@example.invalid",
    "password": "synthetic",
}


@pytest.mark.asyncio
async def test_direct_access_and_expiry(simulated):
    hass, people = simulated
    await od.async_setup(hass, {})
    flow = OctaDriveFlow()
    flow.hass = hass
    flow.async_set_unique_id = AsyncMock()
    flow._abort_if_unique_id_configured = Mock()
    assert (await flow.async_step_user())["menu_options"] == ["demo", "direct", "mqtt"]
    schema = (await flow.async_step_direct())["data_schema"]
    data = (
        await flow.async_step_direct(
            schema({"owner": "first", "viewers": ["second"], "model": MODELS[0]})
        )
    )["data"]
    assert set(data) == {"owner", "model", "viewers", "sensors"}
    assert data["sensors"] is False
    entry = NS(entry_id="test", data=data, async_on_unload=Mock())
    await od.async_setup_entry(hass, entry)
    view = od.GarageView()
    req = request(hass, people[0], **LOGIN)
    req.secure = False
    assert (await view.post(req)).status == 403
    req.json.assert_not_called()
    assert (await view.post(request(hass, people[1], **LOGIN))).status == 403
    req.secure = True
    assert json.loads((await view.post(req)).body)["status"] == "connected"
    api = hass.data["octadrive_sessions"]["test"].api
    assert not api.config.password
    assert json.loads((await view.get(request(hass, people[2]))).body) == []
    response = await view.get(request(hass, people[1]))
    car = json.loads(response.body)[0]
    assert not car["owner"]
    assert car["readings"]["battery"]["value"] == 75
    assert car["readings"]["range"]["value"] == 100
    assert car["readings"]["charging"]["value"] is False
    assert all(
        x not in response.text for x in ("secret", "private", "123456", "synthetic")
    )
    api.get_vehicle_status_cached.assert_awaited_once_with("example123456")
    api.is_logged_in = False
    car = json.loads((await view.get(req)).body)[0]
    assert car["connection"] == "disconnected" and not car["readings"]
    api.close.assert_awaited_once()
    await od.async_unload_entry(hass, entry)


@pytest.mark.asyncio
async def test_multiple_vehicles_require_selection(simulated, monkeypatch):
    hass, _ = simulated
    session = direct.DriverSession(hass)

    def create(config):
        api = FakeMG(config)
        api.vehicle_list.return_value.vinList.append(
            NS(vin="example654321", isSubaccount=False)
        )
        return api

    monkeypatch.setattr(direct, "SaicApi", create)
    assert await session.manage(LOGIN) == "choose"
    assert session.api is None
    assert await session.manage(LOGIN) == "wait"
    session.next_login = 0
    assert await session.manage(dict(LOGIN, suffix="654321")) == "connected"
    session.api.get_vehicle_status_cached.assert_awaited_once_with("example654321")
    assert await session.manage({"action": "disconnect"}) == "disconnected"
    assert not session.values and session.api is None and session.vin is None


@pytest.mark.asyncio
async def test_failure_discards_session(simulated, monkeypatch):
    hass, _ = simulated
    session = direct.DriverSession(hass)
    monkeypatch.setattr(FakeMG, "login", AsyncMock(side_effect=RuntimeError("private")))
    assert await session.manage(LOGIN) == "failed"
    assert session.api is None
    assert not session.values


def test_invalid_cache():
    raw = {"extendedData1": 255, "extendedData2": 2, "fuelRangeElec": 65535}
    assert (
        direct.cached_readings(NS(statusTime=1700000000, basicVehicleStatus=raw)) == {}
    )
    assert (
        direct.cached_readings(
            NS(statusTime=None, basicVehicleStatus={"extendedData1": 50})
        )
        == {}
    )


@pytest.mark.asyncio
async def test_client_contract_without_network(setup, monkeypatch, caplog):
    """Run the installed MG client with a synthetic transport boundary."""
    import asyncio

    import httpx
    from saic_ismart_client_ng.net.client import SaicApiClient

    replies = [
        {"access_token": "synthetic_token_only", "expires_in": 120},
        {"vinList": [{"vin": "synthetic_vehicle"}]},
        {"statusTime": 1700000000, "basicVehicleStatus": {"extendedData1": 77}},
    ]
    calls = []

    async def send(self, request):
        calls.append((request.url.scheme, request.url.host, request.url.path))
        return httpx.Response(
            200, request=request, json={"code": 0, "data": replies.pop(0)}
        )

    monkeypatch.setattr(SaicApiClient, "send", send)
    hass, _, _ = setup
    hass.async_add_executor_job = asyncio.to_thread
    session = direct.DriverSession(hass)
    caplog.set_level("DEBUG", logger="saic_ismart_client_ng.api.base")
    try:
        assert await session.manage(LOGIN) == "connected", calls
        assert len(calls) == 3 and all(
            c[:2] == ("https", "gateway-mg-eu.soimt.com") for c in calls
        )
        assert calls[-1][2].endswith("/vehicle/status/cache")
        assert session.values["battery"]["value"] == 77
        assert "synthetic_token_only" not in caplog.text
        assert "synthetic_vehicle" not in caplog.text
    finally:
        await session.close()


@pytest.mark.asyncio
async def test_door_grant_and_revocation(simulated):
    hass, people = simulated
    await od.async_setup(hass, {})
    view = od.GarageView()
    first, second, _ = people

    async def post(person, action, browser=None, **kwargs):
        req = request(hass, person, action=action, **kwargs)
        req.get = {
            od.KEY_HASS_USER: person,
            od.KEY_HASS_REFRESH_TOKEN_ID: browser or person.id,
        }.get
        return json.loads((await view.post(req)).body)

    for i, person in enumerate([first, second]):
        data = {
            "owner": person.id,
            "viewers": [first.id, second.id],
            "model": MODELS[i],
        }
        await od.async_setup_entry(
            hass, NS(entry_id=person.id, data=data, async_on_unload=Mock())
        )
        assert (await post(person, **LOGIN))["status"] == "connected"

    car, driver = hass.data["octadrive_sessions"].values()
    hass.data["octadrive_history"][first.id] = NS(
        pressures=list,
        events=lambda: [{"kind": "distance", "time": 1767227400, "km": 2.5}],
    )
    driver.vin = "other_vehicle"
    car.api.unlock_vehicle = AsyncMock()
    driver.api.unlock_vehicle = AsyncMock(return_value=NS(failureType=0))
    driver.api.lock_vehicle = AsyncMock()
    req = request(hass, first)
    req.get = {od.KEY_HASS_USER: first, od.KEY_HASS_REFRESH_TOKEN_ID: first.id}.get
    profile = json.loads((await view.get(req)).body)[0]
    assert profile["recordedHistory"][0]["km"] == 2.5
    assert (
        "recordedHistory"
        not in json.loads((await view.get(request(hass, second))).body)[0]
    )
    grant = {"target": profile["target"], "driver": profile["drivers"][1]["key"]}
    door = {"target": profile["target"], "door": "unlock"}
    assert (await post(second, "prepare", **door))["status"] == "denied"
    assert (await post(second, "grant", **grant))["status"] == "denied"
    assert (await post(first, "grant", **grant))["status"] == "updated"
    assert (await post(second, "prepare", browser="different", **door))[
        "status"
    ] == "denied"
    assert (await post(second, "prepare", target=car.handle, door="start"))[
        "status"
    ] == "denied"
    nonce = (await post(second, "prepare", **door))["nonce"]
    assert (await post(first, "revoke", **grant))["status"] == "updated"
    assert (await post(second, "confirm", nonce=nonce, **door))["status"] == "denied"
    await post(first, "grant", **grant)
    assert (await post(second, "confirm", nonce=nonce, **door))["status"] == "denied"
    nonce = (await post(second, "prepare", **door))["nonce"]
    assert (await post(second, "confirm", nonce=nonce, **door))["status"] == "mg_access"
    driver.api.unlock_vehicle.assert_not_called()
    car.next_action = driver.next_action = 0
    driver.api.vehicle_list.return_value.vinList = [NS(vin=car.vin, isSubaccount=True)]
    nonce = (await post(second, "prepare", **door))["nonce"]
    assert (await post(second, "confirm", nonce=nonce, **door))["status"] == "submitted"
    assert (await post(second, "confirm", nonce=nonce, **door))["status"] == "denied"
    driver.api.unlock_vehicle.assert_awaited_once_with(car.vin)
    car.api.unlock_vehicle.assert_not_called()
    driver.api.lock_vehicle.assert_not_called()
    await post(first, "disconnect")
    assert not car.grants and car.handle != door["target"]


@pytest.mark.asyncio
async def test_guest_without_primary_car(simulated, monkeypatch):
    hass, _ = simulated
    guest = direct.DriverSession(hass, driver_only=True)

    def create(config):
        api = FakeMG(config)
        api.vehicle_list.return_value.vinList[0].isSubaccount = True
        return api

    monkeypatch.setattr(direct, "SaicApi", create)
    assert await guest.manage(LOGIN, "browser") == "connected"
    assert not guest.owner_verified
    guest.api.get_vehicle_status_cached.assert_not_awaited()
    await guest.close()


@pytest.mark.asyncio
async def test_hacs_package(setup):
    """Only custom_components/octadrive is copied into Home Assistant."""
    from pathlib import Path

    root = Path(__file__).parent
    component = root / "custom_components" / "octadrive"
    hacs = json.loads((root / "hacs.json").read_text())
    manifest = json.loads((component / "manifest.json").read_text())
    assert manifest["domain"] == component.name
    assert hacs["name"] == manifest["name"]
    assert manifest["version"] == "0.3.0a8"
    assert manifest["issue_tracker"].endswith("/issues")
    assert (component / "brand/icon.png").read_bytes().startswith(b"\x89PNG")
    hass, _, _ = setup
    await od.async_setup(hass, {})
    (paths,) = hass.http.async_register_static_paths.call_args.args
    card, app = paths
    assert app.url_path == "/octadrive/app.html"
    assert Path(app.path).is_file()
    assert card.url_path == "/octadrive/octadrive-card.js"
    assert Path(card.path).resolve() == (component / "octadrive-card.js").resolve()
    assert "octadrive-garage" in Path(card.path).read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_demo_isolated_from_real_sessions(setup):
    from custom_components.octadrive import sensor

    hass, people, _ = setup
    await od.async_setup(hass, {})
    hass.config_entries = NS(
        async_forward_entry_setups=AsyncMock(),
        async_unload_platforms=AsyncMock(return_value=True),
    )
    entry = NS(entry_id="sim", data={"demo": True})
    await od.async_setup_entry(hass, entry)
    assert hass.data["octadrive_sessions"] == {}
    add = Mock()
    await sensor.async_setup_entry(hass, entry, add)
    entities, update = add.call_args.args
    assert len(entities) == 6 and update
    assert len({e.unique_id for e in entities}) == 6
    for entity in entities:
        await entity.async_update()
        assert entity.available and entity.extra_state_attributes["simulated"]
    view = od.GarageView()
    req = request(hass, people[0])
    assert json.loads((await view.get(req)).body) == []
    req.query = {"demo": "1"}
    hass.data[od.DOMAIN]["real"] = {"owner": "first", "viewers": ["first"]}
    hass.data["octadrive_sessions"]["real"] = NS(snapshot=AsyncMock())
    cars = json.loads((await view.get(req)).body)
    assert len(cars) == 2 and all(car["demo"] and "target" not in car for car in cars)
    hass.data["octadrive_sessions"]["real"].snapshot.assert_not_called()
    await od.async_unload_entry(hass, entry)
    assert json.loads((await view.get(req)).body) == []


@pytest.mark.asyncio
async def test_live_sensor_disconnect(simulated):
    from custom_components.octadrive import sensor

    hass, _ = simulated
    await od.async_setup(hass, {})
    hass.config_entries = NS(async_forward_entry_setups=AsyncMock())
    entry = NS(
        entry_id="test",
        data={"model": MODELS[0], "owner": "first", "sensors": True},
        async_on_unload=Mock(),
    )
    await od.async_setup_entry(hass, entry)
    session = hass.data["octadrive_sessions"]["test"]
    await session.manage(LOGIN)
    add = Mock()
    await sensor.async_setup_entry(hass, entry, add)
    entities = add.call_args.args[0]
    for entity in entities:
        entity.hass = hass
        await entity.async_update()
        assert entity.available
    assert [e.native_value for e in entities] == [75, 100, "idle"]
    assert session.api.get_vehicle_status_cached.await_count == 1
    await session.close()
    for entity in entities:
        await entity.async_update()
        assert not entity.available and entity.native_value is None


@pytest.mark.asyncio
async def test_climate_and_charge_are_owner_only(simulated):
    from custom_components.octadrive.access import handle_door_request, viewer_key

    hass, _ = simulated
    owner, guest = direct.DriverSession(hass), direct.DriverSession(hass)
    for s in [owner, guest]:
        await s.manage(LOGIN, "browser")
    profile = {"owner": "first", "viewers": ["first", "second"]}

    async def send(op, actor=owner, **params):
        return await handle_door_request(
            {"action": op, "target": owner.handle, **params},
            actor,
            owner,
            profile,
            "first" if actor is owner else "second",
            "browser",
        )

    owner.api.control_charging = AsyncMock(return_value=NS())
    owner.api.stop_ac = AsyncMock(return_value=NS(failureType=0))
    await send("grant", driver=viewer_key(owner, "second"))
    assert (await send("prepare", guest, door="stop_ac"))["status"] == "denied"
    assert (await send("prepare", guest, door="stop_charge"))["status"] == "denied"
    assert (await send("pause", guest))["status"] == "denied"
    nonce = (await send("prepare", door="stop_charge"))["nonce"]
    assert (await send("confirm", door="stop_charge", nonce=nonce))[
        "status"
    ] == "submitted"
    owner.api.control_charging.assert_awaited_once_with(owner.vin, stop_charging=True)
    assert owner.history[0][-1] == "submitted"
    owner.next_action = 0
    nonce = (await send("prepare", door="stop_ac"))["nonce"]
    assert (await send("pause"))["status"] == "updated"
    assert not owner.grants
    assert (await send("confirm", door="stop_ac", nonce=nonce))["status"] == "denied"
    await send("resume")
    assert (await send("confirm", door="stop_ac", nonce=nonce))["status"] == "denied"
    owner.api.stop_ac.assert_not_called()
    await owner.close()
    await guest.close()


@pytest.mark.asyncio
async def test_expired_grant_stops_pending_unlock(simulated):
    from custom_components.octadrive.access import handle_door_request, viewer_key

    hass, _ = simulated
    car = direct.DriverSession(hass)
    await car.manage(LOGIN, "browser")

    async def send(op, **params):
        return await handle_door_request(
            {"action": op, "target": car.handle, **params},
            car,
            car,
            {"owner": "first", "viewers": ["first"]},
            "first",
            "browser",
        )

    await send("grant", driver=viewer_key(car, "first"), minutes=15)
    nonce = (await send("prepare", door="unlock"))["nonce"]
    car.grant_expiry["first"] = 0
    assert (await send("confirm", door="unlock", nonce=nonce))["status"] == "denied"
    await car.close()


@pytest.mark.asyncio
async def test_pairing_is_bound_to_the_request_user_and_configured_viewers(simulated):
    hass, people = simulated
    await od.async_setup(hass, {})
    view = od.GarageView()
    first, second, excluded = people

    async def post(person, browser, **kwargs):
        req = request(hass, person, **kwargs)
        req.get = {od.KEY_HASS_USER: person, od.KEY_HASS_REFRESH_TOKEN_ID: browser}.get
        return json.loads((await view.post(req)).body)

    for i, person in enumerate([first, second]):
        data = {
            "owner": person.id,
            "viewers": [person.id, excluded.id],
            "model": MODELS[i],
        }
        await od.async_setup_entry(
            hass,
            NS(
                entry_id=person.id,
                data=data,
                async_on_unload=Mock(),
                options={"viewers": [second.id]},
            ),
        )
        hass.auth.async_get_refresh_token = Mock(
            return_value=NS(user=person, token_type="normal", expire_at=None)
        )
        assert (await post(person, "dashboard", **LOGIN))["status"] == "connected"

    assert not json.loads((await view.get(request(hass, excluded))).body)
    first_session = hass.data["octadrive_sessions"][first.id]
    code = (await post(first, "dashboard", action="pair_code"))["code"]
    for who, expected in [(second, "denied"), (first, "updated"), (first, "denied")]:
        result = await post(who, "android", action="pair_device", code=code)
        assert result["status"] == expected
    req = request(hass, first)
    req.get = {od.KEY_HASS_USER: first, od.KEY_HASS_REFRESH_TOKEN_ID: "android"}.get
    car = json.loads((await view.get(req)).body)[0]
    assert car["pairMode"] == "paired" and car["doors"]
    assert "drivers" not in car and "browser" not in car
    assert car["target"] == first_session.handle
    assert (await post(first, "dashboard", action="unpair"))["status"] == "updated"
    car = json.loads((await view.get(req)).body)[0]
    assert car["pairMode"] == "enter" and "target" not in car


@pytest.mark.asyncio
async def test_login_reload_and_forget(simulated):
    hass, _ = simulated
    await od.async_setup(hass, {})
    entry = NS(
        entry_id="car",
        data={"model": MODELS[0], "owner": "first", "viewers": ["first"]},
        async_on_unload=Mock(),
    )

    async def setup_car():
        await od.async_setup_entry(hass, entry)
        return hass.data["octadrive_sessions"]["car"]

    car = await setup_car()
    assert await car.manage(LOGIN, "first") == "connected"
    assert not car.login.record.exists()
    await od.async_unload_entry(hass, entry)
    car = await setup_car()
    assert car.api is None
    assert await car.manage(dict(LOGIN, remember=True), "first") == "connected"
    assert car.remembered
    assert not car.login.key.stat().st_mode & 0o077
    for path in [car.login.record, car.login.key]:
        assert not path.stat().st_mode & 0o077
        for secret in [LOGIN["email"], LOGIN["password"], car.vin]:
            assert secret.encode() not in path.read_bytes()
    car.grants["second"] = "old"
    car.companion = ("other", 9e10)
    old_handle = car.handle
    await od.async_unload_entry(hass, entry)
    car = await setup_car()
    assert car.status == "connected" and car.remembered
    assert car.browser == "first" and car.vin == "example123456"
    assert not car.grants and not car.companion and car.handle != old_handle
    assert car.api.config.password == ""
    assert await car.manage({"action": "forget"}, "first") == "forgotten"
    assert (
        car.api is not None
        and not car.login.record.exists()
        and not car.login.key.exists()
    )
    await od.async_unload_entry(hass, entry)
    car = await setup_car()
    assert car.api is None
    assert await car.manage(dict(LOGIN, remember=True), "first") == "connected"
    assert await car.manage({"action": "disconnect"}, "first") == "disconnected"
    assert not car.login.record.exists() and not car.login.key.exists()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure",
    [
        "tampered",
        "different_user",
        "wrong_vin",
        "revoked",
        "expired",
        "disabled",
        "remove",
        "pause",
        "broken_key",
    ],
)
async def test_fail_closed_on_reload(simulated, failure):
    hass, people = simulated
    entry = NS(
        entry_id="test",
        data={"model": MODELS[0], "owner": "first", "viewers": ["first"]},
    )
    car = direct.DriverSession(hass, entry=entry)
    assert await car.manage(dict(LOGIN, remember=True), "first") == "connected"
    assert car.remembered
    vault = car.login
    if failure == "pause":
        from custom_components.octadrive.access import handle_door_request

        result = await handle_door_request(
            {"action": "pause", "target": car.handle},
            car,
            car,
            entry.data,
            "first",
            "first",
        )
        assert result["status"] == "updated" and not car.remembered
    await car.close()
    if failure == "tampered":
        vault.record.write_bytes(b"corrupt")
    if failure == "broken_key":
        vault.key.unlink()
    if failure == "different_user":
        entry.data["owner"] = "second"
    if failure == "wrong_vin":
        vault.save(LOGIN["email"], LOGIN["password"], "another123456", "first")
    if failure == "revoked":
        hass.auth.async_get_refresh_token = lambda key: None
    if failure == "expired":
        hass.auth.async_get_refresh_token = lambda key: NS(
            user=people[0], token_type="normal", expire_at=1
        )
    if failure == "disabled":
        people[0].is_active = False
    if failure == "remove":
        await od.async_remove_entry(hass, entry)
    car = direct.DriverSession(hass, entry=entry)
    hass.async_add_executor_job.reset_mock()
    await car.restore()
    assert not car.api and not car.remembered and not car.browser
    assert not vault.record.exists() and not vault.key.exists()
    if failure != "wrong_vin":
        assert all(
            call.args[0] is not FakeMG
            for call in hass.async_add_executor_job.call_args_list
        )


@pytest.mark.asyncio
async def test_remote_device_logout_is_scoped_and_revokes_primary(simulated):
    import asyncio
    from datetime import UTC, datetime

    from custom_components.octadrive.logins import ANDROID_CLIENT

    hass, (first, second, _) = simulated
    await od.async_setup(hass, {})
    entry = NS(
        entry_id="test",
        data={"model": MODELS[0], "owner": "first", "viewers": ["first", "second"]},
        async_on_unload=Mock(),
    )
    await od.async_setup_entry(hass, entry)
    session = hass.data["octadrive_sessions"]["test"]
    tokens = {}
    for user in [first, second]:
        user.refresh_tokens = {}
        for kind in ["dashboard", "mobile", "other"]:
            key = user.id + kind
            login = NS(
                user=user,
                id=key,
                client_id=ANDROID_CLIENT if kind == "mobile" else "other",
                token_type="normal",
                expire_at=None,
                created_at=datetime.now(UTC),
                last_used_at=None,
            )
            tokens[key] = user.refresh_tokens[key] = login
    hass.auth.async_get_refresh_token = tokens.get
    tasks = []
    hass.async_create_task = lambda coro: tasks.append(asyncio.create_task(coro))

    def revoke(token):
        tokens.pop(token.id)
        token.user.refresh_tokens.pop(token.id)
        hass.auth.async_register_revoke_token_callback.call_args.args[1]()

    hass.auth.async_remove_refresh_token = Mock(side_effect=revoke)

    async def post(uid, key, **kwargs):
        req = request(hass, uid, **kwargs)
        req.get = {od.KEY_HASS_USER: uid, od.KEY_HASS_REFRESH_TOKEN_ID: key}.get
        return json.loads((await od.GarageView().post(req)).body)

    assert (await post(first, "firstmobile", **LOGIN, remember=True))[
        "status"
    ] == "connected"
    data = await post(first, "firstdashboard", action="devices")
    assert len(data["devices"]) == 1
    assert not any(key in json.dumps(data) for key in tokens)
    device = data["devices"][0]
    assert device["primary"] and not device["current"]
    request_data = {
        "action": "sign_out_device",
        "device": device["id"],
        "confirm": True,
    }
    for uid, key in [
        (first, "firstmobile"),
        (first, "firstother"),
        (second, "seconddashboard"),
    ]:
        assert (await post(uid, key, **request_data)).get("status") != "signed_out"
    assert (await post(first, "firstdashboard", **dict(request_data, confirm=False)))[
        "status"
    ] == "denied"
    hass.auth.async_remove_refresh_token.assert_not_called()
    assert (await post(first, "firstdashboard", **request_data))[
        "status"
    ] == "signed_out"
    assert not session.browser and not session.companion
    await asyncio.gather(*tasks)
    assert not session.api and not session.login.record.exists()
    assert (
        "secondmobile" in tokens
        and "firstother" in tokens
        and "firstmobile" not in tokens
    )
    assert (await post(first, "firstdashboard", **request_data))["status"] == "denied"


def test_pressure_history_uses_dated_samples_without_merging_wheels():
    from custom_components.octadrive.drive_history import append_pressures

    state = {}
    inputs = {
        "tyreFrontLeft": {"value": 2.52, "updated": "2026-01-01T00:01:00+00:00"},
        "tyreFrontRight": {"value": 2.56, "updated": "2026-01-01T00:02:00+00:00"},
        "tyreRearLeft": {"value": 0, "updated": "2026-01-01T00:02:00+00:00"},
    }
    assert append_pressures(state, inputs, 1767227400)
    assert not append_pressures(state, inputs, 1767227400)
    assert len(state["pressures"]) == 2
    assert set(state["pressures"][0]) == {"time", "tyreFrontRight"}
    assert not append_pressures({}, inputs, 1767227400 + 91 * 86400)


@pytest.mark.asyncio
async def test_inbox_is_bound_to_primary_session_and_vin():
    session = direct.DriverSession(NS())
    session.browser = "original"
    session.vin = "selected"
    session.owner_verified = True
    messages = [
        NS(vin=vin, title=vin, content="Hello", create_time_utc=None, readStatus=0)
        for vin in ("selected", "other", None)
    ]
    session.api = NS(
        is_logged_in=True,
        get_message_list=AsyncMock(return_value=NS(messages=messages)),
    )
    payload = {"group": "ALARM", "target": session.handle}
    assert (await session.inbox(payload, "other"))["status"] == "denied"
    assert (await session.inbox(dict(payload, target="other"), "original"))[
        "status"
    ] == "denied"
    session.paused = True
    assert (await session.inbox(payload, "original"))["status"] == "denied"
    session.paused = False
    session.api.get_message_list.assert_not_called()
    result = await session.inbox(payload, "original")
    assert [item["title"] for item in result["items"]] == ["selected"]
    assert (await session.inbox(payload, "original"))["status"] == "wait"
    session.api.get_message_list.assert_awaited_once_with(
        page_size=30, page_num=1, message_group="ALARM"
    )


def test_mg4_support_requires_equipment_for_wheel_and_windows():
    from custom_components.octadrive.access import owner_commands

    caps = direct.vehicle_capabilities(NS(series="EH32 S"))
    commands = owner_commands(caps)
    assert "wheel_on" not in commands and "close_windows" not in commands
    assert "start_ac" in commands
    data = direct._vehicle_readings(
        {"vehicleAlarmStatus": 2, "wheelTyreMonitorStatus": 0, "powerMode": -128},
        "stamp",
    )
    assert data["vehicleAlarmStatus"]["value"] == 2
    assert data["wheelTyreMonitorStatus"]["value"] == 0
    assert "powerMode" not in data
