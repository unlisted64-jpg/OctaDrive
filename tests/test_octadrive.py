"""Focused regressions for the checked-in command and telemetry contract."""

from datetime import UTC, datetime
from functools import partial
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import homeassistant  # noqa: F401 - installs Home Assistant's HTTP aliases before the MG client
import pytest
from saic_ismart_client_ng import SaicApi
from saic_ismart_client_ng.api.vehicle import (
    BasicVehicleStatus,
    VehicleModelConfiguration,
    VehicleStatusCacheResp,
    VehicleStatusResp,
    VinInfo,
)
from saic_ismart_client_ng.api.vehicle.climate import HeatedSeat
from saic_ismart_client_ng.api.vehicle.windows.schema import DoorWindowsAction
from saic_ismart_client_ng.api.vehicle_charging import (
    ChrgMgmtData,
    ChrgMgmtDataResp,
    RvsChargeStatus,
    TargetBatteryCode,
)

from custom_components.octadrive.access import (
    add_door_controls,
    handle_door_request,
    owner_commands,
    viewer_key,
)
from custom_components.octadrive.direct import (
    DriverSession,
    cached_readings,
    charge_details,
    live_details,
    vehicle_capabilities,
)


def test_live_details_filters_sensitive_fields_and_invalid_fix():
    response = NS(
        statusTime=1700000000,
        basicVehicleStatus=NS(interiorTemperature=22, lockStatus=1, ignored="test-secret"),
        gpsPosition=NS(
            gpsStatus=3,
            timeStamp=1700000000,
            wayPoint=NS(position=NS(latitude=51000000, longitude=-200000)),
        ),
    )
    details = live_details(response)
    assert details["readings"]["cabin"]["value"] == 22
    assert details["readings"]["locked"]["value"] is True
    assert details["location"]["latitude"] == 51
    assert "ignored" not in details["readings"]
    response.gpsPosition.gpsStatus = 1
    assert live_details(response)["location"] is None


@pytest.mark.asyncio
async def test_owner_actions_require_matching_session_and_single_use_confirmation():
    owner = DriverSession(None)
    owner.api = NS(
        is_logged_in=True,
        vehicle_list=AsyncMock(
            return_value=NS(vinList=[NS(vin="synthetic", isSubaccount=False)])
        ),
        lock_vehicle=AsyncMock(return_value=NS(failureType=0)),
        start_ac=AsyncMock(return_value=NS(failureType=0)),
        control_door_windows=AsyncMock(return_value=NS(failureType=0)),
    )
    owner.owner_verified = True
    owner.vin = "synthetic"
    owner.browser = "current"
    profile = {"owner": "driver", "viewers": ["driver"]}

    async def send(action, door, browser="current", nonce=None):
        return await handle_door_request(
            {"action": action, "door": door, "target": owner.handle, "nonce": nonce},
            owner,
            owner,
            profile,
            "driver",
            browser,
        )

    assert (await send("prepare", "lock", browser="other"))["status"] == "denied"
    assert (await send("prepare", "remote_start"))["status"] == "denied"
    for action in ("lock", "start_ac", "close_windows"):
        nonce = (await send("prepare", action))["nonce"]
        assert (await send("confirm", action, nonce=nonce))["status"] == "submitted"
        assert (await send("confirm", action, nonce=nonce))["status"] == "denied"
        owner.next_action = 0
    owner.api.lock_vehicle.assert_awaited_once_with("synthetic")
    owner.api.start_ac.assert_awaited_once_with("synthetic", temperature_idx=8)
    owner.api.control_door_windows.assert_awaited_once_with(
        "synthetic", action=DoorWindowsAction.CLOSE
    )


