"""Focused regressions for the checked-in command and telemetry contract."""

from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest
from saic_ismart_client_ng.api.vehicle.windows.schema import DoorWindowsAction

from custom_components.octadrive.access import handle_door_request
from custom_components.octadrive.direct import DriverSession, live_details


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
        control_climate=AsyncMock(return_value=NS(failureType=0)),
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
    owner.api.control_climate.assert_awaited_once_with(
        "synthetic", fan_speed=2, ac_on=True, temperature_idx=8
    )
    owner.api.control_door_windows.assert_awaited_once_with(
        "synthetic", action=DoorWindowsAction.CLOSE
    )
