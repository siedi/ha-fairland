"""Select platform for Fairland integration.

Currently exposes the operating-mode enum on Fairland-platform water pumps
(dpId 103) as a writable select entity. The available modes differ per
firmware (e.g. 2-mode pumps report ``{"0": "MI", "1": "backwash"}`` while
3-mode pumps report ``{"0": "AI", "1": "MI", "2": "backwash"}``), so the
int-to-option mapping is parsed from the ``dpProperty`` the device itself
reports instead of being hardcoded (see issue #77).

NOTE: selecting ``Backwash`` will start a real backwash cycle on the pump
for the duration configured by the ``Backwash Duration`` number entity
(dpId 104). Treat this as a deliberate user action.
"""

from __future__ import annotations

import base64
import json
import struct
from typing import TYPE_CHECKING, Any

from homeassistant.components.select import SelectEntity
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity import DeviceInfo, EntityCategory
from homeassistant.util import slugify

from .api import FairlandApiClientCommunicationError, FairlandApiClientError
from .const import (
    DOMAIN,
    INTER_JET_LITHIUM_CATEGORY_CODE,
    LOGGER,
    POOL_SURFER_CATEGORY_CODE,
    SALT_MACHINE_CATEGORY_CODE,
    SAND_CYLINDER_CATEGORY_CODE,
    WATER_PUMP_CATEGORY_CODE,
)
from .entity import FairlandEntity
from .vsp import VSP_SPEED_OPTIONS, FairlandVspEntity, has_vsp

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddEntitiesCallback

    from .coordinator import FairlandDataUpdateCoordinator
    from .data import FairlandConfigEntry


WATER_PUMP_MODE_DP_ID = "103"
WATER_PUMP_MODE_TRANSLATION_KEY = "water_pump_mode"

# Pool-pump flow-unit selector (dp 110). Drives the unit shown by the flow
# sensors and the flow setpoint. Maps by integer key.
WATER_PUMP_FLOW_UNIT_DP_ID = "110"
WATER_PUMP_FLOW_UNIT_SELECT: dict[str, Any] = {
    "translation_key": "water_pump_flow_unit",
    "icon": "mdi:cup-water",
    "entity_category": EntityCategory.CONFIG,
    "int_to_option": {0: "m3h", 1: "l_min", 2: "us_gpm", 3: "imp_gpm"},
}

# Known firmware enum labels → translation-key option names. Option names
# are lowercase snake_case to match the translation file convention.
# Labels not listed here fall through to ``slugify(label)`` and are shown
# untranslated, so new firmware variants still produce a working entity.
WATER_PUMP_MODE_LABEL_TO_OPTION: dict[str, str] = {
    "AI": "auto_inverter",
    "MI": "manual_inverter",
    "backwash": "backwash",
}

# Used when a device reports no parseable dpProperty for dpId 103. Matches
# the 2-mode firmware the platform was originally developed against (#72).
WATER_PUMP_MODE_FALLBACK_INT_TO_OPTION: dict[int, str] = {
    0: "manual_inverter",
    1: "backwash",
}


# Inverter salt chlorinator (saltMachine) enum controls (issue #80). The
# int → option map is parsed from each dp's dpProperty; `label_to_option`
# gives firmware labels a translated option name, anything else falls through
# to slugify so unknown firmware variants still produce a working entity.
SALT_MACHINE_SELECT_TYPES: dict[str, dict[str, Any]] = {
    "132": {
        "translation_key": "salt_machine_mode",
        "icon": "mdi:tune",
        "label_to_option": {
            "inverter": "inverter",
            "auto_ph": "auto_ph",
            "manual": "manual",
        },
    },
    "122": {
        "translation_key": "salt_polarity_reversal",
        "icon": "mdi:swap-horizontal-bold",
        "label_to_option": {
            "2": "2_hours",
            "4": "4_hours",
            "6": "6_hours",
        },
    },
}