def test_live_status_decodes_units_but_shared_cache_excludes_details():
    raw = {
        "mileage": 154321,
        "currentJourneyDistance": 123,
        "driverDoor": 1,
        "rearRightDoor": 0,
        "rearLeftWindow": 1,
        "bootStatus": 0,
        "bonnetStatus": 1,
        "batteryVoltage": 125,
        "frontLeftTyrePressure": 61,
        "rearRightTyrePressure": 62,
        "frontLeftSeatHeatLevel": 2,
        "secondRowRightSeatHeatLevel": 1,
        "steeringHeatLevel": 0,
        "sideLightStatus": 1,
        "exteriorTemperature": -5,
        "remoteClimateStatus": 5,
    }
    status = VehicleStatusResp(
        basicVehicleStatus=BasicVehicleStatus(**raw), statusTime=1700000000
    )
    readings = live_details(status)["readings"]
    assert {key: item["value"] for key, item in readings.items()} == {
        "odometer": 15432.1,
        "journeyKm": 12.3,
        "driverDoor": True,
        "rearRightDoor": False,
        "rearLeftWindow": True,
        "boot": False,
        "bonnet": True,
        "voltage": 12.5,
        "tyreFrontLeft": 2.44,
        "tyreRearRight": 2.48,
        "seatFrontLeft": 2,
        "seatRearRight": True,
        "wheelHeat": False,
        "sideLights": True,
        "outside": -5,
        "climateMode": "Front defrost",
    }
    assert {item["updated"] for item in readings.values()} == {"2023-11-14T22:13:20+00:00"}
    assert not cached_readings(
        VehicleStatusCacheResp(basicVehicleStatus=raw, statusTime=1700000000)
    )
    status.statusTime = None
    assert not live_details(status)["readings"]


def test_status_ignores_invalid_and_missing_data_instead_of_assuming_closed():
    basic = BasicVehicleStatus(
        mileage=0,
        driverWindow=0,
        bonnetStatus=-128,
        driverDoor=255,
        rearLeftDoor=True,
        exteriorTemperature=87,
        mainBeamStatus=None,
        frontLeftTyrePressure=255,
        rearRightTyrePressure=0,
        batteryVoltage=65535,
        frontRightSeatHeatLevel=4,
        remoteClimateStatus=9,
    )
    assert live_details(
        VehicleStatusResp(basicVehicleStatus=basic, statusTime=1700000000)
    ) == {"location": None, "readings": {}}


def test_charge_management_report_marks_retrieval_time_and_drops_identifiers():
    bms = ChrgMgmtData(
        bmsPackVol=1600,
        bmsPackCrnt=19600,
        bmsPackCrntV=0,
        bmsChrgSts=1,
        bmsOnBdChrgTrgtSOCDspCmd=5,
        bmsAltngChrgCrntDspCmd=3,
        chrgngRmnngTimeV=0,
        chrgngRmnngTime=67,
        bmsPTCHeatReqDspCmd=0,
        ccuEleccLckCtrlDspCmd=1,
        bmsReserCtrlDspCmd=1,
        bmsReserStHourDspCmd=23,
        bmsReserStMintueDspCmd=30,
        bmsReserSpHourDspCmd=5,
        bmsReserSpMintueDspCmd=0,
    )
    status = RvsChargeStatus(
        chargingGunState=1,
        chargingPileID="private",
        chargingPileSupplier="private",
        mileageOfDay=40,
        mileageSinceLastCharge=720,
    )
    before = datetime.now(UTC)
    report = charge_details(ChrgMgmtDataResp(chrgMgmtData=bms, rvsChargeStatus=status))
    assert report["timeSource"] == "retrieved"
    assert "private" not in str(report)
    assert {key: item["value"] for key, item in report["readings"].items()} == {
        "packVoltage": 400,
        "packCurrent": -20,
        "packPower": -8,
        "chargeTarget": 80,
        "currentLimit": "16A",
        "chargeMinutes": 67,
        "batteryHeating": False,
        "cableLocked": True,
        "pluggedIn": True,
        "todayKm": 4,
        "sinceChargeKm": 72,
        "chargeMode": "Timed",
        "chargeStart": "23:30",
        "chargeEnd": "05:00",
    }
    for item in report["readings"].values():
        assert before <= datetime.fromisoformat(item["updated"]) <= datetime.now(UTC)


def test_charge_management_drops_sentinels_and_values_marked_invalid():
    bms = ChrgMgmtData(
        bmsPackVol=65535,
        bmsPackCrnt=19600,
        bmsPackCrntV=1,
        bmsChrgSts=1,
        bmsOnBdChrgTrgtSOCDspCmd=0,
        bmsAltngChrgCrntDspCmd=255,
        chrgngRmnngTimeV=1,
        chrgngRmnngTime=31,
        bmsReserCtrlDspCmd=0,
    )
    status = RvsChargeStatus(mileageOfDay=65535, chargingGunState=-128)
    assert not charge_details(ChrgMgmtDataResp(chrgMgmtData=bms, rvsChargeStatus=status))[
        "readings"
    ]


