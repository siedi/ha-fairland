"""Data update coordinator for Fairland integration."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import FairlandApiClientCommunicationError, FairlandApiClientError

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .data import FairlandConfigEntry


from .const import DEFAULT_SCAN_INTERVAL, DOMAIN, LOGGER


class FairlandDataUpdateCoordinator(DataUpdateCoordinator):
    """Class to manage fetching Fairland data."""

    config_entry: FairlandConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        config_entry: FairlandConfigEntry,
    ) -> None:
        """Initialize the coordinator."""
        self.device_ids = {}
        # (deviceId, dpId) -> (written raw value, monotonic expiry). Pending
        # writes for dps that several entities share (salt VSP dp 146, #107),
        # so one entity's write is seen by the others before the cloud catches up.
        self.shared_pending_writes: dict[tuple[str, str], tuple[Any, float]] = {}
        # Serializes read-modify-write of a shared dp across its entities.
        self.shared_write_locks: dict[tuple[str, str], asyncio.Lock] = {}
        scan_interval = config_entry.options.get(
            "scan_interval",
            config_entry.data.get("scan_interval", DEFAULT_SCAN_INTERVAL),
        )
        super().__init__(
            hass,
            logger=LOGGER,
            name=DOMAIN,
            config_entry=config_entry,
            update_interval=timedelta(seconds=scan_interval),
        )

    async def _async_update_data(self):
        """Fetch data from API."""
        LOGGER.debug("Fetching data from Fairland API")
        LOGGER.debug(
            "Selected courtyard ID: %s", self.config_entry.data["courtyard_id"]
        )
        try:
            devices = await self.config_entry.runtime_data.client.get_all_devices_in_courtyard(
                self.config_entry.data["courtyard_id"]
            )
            # Get updated device data
            updated_devices = []

            for device in devices:
                try:
                    # Get updated device status
                    device_status = (
                        await self.config_entry.runtime_data.client.get_device_status(
                            device["id"],
                        )
                    )
                    # Update the device data
                    updated_device = device.copy()
                    updated_device["dps"] = device_status
                    updated_device["alarms"] = await self._fetch_alarms(device["id"])
                    updated_devices.append(updated_device)
                except (FairlandApiClientCommunicationError, FairlandApiClientError):
                    # Keep the old data
                    updated_devices.append(device)

        except (FairlandApiClientCommunicationError, FairlandApiClientError) as ex:
            raise UpdateFailed(f"Error updating data: {ex}") from ex
        else:
            return updated_devices

    async def _fetch_alarms(self, device_id: str) -> list[dict] | None:
        """Fetch a device's alarm history; None if unavailable.

        Kept separate from the dp fetch so a failing alarm endpoint only makes
        the alarm history unavailable and never drops the device telemetry.
        """
        try:
            return await self.config_entry.runtime_data.client.get_device_alarms(
                device_id
            )
        except (FairlandApiClientCommunicationError, FairlandApiClientError) as ex:
            LOGGER.debug("Alarm history unavailable for %s: %s", device_id, ex)
            return None
