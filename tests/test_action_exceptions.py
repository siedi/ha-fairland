"""Actions raise instead of only logging (quality scale action-exceptions, #120).

A failing cloud write raises HomeAssistantError, an invalid option raises
ServiceValidationError, so the UI, scripts and automations see the failure.
A failed write must not note a pending write or change the optimistic state.
"""

from __future__ import annotations

import asyncio
import copy

import pytest
from conftest import load_fixture
from homeassistant.components.climate.const import HVACMode
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from fairland.api import FairlandApiClientCommunicationError, FairlandApiClientError


@pytest.fixture(params=["communication", "api"])
def api_error(request) -> Exception:
    if request.param == "communication":
        return FairlandApiClientCommunicationError("cloud down")
    return FairlandApiClientError("rejected")


def _by_dp(entities: list) -> dict:
    return {getattr(e, "_dp_id", None): e for e in entities}


def _with_dps(device: dict, values: dict) -> list[dict]:
    device = copy.deepcopy(device)
    for dp in device["dps"]:
        if dp["dpId"] in values:
            dp["dpValue"] = values[dp["dpId"]]
    return [device]


def _assert_nothing_pending(entity) -> None:
    assert entity._pending_writes == {}
    assert entity.coordinator.shared_pending_writes == {}


# --------------------------------------------------------------------------
# Climate (heat pump)
# --------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("method", "kwargs"),
    [
        ("async_set_temperature", {"temperature": 30}),
        ("async_set_preset_mode", {"preset_mode": "Turbo"}),
        ("async_set_hvac_mode", {"hvac_mode": HVACMode.COOL}),
        ("async_turn_on", {}),
        ("async_turn_off", {}),
    ],
)
def test_climate_api_error_raises(setup_entities, method, kwargs, api_error):
    entities, client = setup_entities("climate", load_fixture("heat_pump.json"))
    climate = entities[0]
    before = (climate._attr_target_temperature, climate._attr_hvac_mode)
    client.fail = api_error
    with pytest.raises(HomeAssistantError) as exc_info:
        asyncio.run(getattr(climate, method)(**kwargs))
    assert not isinstance(exc_info.value, ServiceValidationError)
    _assert_nothing_pending(climate)
    assert (climate._attr_target_temperature, climate._attr_hvac_mode) == before


@pytest.mark.parametrize(
    ("method", "kwargs"),
    [
        ("async_set_preset_mode", {"preset_mode": "Nonsense"}),
        ("async_set_hvac_mode", {"hvac_mode": "dry"}),
    ],
)
def test_climate_invalid_input_raises_validation(setup_entities, method, kwargs):
    entities, client = setup_entities("climate", load_fixture("heat_pump.json"))
    with pytest.raises(ServiceValidationError):
        asyncio.run(getattr(entities[0], method)(**kwargs))
    assert client.calls == []


def test_climate_hvac_mode_validated_before_turning_on(setup_entities):
    # Off pump + unknown mode: must not power it on before refusing.
    devices = _with_dps(load_fixture("heat_pump.json")[0], {"101": False})
    entities, client = setup_entities("climate", devices)
    with pytest.raises(ServiceValidationError):
        asyncio.run(entities[0].async_set_hvac_mode("dry"))
    assert client.calls == []


# --------------------------------------------------------------------------
# Switch / number
# --------------------------------------------------------------------------
def test_switch_api_error_raises(setup_entities, api_error):
    entities, client = setup_entities("switch", load_fixture("heat_pump.json"))
    switch = _by_dp(entities)["101"]
    before = switch.is_on
    client.fail = api_error
    with pytest.raises(HomeAssistantError):
        asyncio.run(switch.async_turn_off())
    _assert_nothing_pending(switch)
    assert switch.is_on == before


def test_number_api_error_raises(setup_entities, api_error):
    devices = load_fixture("salt_machine.json")
    entities, client = setup_entities("number", devices)
    number = _by_dp(entities)["110"]
    before = number._attr_native_value
    client.fail = api_error
    with pytest.raises(HomeAssistantError):
        asyncio.run(number.async_set_native_value(7.6))
    _assert_nothing_pending(number)
    assert number._attr_native_value == before


# --------------------------------------------------------------------------
# Selects
# --------------------------------------------------------------------------
def _water_pump_mode(entities: list):
    return next(e for e in entities if e._attr_unique_id.endswith("_mode"))


