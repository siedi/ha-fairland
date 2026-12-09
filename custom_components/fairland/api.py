"""API client for Fairland."""

from __future__ import annotations

import asyncio
import socket
import ssl
from typing import Any

import aiohttp

from .const import ALARM_HISTORY_SIZE, API_REGIONS, DEFAULT_API_REGION, LOGGER
from .ssl_context import create_ssl_context


class FairlandApiClientError(Exception):
    """Exception to indicate a general API error."""


class FairlandApiClientCommunicationError(
    FairlandApiClientError,
):
    """Exception to indicate a communication error."""


class FairlandApiClientAuthenticationError(
    FairlandApiClientError,
):
    """Exception to indicate an authentication error."""


def _devices_from_group_response(data: dict) -> list:
    """Return owned and shared devices from a deviceAllGroupInfo response.

    The cloud splits a courtyard's devices into ``bindDeviceInfos`` (devices
    owned/bound by this account) and ``shareDeviceInfos`` (devices shared TO
    this account by someone else). An account that only has a device shared to
    it gets an empty ``bindDeviceInfos`` and would otherwise see no devices at
    all (#92). Shared devices carry the same fields and are read and controlled
    exactly like owned ones (verified: reads and writes work without a shareId),
    so we surface both lists.
    """
    return (data.get("bindDeviceInfos") or []) + (data.get("shareDeviceInfos") or [])


# Fields kept from a deviceAlarmPage record. The rest (sn, deviceName,
# groupName, picture, ...) is either PII or already on the device itself.
_ALARM_FIELDS = (
    "code",
    "level",
    "name",
    "showInfo",
    "reason",
    "solution",
    "clearStatus",
    "createTime",
    "clearTime",
)


def _alarms_from_page_response(data: Any, device_id: str) -> list[dict] | None:
    """Return a device's alarm records from a deviceAlarmPage response.

    Newest first. The order the cloud returns is not reliable (#102 saw an
    older E3 listed before a newer A3), so records are sorted by createTime,
    and records belonging to another device are dropped. Returns None when
    the response has no usable record list, so callers can tell "history
    unavailable" apart from "no alarms".
    """
    if not isinstance(data, dict) or not isinstance(data.get("records"), list):
        return None
    records = [
        {key: record.get(key) for key in _ALARM_FIELDS}
        for record in data["records"]
        if isinstance(record, dict) and str(record.get("deviceId")) == str(device_id)
    ]
    return sorted(records, key=lambda r: r.get("createTime") or 0, reverse=True)


def _verify_response_or_raise(response: aiohttp.ClientResponse) -> None:
    """Verify that the response is valid."""
    if response.status in (401, 403):
        msg = "Invalid credentials"
        LOGGER.error(msg)
        raise FairlandApiClientAuthenticationError(
            msg,
        )
    response.raise_for_status()