# Multiport valve / sand-filter controller (sandCylinder, #80/#81) enum
# controls. Their dpProperty labels are localized (Chinese on this firmware),
# so they map by the integer key via `int_to_option` rather than by label.
# Option names taken from the firmware's own en-US propNameLanguage.
SAND_CYLINDER_SELECT_TYPES: dict[str, dict[str, Any]] = {
    "106": {
        "translation_key": "sand_cylinder_mode",
        "icon": "mdi:valve",
        "int_to_option": {
            0: "no_movement",
            1: "one_touch_rinse",
            2: "recirc",
            3: "closed",
            4: "filter",
            5: "waste",
        },
    },
    "125": {
        "translation_key": "sand_cylinder_pump_control",
        "icon": "mdi:water-pump",
        "int_to_option": {0: "none", 1: "pump_on", 2: "pump_off"},
    },
    "118": {
        "translation_key": "sand_cylinder_pressure_unit",
        "icon": "mdi:gauge",
        "entity_category": EntityCategory.CONFIG,
        "int_to_option": {0: "mpa", 1: "kpa", 2: "psi", 3: "bar"},
    },
    "123": {
        "translation_key": "sand_cylinder_temp_detection",
        "icon": "mdi:thermometer",
        "entity_category": EntityCategory.CONFIG,
        "int_to_option": {0: "off", 1: "celsius", 2: "fahrenheit"},
    },
}


# Counter-current swim jet (poolSurfer, issue #85). dp 21 = "Working mode"
# (firmware nameLanguage): free/timer mode, four preset training programs, a
# surf mode and a custom program. The dp's raw dpProperty labels are stale
# ("TRAINING_MODE_P1..P6") and disagree with the firmware's own
# dpPropertyNameLanguage, so options map by the integer key rather than the
# label (the same approach the sandCylinder selects use).
#
# The current mode is *read* from dp 21, but writing dp 21 alone does not
# switch the mode (confirmed on a real device, #85). The mode change must go
# through the packed "Mode + Status" raw field dp 20, two little-endian
# uint16s: mode (= dp 21) and the run state (= dp 22). So a write builds
# dp 20 = <mode, running-status> and sends it base64-encoded. The running
# status is 3 (FREE_MODE_RUNNING) for free mode and 13 (TRAINING_MODE_RUNNING)
# for the training/surf/custom modes, matching what the on/off/mode
# diagnostics reported. `option_to_mode_status` maps each option to that pair.
#
# NOTE: selecting a training/surf program starts the jet running it.
POOL_SURFER_SELECT_TYPES: dict[str, dict[str, Any]] = {
    "21": {
        "translation_key": "pool_surfer_mode",
        "icon": "mdi:swim",
        "int_to_option": {
            0: "free_or_timed",
            1: "training_1",
            2: "training_2",
            3: "training_3",
            4: "training_4",
            5: "surf",
            6: "custom",
        },
        "write_raw_dp": "20",
        "option_to_mode_status": {
            "free_or_timed": (0, 3),
            "training_1": (1, 13),
            "training_2": (2, 13),
            "training_3": (3, 13),
            "training_4": (4, 13),
            "surf": (5, 13),
            "custom": (6, 13),
        },
    },
}


# Battery swim jet (interjetlithium, issue #94). dp 4 "Mode Settings" is a
# plain value dp (0-4) whose dpProperty carries NO labels, so options map by
# integer key. The labels come from the official Swim Jet X user manual and
# app: the mode dial shows positions 0/1/2/3/4/E/F, where P1-P4 are flow
# speeds low to high, PE is a 5-minute turbo and PF a surf program that
# cycles the flow; 0 (P0) is the no-flow standby position. The dpProperty
# max of 4 may be stale (the poolSurfer enums were), so PE/PF are offered as
# 5/6 pending on-device verification (tracked in #94) — like the P0-P4
# mapping itself, which matches the manual but has not been confirmed
# against the cloud yet.
INTER_JET_SELECT_TYPES: dict[str, dict[str, Any]] = {
    "4": {
        "translation_key": "inter_jet_mode",
        "icon": "mdi:swim",
        "int_to_option": {
            0: "p0_standby",
            1: "p1",
            2: "p2",
            3: "p3",
            4: "p4",
            5: "pe_turbo",
            6: "pf_surf",
        },
    },
}