def test_water_pump_mode_api_error_raises(setup_entities, api_error):
    entities, client = setup_entities("select", load_fixture("water_pump.json"))
    mode = _water_pump_mode(entities)
    before = mode._attr_current_option
    target = next(o for o in mode._attr_options if o != before)
    client.fail = api_error
    with pytest.raises(HomeAssistantError):
        asyncio.run(mode.async_select_option(target))
    _assert_nothing_pending(mode)
    assert mode._attr_current_option == before


def test_water_pump_mode_unknown_option_raises(setup_entities):
    entities, client = setup_entities("select", load_fixture("water_pump.json"))
    with pytest.raises(ServiceValidationError):
        asyncio.run(_water_pump_mode(entities).async_select_option("nonsense"))
    assert client.calls == []


def test_select_api_error_raises(setup_entities, api_error):
    entities, client = setup_entities("select", load_fixture("salt_machine.json"))
    select = _by_dp(entities)["132"]
    before = select._attr_current_option
    client.fail = api_error
    with pytest.raises(HomeAssistantError):
        asyncio.run(select.async_select_option("manual"))
    _assert_nothing_pending(select)
    assert select._attr_current_option == before


def test_select_unknown_option_raises(setup_entities):
    entities, client = setup_entities("select", load_fixture("salt_machine.json"))
    with pytest.raises(ServiceValidationError):
        asyncio.run(_by_dp(entities)["132"].async_select_option("nonsense"))
    assert client.calls == []


def test_swim_jet_mode_select_api_error_raises(setup_entities, api_error):
    # The packed dp 20 write path of the generic select.
    entities, client = setup_entities("select", load_fixture("pool_surfer.json"))
    select = _by_dp(entities)["21"]
    client.fail = api_error
    with pytest.raises(HomeAssistantError):
        asyncio.run(select.async_select_option("surf"))
    _assert_nothing_pending(select)


# --------------------------------------------------------------------------
# VSP control (saltMachine dp 146)
# --------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("platform", "action"),
    [
        ("switch", lambda e: e.async_turn_off()),
        ("select", lambda e: e.async_select_option("sp3")),
    ],
)
def test_vsp_api_error_raises(setup_entities, platform, action, api_error):
    entities, client = setup_entities(
        platform, load_fixture("salt_machine_tt_pure.json")
    )
    vsp = _by_dp(entities)["146"]
    client.fail = api_error
    with pytest.raises(HomeAssistantError):
        asyncio.run(action(vsp))
    _assert_nothing_pending(vsp)


def test_vsp_unreadable_raises(setup_entities):
    devices = _with_dps(load_fixture("salt_machine_tt_pure.json")[0], {"146": "AQI="})
    entities, client = setup_entities("switch", devices)
    vsp = _by_dp(entities)["146"]
    vsp._device_info = _with_dps(vsp._device_info, {"146": "garbage"})[0]
    with pytest.raises(HomeAssistantError):
        asyncio.run(vsp.async_turn_off())
    assert client.calls == []


def test_vsp_unknown_speed_raises(setup_entities):
    entities, client = setup_entities(
        "select", load_fixture("salt_machine_tt_pure.json")
    )
    with pytest.raises(ServiceValidationError):
        asyncio.run(_by_dp(entities)["146"].async_select_option("sp9"))
    assert client.calls == []


# --------------------------------------------------------------------------
# Swim jet pause switch / start timer button
# --------------------------------------------------------------------------
def test_swim_jet_pause_api_error_raises(setup_entities, api_error):
    devices = _with_dps(load_fixture("pool_surfer.json")[0], {"22": 3, "21": 0})
    entities, client = setup_entities("switch", devices)
    pause = next(e for e in entities if e._attr_name == "Pause")
    client.fail = api_error
    with pytest.raises(HomeAssistantError):
        asyncio.run(pause.async_turn_on())
    _assert_nothing_pending(pause)
    assert pause.is_on is False


def test_start_timer_api_error_raises(setup_entities, api_error):
    entities, client = setup_entities("button", load_fixture("pool_surfer.json"))
    client.fail = api_error
    with pytest.raises(HomeAssistantError):
        asyncio.run(entities[0].async_press())
