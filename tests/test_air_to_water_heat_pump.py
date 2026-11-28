"""airtowaterheatpump (iGarden InverX7 air-to-water heat pump) tests, #116.

Fed by tests/fixtures/air_to_water_heat_pump.json, a sanitized capture of a
real iGXC11T (productCode airwaterhp2601), stripped from ~1300 dps to the
ones mapped here plus a few negatives: the write-only unit start (dp 2), the
null zone-B switch (dp 20), a relay-debugging output (dp 60), unmapped room
setpoints and a not-fitted (-32700) temperature. The unit was heating zone A
(water temperature control) with hot water enabled, compressor idle.

Entity names are cleaned up from the firmware's en-US nameLanguage, and enum
labels/options come from the maps (the firmware's dpProperty labels are
Chinese), following the InverX7 user manual.
"""

from __future__ import annotations

import asyncio
import copy

import pytest
from conftest import load_fixture


@pytest.fixture
def atw_devices() -> list[dict]:
    return load_fixture("air_to_water_heat_pump.json")


def _by_dp(entities: list) -> dict:
    return {e._dp_id: e for e in entities if hasattr(e, "_dp_id")}


def _set_dp(devices: list[dict], dp_id: str, value) -> list[dict]:
    devices = copy.deepcopy(devices)
    for dp in devices[0]["dps"]:
        if dp["dpId"] == dp_id:
            dp["dpValue"] = value
    return devices


# --------------------------------------------------------------------------
# Sensors
# --------------------------------------------------------------------------
def test_sensor_dps_created(setup_entities, atw_devices):
    entities, _ = setup_entities("sensor", atw_devices)
    assert set(_by_dp(entities)) == {
        "771",
        "793",
        "826",
        "828",
        "1025",
        "1034",
        "1353",
        "3348",
        "3350",
        "3357",
        "3367",
        "3368",
        "3369",
        "3370",
        "3371",
        "3372",
        "3376",
        "3377",
    }


def test_temperatures_scaled(setup_entities, atw_devices):
    # All temperatures are scale 1: 371 → 37.1 °C etc.
    dps = _by_dp(setup_entities("sensor", atw_devices)[0])
    assert dps["826"]._attr_native_value == pytest.approx(37.1)
    assert dps["828"]._attr_native_value == pytest.approx(59.3)
    assert dps["3350"]._attr_native_value == pytest.approx(4.4)
    assert dps["3348"]._attr_native_value == pytest.approx(22.3)
    assert dps["3376"]._attr_native_value == pytest.approx(36.6)
    assert dps["3357"]._attr_native_value == pytest.approx(37.1)
    assert dps["826"]._attr_native_unit_of_measurement == "CELSIUS"


def test_flow_and_power_scaled(setup_entities, atw_devices):
    # dp 1353 = 1206 (scale 3) → 1.206 m³/h; dp 3368 = 10 (scale 2) → 0.1 kW.
    dps = _by_dp(setup_entities("sensor", atw_devices)[0])
    assert dps["1353"]._attr_native_value == pytest.approx(1.206)
    assert dps["1353"]._attr_native_unit_of_measurement == "m³/h"
    assert dps["3368"]._attr_native_value == pytest.approx(0.1)
    assert dps["3368"]._attr_entity_category == "DIAGNOSTIC"
    assert dps["3377"]._attr_entity_category is None


def test_enum_sensors_use_english_labels(setup_entities, atw_devices):
    # dpProperty labels are Chinese (机组运行态 / 制热); the maps' English
    # labels replace them.
    dps = _by_dp(setup_entities("sensor", atw_devices)[0])
    assert dps["793"]._attr_native_value == "Running"
    assert dps["793"]._attr_options == [
        "Standby",
        "Starting",
        "Running",
        "Stopping",
        "Alarm",
    ]
    assert dps["771"]._attr_native_value == "Heating"
    assert len(set(dps["771"]._attr_options)) == len(dps["771"]._attr_options)


def test_not_fitted_sensor_skipped(setup_entities, atw_devices):
    # A sensor reading -32700 at setup isn't fitted on that install.
    devices = _set_dp(atw_devices, "3348", -32700)
    dps = _by_dp(setup_entities("sensor", devices)[0])
    assert "3348" not in dps
    assert "826" in dps


