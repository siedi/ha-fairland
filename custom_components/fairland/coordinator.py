"""Data update coordinator for Fairland integration."""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import FairlandApiClientCommunicationError, FairlandApiClientError

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .data import FairlandConfigEntry


from .const import DEFAULT_SCAN_INTERVAL, DOMAIN, LOGGER


def device_online(device: dict) -> bool:
    """Return False when the cloud flags the device offline (#105).

    The device-level deviceStatus is 1 while online and 0 once the device
    stopped reporting (verified on a powered-off heat pump). Only an explicit
    0 counts as offline, so a firmware without the field stays available.
    """
    return str(device.get("deviceStatus")) != "0"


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
        # Devices currently flagged offline, so the change is logged once.
        self.offline_device_ids: set[str] = set()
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
            self._log_online_changes(updated_devices)
            return updated_devices

    def _log_online_changes(self, devices: list[dict]) -> None:
        """Log once when a device goes offline and once when it is back."""
        for device in devices:
            device_id = str(device.get("id"))
            name = device.get("deviceName") or device_id
            if not device_online(device):
                if device_id not in self.offline_device_ids:
                    self.offline_device_ids.add(device_id)
                    LOGGER.info(
                        "%s is offline in the iGarden cloud, its entities are "
                        "unavailable until it reports in again",
                        name,
                    )
            elif device_id in self.offline_device_ids:
                self.offline_device_ids.discard(device_id)
                LOGGER.info("%s is back online", name)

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
