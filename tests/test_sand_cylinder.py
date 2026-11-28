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
    by_dp: dict = {}
    for e in entities:
        by_dp.setdefault(e._dp_id, e)
    return by_dp


# --------------------------------------------------------------------------
# Sensors
# --------------------------------------------------------------------------
def test_sensor_dps_created(setup_entities, mpv_devices):
    entities, _ = setup_entities("sensor", mpv_devices)
    assert set(_by_dp(entities)) == {
        "101",
        "102",
        "103",
        "104",
        "107",
        "110",
        "115",
        "116",
        "120",
        "121",
    }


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
    return next(
        e for e in entities if str(e._attr_unique_id).endswith("_select_pump_speed")
    )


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


# --------------------------------------------------------------------------
# Backwash pump speed (dp 124 nibbles 1 and 2)
# --------------------------------------------------------------------------
def _backwash(entities: list):
    return next(
        e
        for e in entities
        if str(e._attr_unique_id).endswith("_select_backwash_pump_speed")
    )


@pytest.mark.parametrize(
    ("raw", "option"),
    [(70177, "v2"), (70449, "v3"), (69905, "v1"), ("70449", "v3")],
)
def test_backwash_speed_decodes(setup_entities, mpv_devices, raw, option):
    entities, _ = setup_entities("select", _with_dp124(mpv_devices, raw))
    assert _backwash(entities).current_option == option


@pytest.mark.parametrize("raw", [0x11321, 0x11001, 0x11441, 0])
def test_backwash_speed_inconsistent_is_unknown(setup_entities, mpv_devices, raw):
    entities, _ = setup_entities("select", _with_dp124(mpv_devices, raw))
    select = _backwash(entities)
    assert select.current_option is None
    assert select.extra_state_attributes == {"raw_value": raw}


def test_backwash_speed_metadata(setup_entities, mpv_devices):
    select = _backwash(setup_entities("select", mpv_devices)[0])
    assert select._attr_unique_id == (
        f"fairland_{mpv_devices[0]['id']}_select_backwash_pump_speed"
    )
    assert select._attr_options == ["v1", "v2", "v3"]
    assert select._attr_translation_key == "sand_cylinder_backwash_pump_speed"
    assert select._attr_entity_category == "CONFIG"
    assert select._dp_id == "124"


@pytest.mark.parametrize(
    ("raw", "option", "expected"),
    [
        (70177, "v3", 70449),
        (70177, "v1", 69905),
        (70449, "v2", 70177),
        (0x7FF11221, "v3", 0x7FF11331),
    ],
)
def test_backwash_speed_write(setup_entities, mpv_devices, raw, option, expected):
    entities, client = setup_entities("select", _with_dp124(mpv_devices, raw))
    select = _backwash(entities)
    asyncio.run(select.async_select_option(option))
    assert client.calls == [(mpv_devices[0]["id"], "124", expected)]
    assert select.current_option == option


@pytest.mark.parametrize("raw", [None, 0x12221, 0, 0x44444])
def test_backwash_speed_refuses_write(setup_entities, mpv_devices, raw):
    from homeassistant.exceptions import HomeAssistantError

    entities, client = setup_entities("select", _with_dp124(mpv_devices, 70177))
    select = _backwash(entities)
    _with_dp124([select._device_info], raw)
    with pytest.raises(HomeAssistantError):
        asyncio.run(select.async_select_option("v1"))
    assert client.calls == []


def test_backwash_speed_invalid_option_not_written(setup_entities, mpv_devices):
    from homeassistant.exceptions import HomeAssistantError

    entities, client = setup_entities("select", mpv_devices)
    with pytest.raises(HomeAssistantError):
        asyncio.run(_backwash(entities).async_select_option("v4"))
    assert client.calls == []


def test_backwash_write_from_inconsistent_backwash_nibbles(setup_entities, mpv_devices):
    # Filtration layout decodes, so the backwash nibbles can be repaired.
    entities, client = setup_entities("select", _with_dp124(mpv_devices, 0x11321))
    asyncio.run(_backwash(entities).async_select_option("v2"))
    assert client.calls == [(mpv_devices[0]["id"], "124", 0x11221)]