# Multiport valve pump speeds (sandCylinder dp 124). The value packs the
# filtration speed (1-3) into nibbles 0, 3 and 4 and the backwash speed
# (1-3) into nibbles 1 and 2. Inferred from app changes on one unit:
# filtration V1/V2/V3 = 70177/139810/209443 (backwash 2), backwash
# V1/V2/V3 = 69905/70177/70449 (filtration 1).
SAND_CYLINDER_PUMP_SPEED_DP_ID = "124"
SAND_CYLINDER_PUMP_SPEED_OPTIONS: dict[int, str] = {1: "v1", 2: "v2", 3: "v3"}
_PUMP_SPEED_MASK = 0xFF00F
_BACKWASH_SPEED_MASK = 0x00FF0


def _parse_int(raw: Any) -> int | None:
    """Return raw as int, None if not int-parseable."""
    if isinstance(raw, bool):
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def decode_pump_speed(raw: Any) -> int | None:
    """Return the speed (1-3) from a dp 124 value, None if inconsistent."""
    value = _parse_int(raw)
    if value is None or value < 0:
        return None
    nibbles = {(value >> shift) & 0xF for shift in (0, 12, 16)}
    if len(nibbles) != 1:
        return None
    speed = nibbles.pop()
    return speed if speed in SAND_CYLINDER_PUMP_SPEED_OPTIONS else None


def encode_pump_speed(current: int, speed: int) -> int:
    """Set the speed nibbles of a dp 124 value, keeping the other bits."""
    return (current & ~_PUMP_SPEED_MASK) | speed | speed << 12 | speed << 16


def decode_backwash_speed(raw: Any) -> int | None:
    """Return the backwash speed (1-3) from a dp 124 value, None if inconsistent."""
    value = _parse_int(raw)
    if value is None or value < 0:
        return None
    low, high = (value >> 4) & 0xF, (value >> 8) & 0xF
    if low != high or low not in SAND_CYLINDER_PUMP_SPEED_OPTIONS:
        return None
    return low


def encode_backwash_speed(current: int, speed: int) -> int:
    """Set the backwash nibbles of a dp 124 value, keeping the other bits."""
    return (current & ~_BACKWASH_SPEED_MASK) | speed << 4 | speed << 8


def _has_pump_speed(device_info: dict[str, Any]) -> bool:
    """Return True when the device reports an int-parseable dp 124."""
    for dp in device_info.get("dps", []):
        if dp.get("dpId") == SAND_CYLINDER_PUMP_SPEED_DP_ID:
            return _parse_int(dp.get("dpValue")) is not None
    return False


def _enum_int_keys(dp: dict[str, Any]) -> set[int]:
    """Return the set of integer enum keys advertised in a dp's dpProperty."""
    try:
        prop = json.loads(dp.get("dpProperty") or "")
    except (TypeError, ValueError):
        return set()
    if not isinstance(prop, dict):
        return set()
    keys: set[int] = set()
    for raw_value in prop:
        try:
            keys.add(int(raw_value))
        except (TypeError, ValueError):
            continue
    return keys


def _parse_enum_options(
    dp: dict[str, Any], label_to_option: dict[str, str]
) -> dict[int, str]:
    """Build an enum int → option-name map from a dp's dpProperty."""
    try:
        prop = json.loads(dp.get("dpProperty") or "")
    except (TypeError, ValueError):
        prop = None
    if not isinstance(prop, dict):
        return {}

    options: dict[int, str] = {}
    for raw_value, label in prop.items():
        try:
            value = int(raw_value)
        except (TypeError, ValueError):
            continue
        options[value] = label_to_option.get(str(label), slugify(str(label)))
    return options