@pytest.fixture
def connected_owner():
    vehicle = VinInfo(
        vin="synthetic",
        series="EH32",
        isSubaccount=False,
        vehicleModelConfiguration=[
            VehicleModelConfiguration(itemCode="HeatedSeat", itemValue="1"),
            VehicleModelConfiguration(itemCode="BType", itemValue="1"),
        ],
    )
    owner = DriverSession(None)
    owner.api = NS(
        is_logged_in=True,
        vehicle_list=AsyncMock(return_value=NS(vinList=[vehicle])),
        start_ac=AsyncMock(return_value=NS(failureType=0)),
        control_heated_seat=AsyncMock(return_value=NS(failureType=0)),
        control_find_my_car=AsyncMock(return_value=NS(failureType=0)),
        control_battery_heating=AsyncMock(return_value=NS()),
        set_schedule_charging=AsyncMock(return_value=NS()),
        set_target_battery_soc=AsyncMock(return_value=NS()),
        get_vehicle_charging_management_data=AsyncMock(return_value=ChrgMgmtDataResp()),
        get_vehicle_status=AsyncMock(return_value=VehicleStatusResp()),
    )
    owner.owner_verified = True
    owner.vin = vehicle.vin
    owner.capabilities = vehicle_capabilities(vehicle)
    owner.browser = "current"
    profile = {"owner": "owner", "viewers": ["owner", "guest"]}

    async def send(op, door=None, nonce=None, *, actor=owner, **fields):
        return await handle_door_request(
            dict(action=op, door=door, nonce=nonce, target=owner.handle, **fields),
            actor,
            owner,
            profile,
            "owner" if actor is owner else "guest",
            "current",
        )

    return owner, vehicle, profile, send


@pytest.mark.asyncio
async def test_options_come_from_mg_vehicle_and_are_rechecked_before_dispatch(
    connected_owner,
):
    owner, vehicle, profile, send = connected_owner
    car = {}
    add_door_controls(car, owner, owner, profile, "owner", "current", {})
    assert {"ac_17", "ac_28", "target_80", "seat_right_3"}.issubset(car["commands"])
    for command in ("target_85", "ac_16", "ac_29", "seat_right_4", "seat_driver_1"):
        assert (await send("prepare", command))["status"] == "denied"
    nonce = (await send("prepare", "target_80"))["nonce"]
    vehicle.series = None
    vehicle.vehicleModelConfiguration = [
        VehicleModelConfiguration(itemCode="HeatedSeat", itemValue="2")
    ]
    assert (await send("confirm", "target_80", nonce))["status"] == "unsupported"
    owner.api.set_target_battery_soc.assert_not_awaited()
    add_door_controls(car, owner, owner, profile, "owner", "current", {})
    assert not {"target_80", "ac_17", "seat_left_2"}.intersection(car["commands"])
    assert {"seat_left_1", "seat_left_0"}.issubset(car["commands"])


@pytest.mark.asyncio
async def test_new_commands_bind_nonce_to_the_selected_value_and_side(connected_owner):
    owner, _, _, send = connected_owner
    nonce = (await send("prepare", "ac_20"))["nonce"]
    assert (await send("confirm", "ac_25", nonce))["status"] == "denied"
    assert (await send("confirm", "ac_20", nonce))["status"] == "denied"
    owner.api.start_ac.assert_not_awaited()
    for command in ("ac_19", "target_90", "seat_right_2", "flash_lights"):
        owner.next_action = 0
        nonce = (await send("prepare", command))["nonce"]
        assert (await send("confirm", command, nonce))["status"] == "submitted"
        assert (await send("confirm", command, nonce))["status"] == "denied"
    owner.api.start_ac.assert_awaited_once_with(owner.vin, temperature_idx=5)
    owner.api.set_target_battery_soc.assert_awaited_once_with(
        owner.vin, target_soc=TargetBatteryCode.P_90
    )
    owner.api.control_heated_seat.assert_awaited_once_with(
        owner.vin, seat=HeatedSeat.FRONT_RIGHT, level=2
    )
    owner.api.control_find_my_car.assert_awaited_once_with(
        owner.vin, with_lights=True, with_horn=False
    )