def test_filtration_then_backwash_share_pending(setup_entities, mpv_devices):
    entities, client = setup_entities("select", _with_dp124(mpv_devices, 70177))
    asyncio.run(_speed(entities).async_select_option("v3"))
    asyncio.run(_backwash(entities).async_select_option("v1"))
    dev = mpv_devices[0]["id"]
    # 0x11221 -> 0x33223 -> 0x33113
    assert client.calls == [(dev, "124", 209443), (dev, "124", 209171)]
    assert _speed(entities).current_option == "v3"
    assert _backwash(entities).current_option == "v1"


def test_backwash_then_filtration_share_pending(setup_entities, mpv_devices):
    entities, client = setup_entities("select", _with_dp124(mpv_devices, 70177))
    asyncio.run(_backwash(entities).async_select_option("v1"))
    asyncio.run(_speed(entities).async_select_option("v3"))
    dev = mpv_devices[0]["id"]
    # 0x11221 -> 0x11111 -> 0x33113
    assert client.calls == [(dev, "124", 69905), (dev, "124", 209171)]
    assert _speed(entities).current_option == "v3"
    assert _backwash(entities).current_option == "v1"


def test_backwash_not_created_when_dp124_not_int(setup_entities, mpv_devices):
    entities, _ = setup_entities("select", _with_dp124(mpv_devices, "garbage"))
    assert not any("backwash_pump_speed" in str(e._attr_unique_id) for e in entities)


def test_backwash_created_with_dp124(setup_entities, mpv_devices):
    entities, _ = setup_entities("select", mpv_devices)
    dev = mpv_devices[0]["id"]
    assert sorted(e._attr_unique_id for e in entities if e._dp_id == "124") == [
        f"fairland_{dev}_select_backwash_pump_speed",
        f"fairland_{dev}_select_pump_speed",
    ]
    assert _speed(entities)._attr_unique_id == f"fairland_{dev}_select_pump_speed"


def test_concurrent_writes_no_lost_update(setup_entities, mpv_devices):
    entities, client = setup_entities("select", _with_dp124(mpv_devices, 70177))

    async def both():
        await asyncio.gather(
            _speed(entities).async_select_option("v3"),
            _backwash(entities).async_select_option("v1"),
        )

    asyncio.run(both())
    assert client.calls[-1][2] == 209171
    assert _speed(entities).current_option == "v3"
    assert _backwash(entities).current_option == "v1"


def test_refusal_messages_name_entity(setup_entities, mpv_devices):
    from homeassistant.exceptions import HomeAssistantError

    entities, _ = setup_entities("select", _with_dp124(mpv_devices, 0))
    with pytest.raises(HomeAssistantError, match="^Backwash pump speed"):
        asyncio.run(_backwash(entities).async_select_option("v1"))
    with pytest.raises(HomeAssistantError, match="^Pump speed"):
        asyncio.run(_speed(entities).async_select_option("v1"))


# --------------------------------------------------------------------------
# Read-only alarm window, backwash time, pump config (dp 103/104/110/120/121)
# --------------------------------------------------------------------------
NEW_SENSOR_DPS = {"103", "104", "110", "120", "121"}


def _with_dp(devices: list[dict], dp_id: str, value) -> list[dict]:
    for dp in devices[0]["dps"]:
        if dp["dpId"] == dp_id:
            dp["dpValue"] = value
    return devices


def _sensor(setup_entities, devices, dp_id):
    return _by_dp(setup_entities("sensor", devices)[0])[dp_id]


def test_pressure_alarm_thresholds_scaled(setup_entities, mpv_devices):
    dps = _by_dp(setup_entities("sensor", mpv_devices)[0])
    assert dps["103"]._attr_native_value == pytest.approx(0.05)
    assert dps["104"]._attr_native_value == pytest.approx(0.25)
    assert dps["103"]._attr_native_unit_of_measurement == "MPa"
    assert dps["104"]._attr_unique_id == f"fairland_{mpv_devices[0]['id']}_104"


@pytest.mark.parametrize(
    ("raw", "text"),
    [(1000, "10:00"), (830, "08:30"), (0, "00:00"), (2359, "23:59"), ("830", "08:30")],
)
def test_backwash_time_formatted(setup_entities, mpv_devices, raw, text):
    sensor = _sensor(setup_entities, _with_dp(mpv_devices, "110", raw), "110")
    assert sensor._attr_native_value == text
    assert "raw_value" not in sensor.extra_state_attributes