def _parse_mode_options(dp: dict[str, Any]) -> dict[int, str]:
    """Build the enum int → option-name map from the dp's dpProperty."""
    try:
        prop = json.loads(dp.get("dpProperty") or "")
    except (TypeError, ValueError):
        prop = None
    if not isinstance(prop, dict):
        LOGGER.debug(
            "No parseable dpProperty for mode dp, using fallback options: %r",
            dp.get("dpProperty"),
        )
        return dict(WATER_PUMP_MODE_FALLBACK_INT_TO_OPTION)

    options: dict[int, str] = {}
    for raw_value, label in prop.items():
        try:
            value = int(raw_value)
        except (TypeError, ValueError):
            continue
        options[value] = WATER_PUMP_MODE_LABEL_TO_OPTION.get(
            str(label), slugify(str(label))
        )
    return options or dict(WATER_PUMP_MODE_FALLBACK_INT_TO_OPTION)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FairlandConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the Fairland select platform."""
    LOGGER.debug("Setting up Fairland select platform")

    entities = []
    for device_info in entry.runtime_data.coordinator.data:
        if "dps" not in device_info:
            continue
        category = device_info.get("categoryCode")

        if category == WATER_PUMP_CATEGORY_CODE:
            dp_ids = {dp.get("dpId") for dp in device_info["dps"]}
            if WATER_PUMP_MODE_DP_ID in dp_ids:
                entities.append(
                    FairlandWaterPumpModeSelect(
                        coordinator=entry.runtime_data.coordinator,
                        device_info=device_info,
                    )
                )
            if WATER_PUMP_FLOW_UNIT_DP_ID in dp_ids:
                entities.append(
                    FairlandDpSelect(
                        coordinator=entry.runtime_data.coordinator,
                        device_info=device_info,
                        dp_id=WATER_PUMP_FLOW_UNIT_DP_ID,
                        config=WATER_PUMP_FLOW_UNIT_SELECT,
                    )
                )
        elif category in (
            SALT_MACHINE_CATEGORY_CODE,
            SAND_CYLINDER_CATEGORY_CODE,
            POOL_SURFER_CATEGORY_CODE,
            INTER_JET_LITHIUM_CATEGORY_CODE,
        ):
            select_types = {
                SALT_MACHINE_CATEGORY_CODE: SALT_MACHINE_SELECT_TYPES,
                SAND_CYLINDER_CATEGORY_CODE: SAND_CYLINDER_SELECT_TYPES,
                POOL_SURFER_CATEGORY_CODE: POOL_SURFER_SELECT_TYPES,
                INTER_JET_LITHIUM_CATEGORY_CODE: INTER_JET_SELECT_TYPES,
            }[category]
            dp_ids = {dp.get("dpId") for dp in device_info["dps"]}
            for dp_id, config in select_types.items():
                if dp_id not in dp_ids:
                    continue
                entities.append(
                    FairlandDpSelect(
                        coordinator=entry.runtime_data.coordinator,
                        device_info=device_info,
                        dp_id=dp_id,
                        config=config,
                    )
                )
            # Salt chlorinator: VSP speed, byte 1 of the packed dp 146 (#107).
            if category == SALT_MACHINE_CATEGORY_CODE and has_vsp(device_info):
                entities.append(
                    FairlandVspSpeedSelect(
                        coordinator=entry.runtime_data.coordinator,
                        device_info=device_info,
                    )
                )
            if category == SAND_CYLINDER_CATEGORY_CODE and _has_pump_speed(device_info):
                entities.append(
                    FairlandSandCylinderPumpSpeedSelect(
                        coordinator=entry.runtime_data.coordinator,
                        device_info=device_info,
                    )
                )
                entities.append(
                    FairlandSandCylinderBackwashSpeedSelect(
                        coordinator=entry.runtime_data.coordinator,
                        device_info=device_info,
                    )
                )
    async_add_entities(entities, True)


class FairlandWaterPumpModeSelect(FairlandEntity, SelectEntity):
    """Operating mode select for Fairland-platform water pumps (dpId 103)."""

    _attr_has_entity_name = True
    _attr_icon = "mdi:tune"
    _attr_translation_key = WATER_PUMP_MODE_TRANSLATION_KEY

    def __init__(
        self,
        coordinator: FairlandDataUpdateCoordinator,
        device_info: dict[str, Any],
    ) -> None:
        """Initialize the select entity."""
        super().__init__(coordinator)

        self._device_info = device_info
        self._device_id = device_info["id"]
        self._int_to_option: dict[int, str] = {}
        self._option_to_int: dict[str, int] = {}

        self._attr_unique_id = f"{DOMAIN}_{self._device_id}_mode"

        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._device_id)},
            name=device_info["deviceName"],
            manufacturer="Fairland",
            model=device_info.get("deviceName", "Unknown"),
            sw_version=device_info.get("version", "Unknown"),
        )

        self._update_state()

    @property
    def available(self) -> bool:
        """Return if entity is available."""
        return self.coordinator.last_update_success

    def _update_state(self) -> None:
        """Update options and current option from device data."""
        if "dps" not in self._device_info:
            return
        for dp in self._device_info["dps"]:
            if dp["dpId"] == WATER_PUMP_MODE_DP_ID:
                self._int_to_option = _parse_mode_options(dp)
                self._option_to_int = {v: k for k, v in self._int_to_option.items()}
                self._attr_options = list(self._int_to_option.values())
                raw = self._effective_dp_value(WATER_PUMP_MODE_DP_ID, dp.get("dpValue"))
                try:
                    self._attr_current_option = self._int_to_option.get(int(raw))
                except (TypeError, ValueError):
                    self._attr_current_option = None
                self._attr_available = self._attr_current_option is not None
                return
        self._attr_available = False

    async def async_select_option(self, option: str) -> None:
        """Write a new mode to the pump."""
        if option not in self._option_to_int:
            LOGGER.error("Refusing to set unknown mode option: %r", option)
            return
        target_int = self._option_to_int[option]
        try:
            await self.coordinator.config_entry.runtime_data.client.set_device_status(
                self._device_id,
                WATER_PUMP_MODE_DP_ID,
                target_int,
            )
            # Optimistisch setzen; die Cloud meldet den neuen Wert erst nach
            # 2-4 s zurück, ein sofortiger Refresh würde den alten Wert lesen
            # und die UI zurückspringen lassen (#77).
            self._note_pending_write(WATER_PUMP_MODE_DP_ID, target_int)
            self._attr_current_option = option
            self.async_write_ha_state()
            self._schedule_write_refresh()
        except (FairlandApiClientCommunicationError, FairlandApiClientError) as ex:
            LOGGER.error("Error setting mode: %s", ex)

    async def async_added_to_hass(self) -> None:
        """When entity is added to hass."""
        self.async_on_remove(
            self.coordinator.async_add_listener(self._handle_coordinator_update)
        )

    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        for device in self.coordinator.data:
            if device["id"] == self._device_id:
                self._device_info = device
                self._update_state()
                self.async_write_ha_state()
                break

    async def async_update(self) -> None:
        """Update the entity."""
        await self.coordinator.async_request_refresh()


class FairlandDpSelect(FairlandEntity, SelectEntity):
    """Generic dpProperty-driven enum select (saltMachine controls, #80)."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: FairlandDataUpdateCoordinator,
        device_info: dict[str, Any],
        dp_id: str,
        config: dict[str, Any],
    ) -> None:
        """Initialize the select entity."""
        super().__init__(coordinator)

        self._device_info = device_info
        self._device_id = device_info["id"]
        self._dp_id = dp_id
        self._label_to_option = config.get("label_to_option", {})
        # When given, the enum is mapped by its integer key (firmware labels
        # may be localized); otherwise it is parsed from the dpProperty labels.
        self._int_to_option_override = config.get("int_to_option")
        self._int_to_option: dict[int, str] = {}
        self._option_to_int: dict[str, int] = {}
        # Swim-jet mode: written via the packed dp 20 raw field instead of the
        # read dp (writing dp 21 alone does nothing). See POOL_SURFER_SELECT_TYPES.
        self._write_raw_dp = config.get("write_raw_dp")
        self._option_mode_status = config.get("option_to_mode_status")

        self._attr_icon = config.get("icon")
        self._attr_translation_key = config.get("translation_key")
        self._attr_entity_category = config.get("entity_category")
        self._attr_unique_id = f"{DOMAIN}_{self._device_id}_select_{dp_id}"

        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._device_id)},
            name=device_info["deviceName"],
            manufacturer="Fairland",
            model=device_info.get("deviceName", "Unknown"),
            sw_version=device_info.get("version", "Unknown"),
        )

        self._update_state()

    @property
    def available(self) -> bool:
        """Return if entity is available."""
        return self.coordinator.last_update_success

    def _update_state(self) -> None:
        """Update options and current option from device data."""
        if "dps" not in self._device_info:
            return
        for dp in self._device_info["dps"]:
            if dp["dpId"] == self._dp_id:
                if self._int_to_option_override is not None:
                    valid = _enum_int_keys(dp)
                    self._int_to_option = {
                        i: opt
                        for i, opt in self._int_to_option_override.items()
                        if not valid or i in valid
                    }
                else:
                    self._int_to_option = _parse_enum_options(dp, self._label_to_option)
                self._option_to_int = {v: k for k, v in self._int_to_option.items()}
                self._attr_options = list(self._int_to_option.values())
                raw = self._effective_dp_value(self._dp_id, dp.get("dpValue"))
                try:
                    self._attr_current_option = self._int_to_option.get(int(raw))
                except (TypeError, ValueError):
                    self._attr_current_option = None
                self._attr_available = self._attr_current_option is not None
                return
        self._attr_available = False

    async def async_select_option(self, option: str) -> None:
        """Write a new option to the device."""
        if option not in self._option_to_int:
            LOGGER.error(
                "Refusing to set unknown option %r on dp %s", option, self._dp_id
            )
            return
        target_int = self._option_to_int[option]
        # Normally the option's integer is written straight to the read dp.
        # For the swim-jet mode, the device only reacts to the packed dp 20
        # "Mode + Status" field, so build <mode, running-status> as two
        # little-endian uint16s and send it base64-encoded. Either way the
        # pending write is noted on the read dp (dp 21 == mode) so the option
        # holds optimistically until the device reports the new mode back.
        if self._write_raw_dp is not None and self._option_mode_status is not None:
            mode, status = self._option_mode_status[option]
            write_dp = self._write_raw_dp
            write_value: Any = base64.b64encode(
                struct.pack("<HH", mode, status)
            ).decode()
        else:
            write_dp = self._dp_id
            write_value = target_int
        try:
            await self.coordinator.config_entry.runtime_data.client.set_device_status(
                self._device_id,
                write_dp,
                write_value,
            )
            # Optimistisch setzen; die Cloud meldet den neuen Wert erst nach
            # 2-4 s zurück (#77).
            self._note_pending_write(self._dp_id, target_int)
            self._attr_current_option = option
            self.async_write_ha_state()
            self._schedule_write_refresh()
        except (FairlandApiClientCommunicationError, FairlandApiClientError) as ex:
            LOGGER.error("Error setting option on dp %s: %s", self._dp_id, ex)

    async def async_added_to_hass(self) -> None:
        """When entity is added to hass."""
        self.async_on_remove(
            self.coordinator.async_add_listener(self._handle_coordinator_update)
        )

    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        for device in self.coordinator.data:
            if device["id"] == self._device_id:
                self._device_info = device
                self._update_state()
                self.async_write_ha_state()
                break

    async def async_update(self) -> None:
        """Update the entity."""
        await self.coordinator.async_request_refresh()


