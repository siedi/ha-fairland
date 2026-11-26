"""sandCylinder (multiport valve / sand-filter controller) tests, #80/#81.

Fed by tests/fixtures/sand_cylinder.json — a sanitized capture of a real
MPV device's data points.
"""

from __future__ import annotations

import asyncio

import pytest
from conftest import load_fixture


@pytest.fixture
def mpv_devices() -> list[dict]:
    return load_fixture("sand_cylinder.json")


def _by_dp(entities: list) -> dict:
    return {e._dp_id: e for e in entities}


# --------------------------------------------------------------------------
# Sensors
# --------------------------------------------------------------------------
def test_sensor_dps_created(setup_entities, mpv_devices):
    entities, _ = setup_entities("sensor", mpv_devices)
    assert set(_by_dp(entities)) == {"101", "102", "107", "115", "116"}


def test_water_temperature_scaled(setup_entities, mpv_devices):
    # dp 101 = 141 (scale 1) → 14.1 °C
    dps = _by_dp(setup_entities("sensor", mpv_devices)[0])
    assert dps["101"]._attr_native_value == pytest.approx(14.1)


def test_pressure_scaled_to_mpa(setup_entities, mpv_devices):
    # dp 102 = 17 (scale 3) → 0.017 MPa, reported with a plain MPa unit.
    dps = _by_dp(setup_entities("sensor", mpv_devices)[0])
    assert dps["102"]._attr_native_value == pytest.approx(0.017)
    assert dps["102"]._attr_native_unit_of_measurement == "MPa"


def test_valve_position_enum_label(setup_entities, mpv_devices):
    # dp 107 = 6 → "FILTER" (English labels live in the dpProperty).
    dps = _by_dp(setup_entities("sensor", mpv_devices)[0])
    assert dps["107"]._attr_native_value == "FILTER"
    assert {"Backwash", "FILTER", "CLOSED"} <= set(dps["107"]._attr_options)


# --------------------------------------------------------------------------
# Numbers
# --------------------------------------------------------------------------
def test_numbers_created(setup_entities, mpv_devices):
    entities, _ = setup_entities("number", mpv_devices)
    assert set(_by_dp(entities)) == {"105", "108", "109", "111", "112", "113"}


def test_trigger_pressure_scaled(setup_entities, mpv_devices):
    # dp 105 = 200 (scale 3) → 0.200 MPa; range 0 .. 2.5.
    num = _by_dp(setup_entities("number", mpv_devices)[0])["105"]
    assert num._attr_native_value == pytest.approx(0.200)
    assert num._attr_native_min_value == pytest.approx(0)
    assert num._attr_native_max_value == pytest.approx(2.5)


def test_trigger_pressure_write_scales_back(setup_entities, mpv_devices):
    entities, client = setup_entities("number", mpv_devices)
    asyncio.run(_by_dp(entities)["105"].async_set_native_value(0.250))
    # 0.250 MPa must reach the firmware as raw 250.
    assert client.calls == [(mpv_devices[0]["id"], "105", 250)]


# --------------------------------------------------------------------------
# Selects
# --------------------------------------------------------------------------
def test_selects_created(setup_entities, mpv_devices):
    entities, _ = setup_entities("select", mpv_devices)
    assert set(_by_dp(entities)) == {"106", "125", "118", "123", "124"}


def test_mode_switch_options_by_int_key(setup_entities, mpv_devices):
    # dp 106 labels are localized; options come from the int-key map.
    mode = _by_dp(setup_entities("select", mpv_devices)[0])["106"]
    assert mode._attr_options == [
        "no_movement",
        "one_touch_rinse",
        "recirc",
        "closed",
        "filter",
        "waste",
    ]
    # Device reports 0 → "no movement".
    assert mode._attr_current_option == "no_movement"


def test_mode_switch_write_sends_int(setup_entities, mpv_devices):
    entities, client = setup_entities("select", mpv_devices)
    asyncio.run(_by_dp(entities)["106"].async_select_option("filter"))
    # "filter" maps to firmware int 4.
    assert client.calls == [(mpv_devices[0]["id"], "106", 4)]


def test_config_selects_marked_diagnostic_config(setup_entities, mpv_devices):
    dps = _by_dp(setup_entities("select", mpv_devices)[0])
    assert dps["118"]._attr_entity_category == "CONFIG"
    assert dps["123"]._attr_entity_category == "CONFIG"
    # The main mode control is a primary entity (no category).
    assert dps["106"]._attr_entity_category is None


# --------------------------------------------------------------------------
# No binary sensors / switches for this category
# --------------------------------------------------------------------------
def test_no_binary_sensors(setup_entities, mpv_devices):
    entities, _ = setup_entities("binary_sensor", mpv_devices)
    assert entities == []