@pytest.mark.parametrize("raw", [2400, 1260, 99999, -5, "garbage", 8.5, True])
def test_backwash_time_invalid_is_unknown(setup_entities, mpv_devices, raw):
    sensor = _sensor(setup_entities, _with_dp(mpv_devices, "110", raw), "110")
    assert sensor._attr_native_value is None
    assert sensor.extra_state_attributes["raw_value"] == raw


@pytest.mark.parametrize(
    ("dp_id", "raw", "option"),
    [
        ("120", 0, "valve"),
        ("120", 1, "modbus"),
        ("121", 0, "vfd"),
        ("121", 1, "fixed_speed"),
        ("121", 2, "di"),
    ],
)
def test_pump_config_enums(setup_entities, mpv_devices, dp_id, raw, option):
    sensor = _sensor(setup_entities, _with_dp(mpv_devices, dp_id, raw), dp_id)
    assert sensor._attr_native_value == option
    assert sensor._attr_entity_category == "DIAGNOSTIC"
    assert option in sensor._attr_options


@pytest.mark.parametrize(("dp_id", "raw"), [("120", 2), ("121", 3), ("121", "x")])
def test_pump_config_unknown_value(setup_entities, mpv_devices, dp_id, raw):
    sensor = _sensor(setup_entities, _with_dp(mpv_devices, dp_id, raw), dp_id)
    assert sensor._attr_native_value is None
    assert sensor.extra_state_attributes["raw_value"] == raw


def test_pump_config_options_and_translation(setup_entities, mpv_devices):
    dps = _by_dp(setup_entities("sensor", mpv_devices)[0])
    assert dps["120"]._attr_options == ["valve", "modbus"]
    assert dps["121"]._attr_options == ["vfd", "fixed_speed", "di"]
    assert dps["121"]._attr_translation_key == "sand_cylinder_pump_type"


def test_new_sensors_absent_without_dp(setup_entities, mpv_devices):
    mpv_devices[0]["dps"] = [
        dp for dp in mpv_devices[0]["dps"] if dp["dpId"] not in NEW_SENSOR_DPS
    ]
    assert not NEW_SENSOR_DPS & set(_by_dp(setup_entities("sensor", mpv_devices)[0]))


def test_new_sensors_read_only(setup_entities, mpv_devices):
    for platform in ("number", "select", "switch"):
        assert not NEW_SENSOR_DPS & set(
            _by_dp(setup_entities(platform, mpv_devices)[0])
        )


@pytest.mark.parametrize(
    "fixture",
    [
        "heat_pump.json",
        "water_pump.json",
        "salt_machine.json",
        "salt_machine_tt_pure.json",
        "pool_surfer.json",
        "inter_jet_lithium.json",
    ],
)
def test_new_sensors_only_on_sand_cylinder(setup_entities, fixture):
    for e in setup_entities("sensor", load_fixture(fixture))[0]:
        name = getattr(e, "_attr_name", None) or ""
        key = getattr(e, "_attr_translation_key", None) or ""
        assert "Alarm Threshold" not in name
        assert name != "Scheduled Backwash Time"
        assert not key.startswith("sand_cylinder_pump_")


@pytest.mark.parametrize("dp_id", ["103", "104"])
def test_alarm_threshold_default_scale(setup_entities, mpv_devices, dp_id):
    for dp in mpv_devices[0]["dps"]:
        if dp["dpId"] == dp_id:
            dp.pop("dpProperty")
            dp["dpValue"] = 50
    assert _sensor(setup_entities, mpv_devices, dp_id)._attr_native_value == (
        pytest.approx(0.05)
    )


@pytest.mark.parametrize(("raw", "value"), [("250", 0.25), ("garbage", None)])
def test_alarm_threshold_string_value(setup_entities, mpv_devices, raw, value):
    sensor = _sensor(setup_entities, _with_dp(mpv_devices, "104", raw), "104")
    if value is None:
        assert sensor._attr_native_value is None
    else:
        assert sensor._attr_native_value == pytest.approx(value)
