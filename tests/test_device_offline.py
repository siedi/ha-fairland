"""Offline devices become unavailable (#105, quality scale entity-unavailable).

The cloud keeps returning an offline device's last values. The device-level
deviceStatus is 1 while online and 0 once it stopped reporting (seen on the
#105 decommissioned chlorinator and verified on the maintainer's powered-off
heat pump), so every entity of a device with deviceStatus 0 is unavailable,
while the other devices of the courtyard stay available.
"""

from __future__ import annotations

import asyncio
import logging
import sys

import pytest
from conftest import load_fixture

coordinator_mod = sys.modules["fairland.coordinator"]

PLATFORMS = (
    "sensor",
    "binary_sensor",
    "switch",
    "number",
    "select",
    "climate",
    "button",
    "event",
)
FIXTURES = (
    "heat_pump.json",
    "water_pump.json",
    "salt_machine.json",
    "salt_machine_tt_pure.json",
    "sand_cylinder.json",
    "pool_surfer.json",
    "inter_jet_lithium.json",
)


def _all_entities(setup_entities, devices: list[dict]) -> list:
    entities = []
    for platform in PLATFORMS:
        entities.extend(setup_entities(platform, devices)[0])
    return entities


@pytest.mark.parametrize("fixture", FIXTURES)
def test_offline_device_makes_every_entity_unavailable(setup_entities, fixture):
    devices = load_fixture(fixture)
    devices[0]["deviceStatus"] = 1
    entities = _all_entities(setup_entities, devices)
    assert entities
    online = [e.available for e in entities]
    assert any(online)

    for entity in entities:
        for device in entity.coordinator.data:
            device["deviceStatus"] = 0
    assert [e.available for e in entities] == [False] * len(entities)

    for entity in entities:
        for device in entity.coordinator.data:
            device["deviceStatus"] = 1
    assert [e.available for e in entities] == online


@pytest.mark.parametrize(
    ("status", "available"), [(1, True), ("0", False), (None, True)]
)
def test_status_values(setup_entities, status, available):
    devices = load_fixture("heat_pump.json")
    if status is None:
        devices[0].pop("deviceStatus", None)
    else:
        devices[0]["deviceStatus"] = status
    climate = setup_entities("climate", devices)[0][0]
    assert climate.available is available


def test_only_the_offline_device_is_unavailable(setup_entities):
    heat_pump = load_fixture("heat_pump.json")[0]
    pump = load_fixture("water_pump.json")[0]
    heat_pump["deviceStatus"] = 0
    pump["deviceStatus"] = 1
    entities, _ = setup_entities("sensor", [heat_pump, pump])
    by_device = {}
    for entity in entities:
        by_device.setdefault(entity._device_id, set()).add(entity.available)
    assert by_device[heat_pump["id"]] == {False}
    assert True in by_device[pump["id"]]


def test_failed_poll_still_unavailable_when_online(setup_entities):
    devices = load_fixture("heat_pump.json")
    devices[0]["deviceStatus"] = 1
    climate = setup_entities("climate", devices)[0][0]
    climate.coordinator.last_update_success = False
    assert climate.available is False


def test_device_missing_from_data_is_unavailable(setup_entities):
    climate = setup_entities("climate", load_fixture("heat_pump.json"))[0][0]
    climate.coordinator.data = []
    assert climate.available is False


# --------------------------------------------------------------------------
# Coordinator logs the change once per direction (log-when-unavailable)
# --------------------------------------------------------------------------
class _Client:
    def __init__(self) -> None:
        self.status = 1

    async def get_all_devices_in_courtyard(self, courtyard_id):
        return [{"id": "d1", "deviceName": "Heat Pump", "deviceStatus": self.status}]

    async def get_device_status(self, device_id):
        return [{"dpId": "101", "dpValue": False}]

    async def get_device_alarms(self, device_id):
        return []


def _coordinator(client):
    coordinator = coordinator_mod.FairlandDataUpdateCoordinator.__new__(
        coordinator_mod.FairlandDataUpdateCoordinator
    )

    class _Entry:
        data = {"courtyard_id": "c1"}

        class runtime_data:  # noqa: N801
            pass

    _Entry.runtime_data.client = client
    coordinator.config_entry = _Entry
    coordinator.offline_device_ids = set()
    return coordinator


def test_coordinator_logs_offline_and_back_once(caplog):
    client = _Client()
    coordinator = _coordinator(client)

    def _poll(status: int) -> list[str]:
        client.status = status
        caplog.clear()
        with caplog.at_level(logging.INFO):
            asyncio.run(coordinator._async_update_data())
        return [r.getMessage() for r in caplog.records if r.levelno == logging.INFO]

    assert _poll(1) == []
    offline = _poll(0)
    assert len(offline) == 1
    assert "Heat Pump is offline" in offline[0]
    assert _poll(0) == []
    assert _poll(0) == []
    assert _poll(1) == ["Heat Pump is back online"]
    assert _poll(1) == []