@pytest.mark.asyncio
async def test_reports_are_private_one_shot_and_empty_reports_do_not_imply_success(
    connected_owner,
):
    owner, _, _, send = connected_owner
    guest = DriverSession(None)
    guest.api = NS(is_logged_in=True)
    guest.browser = "current"
    await send("grant", driver=viewer_key(owner, "guest"))
    for command in (
        "read_charge",
        "read_details",
        "seat_left_1",
        "flash_lights",
        "schedule_off",
        "current_max",
        "battery_heat_on",
        "target_60",
        "ac_20",
    ):
        assert (await send("prepare", command, actor=guest))["status"] == "denied"
    assert (await send("confirm", "read_charge"))["status"] == "denied"
    for command in ("read_details", "read_charge"):
        owner.next_action = 0
        nonce = (await send("prepare", command))["nonce"]
        assert (await send("confirm", command, nonce))["status"] == "no_data"
    owner.next_action = 0
    owner.api.get_vehicle_charging_management_data.return_value = ChrgMgmtDataResp(
        chrgMgmtData=ChrgMgmtData(bmsOnBdChrgTrgtSOCDspCmd=5)
    )
    nonce = (await send("prepare", "read_charge"))["nonce"]
    result = await send("confirm", "read_charge", nonce)
    assert result["status"] == "reported"
    assert result["readings"]["chargeTarget"]["value"] == 80
    assert (await send("confirm", "read_charge", nonce))["status"] == "denied"
    assert not owner.values and len(owner.history) == 1  # Only the grant is recorded.


@pytest.mark.asyncio
async def test_sdk_payloads_do_not_change_other_seat_current_limit_or_sound_horn(
    connected_owner,
):
    owner, _, _, _ = connected_owner
    sdk = NS(
        send_vehicle_control_command=AsyncMock(),
        send_vehicle_charging_settings=AsyncMock(),
    )
    commands = owner_commands(owner.capabilities)
    for action in ("seat_left_3", "flash_lights", "target_80"):
        method, kwargs = commands[action]
        await getattr(SaicApi, method)(sdk, owner.vin, **kwargs)
    seat, lights = [
        call.args[0] for call in sdk.send_vehicle_control_command.await_args_list
    ]
    assert [(p.paramId, p.paramValue) for p in seat.rvcParams] == [(17, "Aw==")]
    values = {p.paramId: p.paramValue for p in lights.rvcParams}
    assert values[2] == "AA==" and values[3] == "AQ=="
    charge = sdk.send_vehicle_charging_settings.await_args.args[1]
    assert charge.onBdChrgTrgtSOCReq == 5
    assert charge.altngChrgCrntReq == charge.tboxV2XSpSOCReq == 0


@pytest.mark.asyncio
async def test_schedule_rejects_ambiguous_times_and_changes_after_confirmation(
    connected_owner,
):
    owner, _, _, send = connected_owner
    window = {"start": "23:45", "end": "06:30"}
    for value in (None, False, "00:60", "24:00", "05:00Z", "5:00", "23:45", "00:01:30"):
        result = await send("prepare", "schedule_charge", start=window["start"], end=value)
        assert result["status"] == "denied"
    assert (await send("prepare", "schedule_off", **window))["status"] == "denied"
    nonce = (await send("prepare", "schedule_charge", **window))["nonce"]
    changed = await send("confirm", "schedule_charge", nonce, start="23:44", end="06:30")
    assert changed["status"] == "denied"
    assert (await send("confirm", "schedule_charge", nonce, **window))["status"] == "denied"
    owner.api.set_schedule_charging.assert_not_awaited()