def test_no_switches(setup_entities, mpv_devices):
    entities, _ = setup_entities("switch", mpv_devices)
    assert entities == []


# --------------------------------------------------------------------------
# Pump speed (dp 124)
# --------------------------------------------------------------------------
def _with_dp124(devices: list[dict], value) -> list[dict]:
    for dp in devices[0]["dps"]:
        if dp["dpId"] == "124":
            dp["dpValue"] = value
    return devices


def _speed(entities: list):
    return _by_dp(entities)["124"]


@pytest.mark.parametrize(
    ("raw", "option"),
    [
        (70177, "v1"),
        (139810, "v2"),
        (209443, "v3"),
        (70449, "v1"),
        ("139810", "v2"),
    ],
)
def test_pump_speed_decodes(setup_entities, mpv_devices, raw, option):
    entities, _ = setup_entities("select", _with_dp124(mpv_devices, raw))
    assert _speed(entities).current_option == option


@pytest.mark.parametrize("raw", [70178, 0, 0x44444, 0x12221])
def test_pump_speed_inconsistent_is_unknown(setup_entities, mpv_devices, raw):
    entities, _ = setup_entities("select", _with_dp124(mpv_devices, raw))
    select = _speed(entities)
    assert select.current_option is None
    assert select.extra_state_attributes == {"raw_value": raw}


def test_pump_speed_unique_id_and_options(setup_entities, mpv_devices):
    select = _speed(setup_entities("select", mpv_devices)[0])
    assert (
        select._attr_unique_id == f"fairland_{mpv_devices[0]['id']}_select_pump_speed"
    )
    assert select._attr_options == ["v1", "v2", "v3"]
    assert select._attr_translation_key == "sand_cylinder_pump_speed"


def test_pump_speed_write_keeps_unknown_nibbles(setup_entities, mpv_devices):
    entities, client = setup_entities("select", mpv_devices)
    asyncio.run(_speed(entities).async_select_option("v3"))
    assert client.calls == [(mpv_devices[0]["id"], "124", 209715)]
    assert isinstance(client.calls[0][2], int)


def test_pump_speed_write_from_observed_unit(setup_entities, mpv_devices):
    entities, client = setup_entities("select", _with_dp124(mpv_devices, 70177))
    select = _speed(entities)
    asyncio.run(select.async_select_option("v2"))
    assert client.calls == [(mpv_devices[0]["id"], "124", 139810)]
    # Optimistic until the poll catches up.
    assert select.current_option == "v2"


def test_pump_speed_pending_clears_when_confirmed(setup_entities, mpv_devices):
    entities, _ = setup_entities("select", _with_dp124(mpv_devices, 70177))
    select = _speed(entities)
    asyncio.run(select.async_select_option("v3"))
    _with_dp124([select._device_info], 209443)
    assert select.current_option == "v3"
    assert select.coordinator.shared_pending_writes == {}


def test_pump_speed_invalid_option_not_written(setup_entities, mpv_devices):
    from homeassistant.exceptions import HomeAssistantError

    entities, client = setup_entities("select", mpv_devices)
    with pytest.raises(HomeAssistantError):
        asyncio.run(_speed(entities).async_select_option("v9"))
    assert client.calls == []


def test_pump_speed_unreadable_value_refuses_write(setup_entities, mpv_devices):
    from homeassistant.exceptions import HomeAssistantError

    entities, client = setup_entities("select", _with_dp124(mpv_devices, 70177))
    select = _speed(entities)
    _with_dp124([select._device_info], None)
    with pytest.raises(HomeAssistantError):
        asyncio.run(select.async_select_option("v2"))
    assert client.calls == []


def test_pump_speed_not_created_when_dp124_not_int(setup_entities, mpv_devices):
    entities, _ = setup_entities("select", _with_dp124(mpv_devices, "garbage"))
    assert "124" not in _by_dp(entities)


@pytest.mark.parametrize(
    "fixture", ["heat_pump.json", "salt_machine.json", "salt_machine_tt_pure.json"]
)
def test_pump_speed_only_on_sand_cylinder(setup_entities, fixture):
    devices = load_fixture(fixture)
    assert any(dp["dpId"] == "124" for dp in devices[0]["dps"])
    for platform in ("select", "sensor", "number", "switch"):
        entities, _ = setup_entities(platform, devices)
        assert not any(
            "pump_speed" in str(getattr(e, "_attr_unique_id", "")) for e in entities
        )


@pytest.mark.parametrize("raw", [0x12221, 0])
def test_pump_speed_undecodable_refuses_write(setup_entities, mpv_devices, raw):
    from homeassistant.exceptions import HomeAssistantError

    entities, client = setup_entities("select", _with_dp124(mpv_devices, raw))
    with pytest.raises(HomeAssistantError):
        asyncio.run(_speed(entities).async_select_option("v2"))
    assert client.calls == []