class FairlandVspSpeedSelect(FairlandVspEntity, SelectEntity):
    """VSP pump speed for salt chlorinators (dp 146 byte 1, #107)."""

    _attr_icon = "mdi:speedometer"
    _attr_translation_key = "salt_vsp_speed"
    _attr_options = list(VSP_SPEED_OPTIONS.values())

    def __init__(
        self,
        coordinator: FairlandDataUpdateCoordinator,
        device_info: dict[str, Any],
    ) -> None:
        """Initialize the VSP speed select."""
        super().__init__(coordinator, device_info)
        self._attr_unique_id = f"{DOMAIN}_{self._device_id}_select_vsp_speed"

    @property
    def current_option(self) -> str | None:
        """Return the selected VSP speed."""
        vsp = self._vsp()
        return None if vsp is None else VSP_SPEED_OPTIONS.get(vsp[1])

    async def async_select_option(self, option: str) -> None:
        """Write a new VSP speed, keeping the toggle."""
        speed = next((i for i, o in VSP_SPEED_OPTIONS.items() if o == option), None)
        if speed is None:
            LOGGER.error("Refusing to set unknown VSP speed option: %r", option)
            return
        await self._async_write_vsp(speed=speed)


class FairlandSandCylinderPumpSpeedSelect(FairlandEntity, SelectEntity):
    """Filtration pump speed for multiport valves (sandCylinder dp 124)."""

    _attr_has_entity_name = True
    _attr_icon = "mdi:speedometer"
    _attr_translation_key = "sand_cylinder_pump_speed"
    _attr_options = list(SAND_CYLINDER_PUMP_SPEED_OPTIONS.values())
    _unique_suffix = "pump_speed"
    _label = "Pump speed"

    @staticmethod
    def _decode(raw: Any) -> int | None:
        return decode_pump_speed(raw)

    @staticmethod
    def _encode(current: int, speed: int) -> int:
        return encode_pump_speed(current, speed)

    def __init__(
        self,
        coordinator: FairlandDataUpdateCoordinator,
        device_info: dict[str, Any],
    ) -> None:
        """Initialize the pump speed select."""
        super().__init__(coordinator)

        self._device_info = device_info
        self._device_id = device_info["id"]
        self._dp_id = SAND_CYLINDER_PUMP_SPEED_DP_ID
        self._attr_unique_id = (
            f"{DOMAIN}_{self._device_id}_select_{self._unique_suffix}"
        )

        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._device_id)},
            name=device_info["deviceName"],
            manufacturer="Fairland",
            model=device_info.get("deviceName", "Unknown"),
            sw_version=device_info.get("version", "Unknown"),
        )

    @property
    def available(self) -> bool:
        """Return if entity is available."""
        return self.coordinator.last_update_success

    def _raw(self) -> Any:
        """Return the current dp 124 value, honoring pending writes."""
        for dp in self._device_info.get("dps", []):
            if dp.get("dpId") == self._dp_id:
                return self._effective_shared_dp_value(
                    self._device_id, self._dp_id, dp.get("dpValue")
                )
        return None

    @property
    def current_option(self) -> str | None:
        """Return the selected pump speed."""
        speed = self._decode(self._raw())
        return None if speed is None else SAND_CYLINDER_PUMP_SPEED_OPTIONS[speed]

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Expose the raw dp value."""
        return {"raw_value": self._raw()}

    async def async_select_option(self, option: str) -> None:
        """Write a new pump speed, keeping the other nibbles."""
        speed = next(
            (i for i, o in SAND_CYLINDER_PUMP_SPEED_OPTIONS.items() if o == option),
            None,
        )
        if speed is None:
            msg = f"Unknown {self._label.lower()} option: {option!r}"
            raise HomeAssistantError(msg)
        async with self._shared_write_lock(self._device_id, self._dp_id):
            current = _parse_int(self._raw())
            if current is None or decode_pump_speed(current) is None:
                msg = (
                    f"{self._label} write refused: dp {self._dp_id} "
                    "unreadable or undecodable"
                )
                raise HomeAssistantError(msg)
            value = self._encode(current, speed)
            client = self.coordinator.config_entry.runtime_data.client
            try:
                await client.set_device_status(self._device_id, self._dp_id, value)
            except (FairlandApiClientCommunicationError, FairlandApiClientError) as ex:
                msg = f"Error setting {self._label.lower()}: {ex}"
                raise HomeAssistantError(msg) from ex
            self._note_shared_pending_write(self._device_id, self._dp_id, value)
        self.async_write_ha_state()
        self._schedule_write_refresh()

    async def async_added_to_hass(self) -> None:
        """When entity is added to hass."""
        self.async_on_remove(
            self.coordinator.async_add_listener(self._handle_coordinator_update)
        )

    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        for device in self.coordinator.data:
            if device["id"] == self._device_id:
                self._device_info = device
                self.async_write_ha_state()
                break


class FairlandSandCylinderBackwashSpeedSelect(FairlandSandCylinderPumpSpeedSelect):
    """Backwash pump speed for multiport valves (dp 124 nibbles 1 and 2)."""

    _attr_translation_key = "sand_cylinder_backwash_pump_speed"
    _attr_entity_category = EntityCategory.CONFIG
    _unique_suffix = "backwash_pump_speed"
    _label = "Backwash pump speed"

    @staticmethod
    def _decode(raw: Any) -> int | None:
        return decode_backwash_speed(raw)

    @staticmethod
    def _encode(current: int, speed: int) -> int:
        return encode_backwash_speed(current, speed)