@pytest.mark.asyncio
async def test_charge_controls_build_expected_sdk_payloads_without_network(connected_owner):
    owner, _, _, send = connected_owner
    sdk = NS(
        send_vehicle_charging_reservation=AsyncMock(return_value=NS()),
        send_vehicle_charging_ptc_heat=AsyncMock(return_value=NS()),
        send_vehicle_charging_settings=AsyncMock(return_value=NS()),
    )
    for method in (
        "set_schedule_charging",
        "control_battery_heating",
        "set_target_battery_soc",
    ):
        setattr(owner.api, method, partial(getattr(SaicApi, method), sdk))

    async def run(action, **kwargs):
        owner.next_action = 0
        nonce = (await send("prepare", action, **kwargs))["nonce"]
        assert (await send("confirm", action, nonce, **kwargs))["status"] == "submitted"

    await run("schedule_charge", start="23:45", end="06:30")
    await run("schedule_off")
    reservations = [
        (r.tboxReserCtrlReq, r.rsvanStHour, r.rsvanStMintue, r.rsvanSpHour, r.rsvanSpMintue)
        for _, r in (
            call.args for call in sdk.send_vehicle_charging_reservation.await_args_list
        )
    ]
    assert reservations == [(1, 23, 45, 6, 30), (2, 0, 0, 0, 0)]
    for action, request in (("battery_heat_on", 1), ("battery_heat_off", 2)):
        await run(action)
        assert sdk.send_vehicle_charging_ptc_heat.await_args.args[1].ptcHeatReq == request
    for limit, code in (("6", 1), ("8", 2), ("16", 3), ("max", 4)):
        await run(f"current_{limit}")
        body = sdk.send_vehicle_charging_settings.await_args.args[1]
        assert body.altngChrgCrntReq == code
        assert body.onBdChrgTrgtSOCReq == body.tboxV2XSpSOCReq == 0
    assert (await send("prepare", "current_32"))["status"] == "denied"


@pytest.mark.parametrize(
    ("role", "reason"),
    (("shared", "shared driver"), ("unknown", "did not confirm")),
)
def test_unverified_role_never_enables_controls(connected_owner, role, reason):
    owner, _, profile, _ = connected_owner
    owner.owner_verified = False
    owner.mg_role = role
    car = {}
    add_door_controls(car, owner, owner, profile, "owner", "current", {})
    assert reason in car["controlReason"]
    assert not {"commands", "target", "doors", "drivers"} & car.keys()
    shared = {}
    add_door_controls(shared, owner, owner, profile, "guest", "current", {})
    assert not shared


@pytest.mark.asyncio
async def test_pairing_one_time_expiry_and_primary_only_admin(connected_owner):
    from custom_components.octadrive.access import pair_device, personal

    owner, _, profile, send = connected_owner

    def pair(browser, action, **fields):
        return pair_device(owner, browser, dict(action=action, **fields))

    assert pair("other", "pair_code")["status"] == "denied"
    first = pair("current", "pair_code")["code"]
    assert len(first) == 10
    assert pair("other", "pair_device", code="bad")["status"] == "denied"
    assert pair("other", "pair_device", code=first)["status"] == "denied"
    code = pair("current", "pair_code")["code"]
    owner.pairing = (code, 0)
    assert pair("other", "pair_device", code=code)["status"] == "denied"
    code = pair("current", "pair_code")["code"]
    assert pair("other", "pair_device", code=code)["status"] == "updated"
    assert pair("third", "pair_device", code=code)["status"] == "denied"
    assert personal(owner, "other") and not personal(owner, "third")
    car = {}
    add_door_controls(car, owner, owner, profile, "owner", "other", {})
    assert car["pairMode"] == "paired"
    assert "read_details" in car["commands"] and "drivers" not in car

    async def paired(action, **params):
        return await handle_door_request(
            dict(action=action, target=owner.handle, **params),
            owner,
            owner,
            profile,
            "owner",
            "other",
        )

    assert (await paired("grant", driver=viewer_key(owner, "guest")))["status"] == "denied"
    nonce = (await send("prepare", "start_ac"))["nonce"]
    assert (await paired("confirm", door="start_ac", nonce=nonce))["status"] == "denied"
    nonce = (await paired("prepare", door="start_ac"))["nonce"]
    assert pair("current", "unpair")["status"] == "updated"
    assert (await paired("confirm", door="start_ac", nonce=nonce))["status"] == "denied"
    owner.api.start_ac.assert_not_awaited()
    owner.companion = ("other", 0)
    assert not personal(owner, "other")