class FairlandApiClient:
    """Fairland API client."""

    def __init__(
        self,
        username: str,
        password: str,
        session: aiohttp.ClientSession,
        country_code: str = "DE",
        phone_code: str = "49",
        region: str = DEFAULT_API_REGION,
    ) -> None:
        """Initialize the API client."""
        self.username = username
        self.password = password
        self.country_code = country_code
        self.phone_code = phone_code
        self.region = region
        self.token = None
        self.user_id = None
        self._session = session
        self._ssl_context: ssl.SSLContext | None = None

    @property
    def base_url(self) -> str:
        """Base URL of the configured regional API server."""
        return API_REGIONS.get(self.region, API_REGIONS[DEFAULT_API_REGION])

    async def _get_ssl_context(self) -> ssl.SSLContext:
        """Return the TLS context with the bundled intermediate (#125)."""
        if self._ssl_context is None:
            loop = asyncio.get_running_loop()
            self._ssl_context = await loop.run_in_executor(None, create_ssl_context)
        return self._ssl_context

    def _get_headers(self):
        """Get headers for API requests."""
        if not self.token:
            raise FairlandApiClientAuthenticationError("Not logged in")

        return {
            "Content-Type": "application/json",
            "terminal": "2",
            "Authorization": self.token,
            "User-Agent": "Dart/3.5 (dart:io)",
            "Accept": "application/json;charset=UTF-8",
        }

    async def _api_wrapper(
        self,
        method: str,
        url: str,
        payload: dict | None = None,
        headers: dict | None = None,
    ) -> Any:
        """Get information from the API."""
        if headers is None:
            headers = self._get_headers()

        # Payloads here only contain device/group ids, never credentials.
        LOGGER.debug("API request: %s %s payload=%s", method, url, payload)

        try:
            async with asyncio.timeout(10):
                response = await self._session.request(
                    method=method,
                    url=url,
                    headers=headers,
                    json=payload,
                    ssl=await self._get_ssl_context(),
                )
                _verify_response_or_raise(response)
                data = await response.json()
                LOGGER.debug(
                    "API response from %s: code=%s msg=%s",
                    url,
                    data.get("code"),
                    data.get("msg"),
                )
                return data["data"]

        except FairlandApiClientAuthenticationError:
            LOGGER.info("Maybe the token expired. Logging in again")
            await self.login()  # Get a new token
            headers = self._get_headers()  # Get headers with new token
            response = await self._session.request(
                method=method,
                url=url,
                headers=headers,
                json=payload,
                ssl=await self._get_ssl_context(),
            )
            response.raise_for_status()
            data = await response.json()
            return data["data"]

        except TimeoutError as exception:
            msg = f"Timeout error fetching information - {exception}"
            LOGGER.error(msg)
            raise FairlandApiClientCommunicationError(
                msg,
            ) from exception
        except (aiohttp.ClientError, socket.gaierror) as exception:
            msg = f"Error fetching information - {exception}"
            LOGGER.error(msg)
            raise FairlandApiClientCommunicationError(
                msg,
            ) from exception
        except Exception as exception:  # pylint: disable=broad-except
            msg = f"Something really wrong happened! - {exception}"
            LOGGER.error(msg)
            raise FairlandApiClientError(
                msg,
            ) from exception

    async def detect_region(self) -> str:
        """Find the regional server hosting this account.

        Accounts exist on exactly one regional server and the region does
        not follow the user's country (it is picked from the phone's
        location when the account is registered in the app), so the only
        reliable way to find it is to try each region until login succeeds.
        """
        last_auth_error: FairlandApiClientAuthenticationError | None = None
        last_error: FairlandApiClientError | None = None

        for region in API_REGIONS:
            self.region = region
            try:
                await self.login()
            except FairlandApiClientAuthenticationError as exception:
                LOGGER.debug("No account on %s: %s", self.base_url, exception)
                last_auth_error = exception
            except FairlandApiClientError as exception:
                LOGGER.debug("Could not reach %s: %s", self.base_url, exception)
                last_error = exception
            else:
                LOGGER.debug("Account found on %s", self.base_url)
                return region

        # A region we could not reach makes the auth verdict inconclusive,
        # so surface the communication error first.
        raise last_error or last_auth_error

    async def login(self) -> Any:
        """Login to the Fairland API."""
        url = f"{self.base_url}/fyld-user-api/user/loginByPassword"
        payload = {
            "phoneCode": self.phone_code,
            "accountName": self.username,
            "password": self.password,
            "countryCode": self.country_code,
            "randStr": "",
            "ticket": "",
        }
        headers = {
            "Content-Type": "application/json",
            "terminal": "2",
            "User-Agent": "Dart/3.5 (dart:io)",
            "Accept": "application/json;charset=UTF-8",
        }

        def _handle_login_response_error(code, msg):
            """Handle login response error."""
            raise FairlandApiClientAuthenticationError(f"Login failed: {code} {msg}")

        LOGGER.debug(
            "Logging in as %s on %s (phoneCode=%s, countryCode=%s)",
            self.username,
            self.base_url,
            payload["phoneCode"],
            payload["countryCode"],
        )

        try:
            async with asyncio.timeout(10):
                response = await self._session.request(
                    method="post",
                    url=url,
                    headers=headers,
                    json=payload,
                    ssl=await self._get_ssl_context(),
                )
                if response.status != 200:
                    body = await response.text()
                    LOGGER.debug("Login failed with HTTP %s: %s", response.status, body)
                    _handle_login_response_error(response.status, body)

                data = await response.json()
                LOGGER.debug(
                    "Login response: code=%s msg=%s",
                    data.get("code"),
                    data.get("msg"),
                )

                if data["code"] != 200000:
                    _handle_login_response_error(data["code"], data["msg"])

                self.token = data["data"]["authorization"]
                self.user_id = data["data"]["userId"]
                LOGGER.debug("Login successful (userId=%s)", self.user_id)

                return data["data"]

        except TimeoutError as exception:
            msg = f"Timeout error fetching information - {exception}"
            LOGGER.error(msg)
            raise FairlandApiClientCommunicationError(
                msg,
            ) from exception
        except (aiohttp.ClientError, socket.gaierror) as exception:
            msg = f"Error fetching information - {exception}"
            LOGGER.error(msg)
            raise FairlandApiClientCommunicationError(
                msg,
            ) from exception
        except FairlandApiClientAuthenticationError:
            raise
        except Exception as exception:  # pylint: disable=broad-except
            msg = f"Something really wrong happened! - {exception}"
            LOGGER.error(msg)
            raise FairlandApiClientError(
                msg,
            ) from exception

    async def get_courtyards(self) -> Any:
        """Get courtyards."""
        return await self._api_wrapper(
            method="post",
            url=f"{self.base_url}/fyld-device-api/deviceGroupApi/allGroupInfo",
            payload={
                "needDeviceCount": True,
            },
        )

    async def get_all_devices_in_courtyard(self, courtyard_id: str) -> Any:
        """Get all devices in a courtyard."""
        data = await self._api_wrapper(
            method="post",
            url=f"{self.base_url}/fyld-device-api/deviceApi/deviceAllGroupInfo",
            payload={
                "deviceGroupId": courtyard_id,
                "shareId": None,
            },
        )
        return _devices_from_group_response(data)

    async def get_device_status(self, device_id: str) -> Any:
        """Get device status."""
        return await self._api_wrapper(
            method="post",
            url=f"{self.base_url}/fyld-device-api/deviceDataPointApi/deviceDataPointInfo",
            payload={
                "deviceId": device_id,
            },
        )

    async def set_device_status(self, device_id: str, dp_id: str, value: str) -> Any:
        """Set device status."""
        return await self._api_wrapper(
            method="post",
            url=f"{self.base_url}/fyld-device-api/devicePropertySetApi/set",
            payload={
                "deviceId": device_id,
                "dpIdValues": [{"type": "", "dpId": dp_id, "value": value}],
            },
        )

    async def get_device_alarms(self, device_id: str) -> list[dict] | None:
        """Get the newest alarm history records of a device (see #102)."""
        data = await self._api_wrapper(
            method="post",
            url=f"{self.base_url}/fyld-device-api/deviceAlarmApi/deviceAlarmPage",
            payload={
                "deviceId": device_id,
                "pageNum": 1,
                "pageSize": ALARM_HISTORY_SIZE,
            },
        )
        return _alarms_from_page_response(data, device_id)