def test_not_fitted_value_reads_unknown(setup_entities, atw_devices):
    # A fitted sensor that later reports -32700 shows unknown, not -3270 °C.
    entities, _ = setup_entities("sensor", atw_devices)
    sensor = _by_dp(entities)["826"]
    sensor._device_info = _set_dp(atw_devices, "826", -32700)[0]
    sensor._update_state()
    assert sensor._attr_native_value is None


# --------------------------------------------------------------------------
# Switches
# --------------------------------------------------------------------------
def test_switches_created(setup_entities, atw_devices):
    # Zone B (dp 20) is null on this single-zone install; dp 2 is write-only
    # and dp 60 a relay-debugging output, neither is a user switch.
    entities, _ = setup_entities("switch", atw_devices)
    switches = _by_dp(entities)
    assert set(switches) == {"19", "21", "23"}
    assert switches["19"].is_on is True
    assert switches["21"].is_on is True
    assert switches["23"].is_on is False


def test_switch_writes_int(setup_entities, atw_devices):
    # The dps are 0/1 enums, so the write sends integers, not bools.
    entities, client = setup_entities("switch", atw_devices)
    switches = _by_dp(entities)
    asyncio.run(switches["19"].async_turn_off())
    asyncio.run(switches["23"].async_turn_on())
    device_id = atw_devices[0]["id"]
    assert client.calls == [(device_id, "19", 0), (device_id, "23", 1)]


# --------------------------------------------------------------------------
# Selects
# --------------------------------------------------------------------------
def test_selects(setup_entities, atw_devices):
    entities, _ = setup_entities("select", atw_devices)
    selects = _by_dp(entities)
    assert set(selects) == {"6400", "6410"}
    assert selects["6400"]._attr_options == ["cool", "heat", "auto"]
    assert selects["6400"]._attr_current_option == "heat"
    assert selects["6410"]._attr_options == ["standard", "turbo", "silent", "auto"]
    assert selects["6410"]._attr_current_option == "silent"


def test_mode_select_writes_int(setup_entities, atw_devices):
    entities, client = setup_entities("select", atw_devices)
    asyncio.run(_by_dp(entities)["6400"].async_select_option("auto"))
    assert client.calls == [(atw_devices[0]["id"], "6400", 3)]


# --------------------------------------------------------------------------
# Numbers
# --------------------------------------------------------------------------
def test_numbers_created(setup_entities, atw_devices):
    # Room setpoints (6404/6405) don't act on a water-temperature install,
    # zone B (6406) is not mapped yet.
    entities, _ = setup_entities("number", atw_devices)
    assert set(_by_dp(entities)) == {"6401", "6402", "6403"}


def test_setpoint_limits_from_limit_dps(setup_entities, atw_devices):
    # dpProperty allows 0-100 °C hot water; the installer limits in dp 799/798
    # (28/75 °C) win. Heating 33-80 (803/802), cooling 1-21 (801/800).
    nums = _by_dp(setup_entities("number", atw_devices)[0])
    assert (
        nums["6403"]._attr_native_min_value,
        nums["6403"]._attr_native_max_value,
    ) == (28, 75)
    assert (
        nums["6402"]._attr_native_min_value,
        nums["6402"]._attr_native_max_value,
    ) == (33, 80)
    assert (
        nums["6401"]._attr_native_min_value,
        nums["6401"]._attr_native_max_value,
    ) == (1, 21)
    assert nums["6402"]._attr_native_value == 45
    assert nums["6403"]._attr_native_value == 60


def test_setpoint_falls_back_to_dpproperty_range(setup_entities, atw_devices):
    # Without a reported limit the dpProperty range applies.
    devices = _set_dp(atw_devices, "798", None)
    nums = _by_dp(setup_entities("number", devices)[0])
    assert nums["6403"]._attr_native_min_value == 28
    assert nums["6403"]._attr_native_max_value == 100


def test_setpoint_write(setup_entities, atw_devices):
    entities, client = setup_entities("number", atw_devices)
    asyncio.run(_by_dp(entities)["6403"].async_set_native_value(55))
    assert client.calls == [(atw_devices[0]["id"], "6403", 55)]