@pytest.mark.asyncio
async def test_vehicle_grant_uses_the_guests_mg_account_and_vin(connected_owner):
    owner, _, profile, send = connected_owner
    guest = DriverSession(None, driver_only=True)
    guest.browser = "current"
    driver = viewer_key(owner, "guest")
    shared = VinInfo(vin=owner.vin, isSubaccount=True, series="EH32")
    guest.api = NS(
        is_logged_in=True,
        vehicle_list=AsyncMock(return_value=NS(vinList=[shared])),
        start_ac=AsyncMock(return_value=NS(failureType=0)),
        get_vehicle_status=AsyncMock(
            return_value=VehicleStatusResp(
                statusTime=1700000000,
                basicVehicleStatus=BasicVehicleStatus(interiorTemperature=17),
            )
        ),
    )
    assert (await send("grant", driver=driver, scope="admin"))["status"] == "denied"
    assert (await send("grant", driver=driver, scope="vehicle", minutes=15))[
        "status"
    ] == "updated"
    car = {}
    add_door_controls(car, owner, guest, profile, "guest", "current", {})
    assert car["access"] == "vehicle" and "drivers" not in car
    assert "ac_22" in car["commands"] and "read_details" in car["commands"]
    assert (await send("grant", actor=guest, driver=driver, scope="vehicle"))[
        "status"
    ] == "denied"
    assert (await send("prepare", "keyless_start", actor=guest))["status"] == "denied"

    async def request(command):
        owner.next_action = guest.next_action = 0
        nonce = (await send("prepare", command, actor=guest))["nonce"]
        return await send("confirm", command, nonce, actor=guest)

    shared.vin = "different"
    assert (await request("ac_22"))["status"] == "mg_access"
    shared.vin = owner.vin
    shared.isSubaccount = False
    assert (await request("ac_22"))["status"] == "mg_access"
    shared.isSubaccount = True
    assert (await request("ac_22"))["status"] == "submitted"
    guest.api.start_ac.assert_awaited_once_with(owner.vin, temperature_idx=8)
    owner.api.start_ac.assert_not_awaited()
    result = await request("read_details")
    assert result["readings"]["cabin"]["value"] == 17
    owner.api.get_vehicle_status.assert_not_awaited()
    nonce = (await send("prepare", "ac_22", actor=guest))["nonce"]
    await send("grant", driver=driver, scope="doors")
    assert (await send("confirm", "ac_22", nonce, actor=guest))["status"] == "denied"
    assert (await send("prepare", "read_details", actor=guest))["status"] == "denied"
    assert not owner.full_access


@pytest.mark.asyncio
async def test_cached_detail_fields_stay_out_of_shared_and_sensor_data(connected_owner):
    owner, _, _, _ = connected_owner
    owner.api.get_vehicle_status_cached = AsyncMock(
        return_value=VehicleStatusCacheResp(
            basicVehicleStatus={
                "mileage": 200,
                "frontLeftTyrePressure": 61,
                "driverWindow": 0,
                "handBrake": 1,
                "passengerDoor": 1,
                "mainBeamStatus": 0,
                "unknown": 1,
            },
            gpsPosition={"latitude": 123},
            statusTime=1700000000,
        )
    )
    await owner._read()
    data = {"model": "MG4"}
    report = await owner.snapshot(data, True)
    assert report["readings"]["tyreFrontLeft"]["value"] == 2.44
    assert report["readings"]["driverWindow"]["value"] is False
    assert report["readings"]["parkingBrake"]["value"] is True
    assert report["readings"]["passengerDoor"]["value"] is True
    assert report["readings"]["mainBeam"]["value"] is False
    assert "location" not in report and "unknown" not in report["readings"]
    assert not (await owner.snapshot(data, False))["readings"]
    owner.api.get_vehicle_status.assert_not_awaited()


@pytest.mark.asyncio
async def test_ac_uses_sdk_start_preset_without_extra_override():
    sdk = NS(control_climate=AsyncMock())
    method, params = owner_commands({"ac_temperature"})["ac_22"]
    await getattr(SaicApi, method)(sdk, "synthetic", **params)
    sdk.control_climate.assert_awaited_once_with(
        "synthetic", fan_speed=2, ac_on=None, temperature_idx=8
    )
