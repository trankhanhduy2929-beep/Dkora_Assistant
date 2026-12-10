"""OTA activation client for the official Xiaozhi cloud."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable

import aiohttp

from .const import (
    DEFAULT_OTA_URL,
    OTA_POLL_INTERVAL,
    OTA_TIMEOUT,
    USER_AGENT,
    VERSION,
)
from .models import (
    ActivationResult,
    OTAConfig,
    OTAState,
)

_LOGGER = logging.getLogger(__name__)

_OTA_APPLICATION_VERSION = "2.0.4"


class OTAError(Exception):
    """Raised when the OTA endpoint cannot register or activate a device."""


class XiaozhiOTAClient:
    """Register a virtual device with the Xiaozhi cloud."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        ota_url: str = DEFAULT_OTA_URL,
    ) -> None:
        self._session = session
        self._ota_url = ota_url

    async def async_request(
        self,
        device_id: str,
        client_id: str,
        language: str = "vi-VN",
    ) -> ActivationResult:
        """POST device information to the OTA endpoint."""
        headers = {
            "Device-Id": device_id,
            "Client-Id": client_id,
            "Activation-Version": "1",
            "Accept-Language": language,
            "Content-Type": "application/json",
            "User-Agent": f"{USER_AGENT} {VERSION}",
        }
        body = {
            "version": 2,
            "language": language,
            "mac_address": device_id,
            "uuid": client_id,
            "chip_model_name": "esp32s3",
            "application": {
                "name": "xiaozhi",
                "version": _OTA_APPLICATION_VERSION,
            },
            "board": {
                "type": "ha-integration",
                "name": "HomeAssistant",
                "mac": device_id,
            },
        }

        try:
            async with asyncio.timeout(30):
                async with self._session.post(
                    self._ota_url, headers=headers, json=body
                ) as response:
                    if response.status != 200:
                        text = await response.text()
                        raise OTAError(f"OTA HTTP {response.status}: {text[:200]}")
                    try:
                        data = await response.json()
                    except (aiohttp.ContentTypeError, ValueError) as err:
                        raise OTAError(f"Invalid OTA JSON: {err}") from err
        except TimeoutError as err:
            raise OTAError("OTA request timed out") from err
        except aiohttp.ClientError as err:
            raise OTAError(f"OTA request failed: {err}") from err

        return self._parse_response(data)

    async def async_poll(
        self,
        device_id: str,
        client_id: str,
        language: str = "vi-VN",
        timeout: float = OTA_TIMEOUT,
        interval: float = OTA_POLL_INTERVAL,
        progress: Callable[[float], None] | None = None,
    ) -> OTAConfig:
        """Poll until the device is bound on xiaozhi.me.

        The activation code itself stays stable while the binding window is
        open, so repeatedly POSTing the OTA endpoint is safe.
        """
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        last_error: OTAError | None = None

        while loop.time() < deadline:
            try:
                result = await self.async_request(device_id, client_id, language)
                if result.is_activated:
                    if result.config is None:
                        raise OTAError(
                            "OTA reported activation but returned no WebSocket "
                            "credentials"
                        )
                    return result.config
            except OTAError as err:
                # Transient failures are retried until the deadline.
                last_error = err
                _LOGGER.debug("OTA poll failed: %s", err)

            if progress is not None:
                elapsed = timeout - max(0.0, deadline - loop.time())
                progress(min(0.95, elapsed / timeout))

            await asyncio.sleep(interval)

        if last_error is not None:
            raise OTAError(
                f"Activation timed out (last error: {last_error})"
            ) from last_error
        raise OTAError("Activation timed out")

    @staticmethod
    def _parse_response(data: object) -> ActivationResult:
        """Parse an OTA response into a typed result."""
        if not isinstance(data, dict):
            raise OTAError(f"Invalid OTA response type: {type(data).__name__}")

        safe: dict[str, object] = {}
        for key, value in data.items():
            if key in ("websocket", "mqtt"):
                continue
            if key == "activation" and isinstance(value, dict):
                value = {
                    sub_key: sub_value
                    for sub_key, sub_value in value.items()
                    if sub_key != "challenge"
                }
            safe[key] = value
        _LOGGER.debug("OTA response: %s", safe)

        websocket = data.get("websocket")
        activation = data.get("activation")

        ws_url = ""
        ws_token = ""
        if isinstance(websocket, dict):
            ws_url = websocket.get("url") or ""
            ws_token = websocket.get("token") or ""
            if not isinstance(ws_url, str) or not isinstance(ws_token, str):
                raise OTAError("Invalid websocket credentials in OTA response")

        config = (
            OTAConfig(websocket_url=ws_url, access_token=ws_token)
            if ws_url and ws_token
            else None
        )

        if isinstance(activation, dict) and activation.get("code"):
            code = str(activation["code"])
            if not code.isdigit() or len(code) != 6:
                _LOGGER.warning("Unexpected activation code format: %s", code)

            timeout_ms = activation.get("timeout_ms", int(OTA_TIMEOUT * 1000))
            if not isinstance(timeout_ms, (int, float)) or timeout_ms <= 0:
                timeout_ms = int(OTA_TIMEOUT * 1000)

            return ActivationResult(
                state=OTAState.PENDING,
                code=code,
                message=activation.get("message"),
                challenge=activation.get("challenge"),
                timeout_ms=int(timeout_ms),
                config=config,
            )

        if config is not None:
            return ActivationResult(
                state=OTAState.ACTIVATED,
                config=config,
            )

        if isinstance(websocket, dict) and ws_url and not ws_token:
            raise OTAError(
                "Device is not activated on xiaozhi.me (empty WebSocket token)"
            )

        raise OTAError(f"Unexpected OTA response keys: {', '.join(sorted(data))}")
