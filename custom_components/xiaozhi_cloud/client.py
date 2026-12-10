"""Persistent WebSocket client for the Xiaozhi cloud."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import random
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

import aiohttp
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .audio import pack_audio_frame, unpack_audio_frame
from .const import (
    DEFAULT_OUTPUT_SAMPLE_RATE,
    FRAME_DURATION_MS,
    HELLO_TIMEOUT,
    HELLO_VERSION,
    INPUT_CHANNELS,
    INPUT_SAMPLE_RATE,
    LISTEN_STATE_DETECT,
    LISTEN_STATE_START,
    LISTEN_STATE_STOP,
    MSG_TYPE_ABORT,
    MSG_TYPE_HELLO,
    MSG_TYPE_LISTEN,
    MSG_TYPE_LLM,
    MSG_TYPE_MCP,
    MSG_TYPE_STT,
    MSG_TYPE_TTS,
    PROTOCOL_VERSION,
    RECONNECT_DELAYS,
    TTS_DRAIN_GRACE,
    TTS_STATE_SENTENCE_START,
    TTS_STATE_START,
    TTS_STATE_STOP,
    USER_AGENT,
    VERSION,
    VOICE_ONLY_ERROR,
)
from .exceptions import (
    XiaozhiAuthError,
    XiaozhiConnectionError,
    XiaozhiRequestError,
)
from .models import (
    OTAState,
    RequestMode,
    XiaozhiConfig,
    XiaozhiRequest,
)
from .ota import OTAError, XiaozhiOTAClient

if TYPE_CHECKING:
    from .mcp_handler import MCPHandler

_LOGGER = logging.getLogger(__name__)


def _safe_close_info(
    ws: aiohttp.ClientWebSocketResponse,
) -> tuple[int | None, str]:
    """Return (close_code, close_reason) without ever raising.

    aiohttp removed the public ``close_reason`` attribute in newer releases,
    and accessing it raised AttributeError inside the reader's ``finally``
    block. That skipped all cleanup and reconnect scheduling, leaving the
    client in a zombie "connected" state. This helper must never raise.
    """
    try:
        code: int | None = ws.close_code
    except Exception:
        code = None
    try:
        reason: str = ws.close_reason or ""  # type: ignore[attr-defined]
    except Exception:
        reason = str(getattr(ws, "_close_reason", "") or "")
    return code, reason


class XiaozhiClient:
    """Owns the WebSocket session and routes protocol messages.

    Only one request is active at a time, matching the device protocol. A
    new request aborts the previous one so a satellite can barge in.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        config: XiaozhiConfig,
        on_connection_change: Callable[[], None],
        on_credentials_update: Callable[[str, str], None] | None = None,
        session: aiohttp.ClientSession | None = None,
    ) -> None:
        self._hass = hass
        self._config = config
        self._session = session or async_get_clientsession(hass)
        self._on_connection_change = on_connection_change
        self._on_credentials_update = on_credentials_update

        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._reader_task: asyncio.Task[None] | None = None
        self._reconnect_task: asyncio.Task[None] | None = None
        self._connect_lock = asyncio.Lock()
        self._send_lock = asyncio.Lock()

        self._connected = False
        self._closing = False
        self._hello_event = asyncio.Event()
        self._current: XiaozhiRequest | None = None
        self._reconnect_step = 0
        self._last_error: str | None = None
        self._session_id: str | None = None
        self._output_sample_rate = DEFAULT_OUTPUT_SAMPLE_RATE
        self._frame_duration_ms = FRAME_DURATION_MS
        self._refresh_requested = False
        # How long a request waits for the background reconnect before failing.
        self._connect_wait_timeout = 15.0
        self._mcp_handler: MCPHandler | None = None

    # ------------------------------------------------------------------
    # Public properties
    # ------------------------------------------------------------------
    @property
    def connected(self) -> bool:
        """Return True when the hello handshake has completed and socket is open."""
        ws = self._ws
        return self._connected and ws is not None and not ws.closed

    @property
    def output_sample_rate(self) -> int:
        """Return the TTS sample rate announced by the server."""
        return self._output_sample_rate

    @property
    def frame_duration_ms(self) -> int:
        """Return the Opus frame duration announced by the server."""
        return self._frame_duration_ms

    @property
    def session_id(self) -> str | None:
        """Return the current cloud session id."""
        return self._session_id

    @property
    def last_error(self) -> str | None:
        """Return the last connection error for diagnostics."""
        return self._last_error

    @property
    def language(self) -> str | None:
        """Return the configured language."""
        return self._config.language

    # ------------------------------------------------------------------
    # Connection lifecycle
    # ------------------------------------------------------------------
    async def async_connect(self) -> None:
        """Connect and complete the hello handshake."""
        self._closing = False
        async with self._connect_lock:
            await self._async_connect_once()

    async def _async_wait_until_connected(self) -> bool:
        """Wait briefly for the background reconnect to restore the socket."""
        if self.connected:
            return True
        if self._closing:
            return False
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self._connect_wait_timeout
        _LOGGER.debug(
            "Waiting up to %.0fs for Xiaozhi reconnect",
            self._connect_wait_timeout,
        )
        while loop.time() < deadline and not self._closing:
            await asyncio.sleep(0.5)
            if self.connected:
                return True
        return self.connected

    async def _async_connect_once(self) -> None:
        """Open one WebSocket connection, refreshing credentials if needed."""
        if self._ws is not None:
            await self._async_close_ws()

        if self._refresh_requested:
            await self._async_refresh_credentials()
            self._refresh_requested = False

        for attempt in (0, 1):
            try:
                await self._async_open_ws()
                return
            except XiaozhiAuthError:
                if attempt == 1:
                    raise
                _LOGGER.warning(
                    "Xiaozhi WebSocket rejected the token, refreshing OTA credentials"
                )
                await self._async_refresh_credentials()

    async def _async_open_ws(self) -> None:
        """Open the WebSocket and perform the hello exchange."""
        headers = {
            "Authorization": f"Bearer {self._config.access_token}",
            "Protocol-Version": str(PROTOCOL_VERSION),
            "Device-Id": self._config.device_id,
            "Client-Id": self._config.client_id,
            "User-Agent": f"{USER_AGENT} {VERSION}",
        }
        if self._config.language:
            headers["Accept-Language"] = self._config.language

        try:
            async with asyncio.timeout(30):
                ws = await self._session.ws_connect(
                    self._config.server_url,
                    headers=headers,
                    # The cloud does not reliably answer WebSocket pings;
                    # aiohttp heartbeat caused 1006 closures. Rely on the
                    # server close/reconnect path instead.
                    heartbeat=None,
                    autoping=True,
                    compress=0,
                    max_msg_size=0,
                )
        except aiohttp.WSServerHandshakeError as err:
            if err.status in (401, 403):
                raise XiaozhiAuthError(
                    f"WebSocket handshake rejected with HTTP {err.status}"
                ) from err
            self._last_error = f"WebSocket handshake HTTP {err.status}"
            raise XiaozhiConnectionError(self._last_error) from err
        except (TimeoutError, aiohttp.ClientError, OSError) as err:
            self._last_error = f"Cannot connect to Xiaozhi cloud: {err}"
            raise XiaozhiConnectionError(self._last_error) from err

        self._ws = ws
        self._hello_event.clear()
        self._reader_task = self._hass.async_create_background_task(
            self._async_read_loop(ws),
            "xiaozhi_cloud websocket reader",
        )

        hello: dict[str, Any] = {
            "type": MSG_TYPE_HELLO,
            "version": HELLO_VERSION,
            "transport": "websocket",
            # Advertise MCP like the reference cloud client: bound agents may
            # wait for the MCP initialize/tools exchange before answering.
            "features": {"mcp": True},
            "audio_params": {
                "format": "opus",
                "sample_rate": INPUT_SAMPLE_RATE,
                "channels": INPUT_CHANNELS,
                "frame_duration": FRAME_DURATION_MS,
            },
        }
        if self._config.language:
            hello["audio_params"]["language"] = self._config.language

        try:
            await self._async_send_json(hello)
            async with asyncio.timeout(HELLO_TIMEOUT):
                await self._hello_event.wait()
        except TimeoutError as err:
            self._last_error = "Timed out waiting for the Xiaozhi hello response"
            await self._async_close_ws()
            raise XiaozhiConnectionError(self._last_error) from err
        except (XiaozhiConnectionError, OSError) as err:
            self._last_error = f"Hello exchange failed: {err}"
            await self._async_close_ws()
            raise XiaozhiConnectionError(self._last_error) from err

        self._connected = True
        self._reconnect_step = 0
        self._last_error = None
        _LOGGER.info(
            "Connected to Xiaozhi cloud (session=%s, output=%s Hz, frame=%s ms)",
            self._session_id,
            self._output_sample_rate,
            self._frame_duration_ms,
        )
        self._notify_connection_change()

    async def async_disconnect(self) -> None:
        """Stop reconnecting and close the WebSocket."""
        self._closing = True
        self._connected = False

        if self._reconnect_task is not None and not self._reconnect_task.done():
            self._reconnect_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._reconnect_task
        self._reconnect_task = None

        await self._async_close_ws()
        self._fail_current("Integration is shutting down")
        self._notify_connection_change()

    async def async_reconnect_now(self) -> None:
        """Close the current socket and schedule a fresh reconnect."""
        self._refresh_requested = False
        await self._async_close_ws()
        self._fail_current("Reconnect requested")
        self._notify_connection_change()
        if not self._closing:
            self._schedule_reconnect()

    async def _async_close_ws(self) -> None:
        """Close the current WebSocket and stop its reader."""
        ws = self._ws
        self._ws = None
        self._connected = False
        if ws is not None and not ws.closed:
            with contextlib.suppress(Exception):
                await ws.close()

        reader = self._reader_task
        self._reader_task = None
        if (
            reader is not None
            and not reader.done()
            and reader is not asyncio.current_task()
        ):
            reader.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await reader

    def _schedule_reconnect(self) -> None:
        """Schedule a reconnect if one is not already running."""
        if self._closing:
            return
        if self._reconnect_task is not None and not self._reconnect_task.done():
            return
        self._reconnect_task = self._hass.async_create_background_task(
            self._async_reconnect_loop(),
            "xiaozhi_cloud reconnect",
        )

    async def _async_reconnect_loop(self) -> None:
        """Reconnect with a bounded backoff schedule."""
        try:
            while not self._closing:
                delay = RECONNECT_DELAYS[
                    min(self._reconnect_step, len(RECONNECT_DELAYS) - 1)
                ]
                delay += random.uniform(0, 3)
                _LOGGER.info("Reconnecting to Xiaozhi cloud in %.0f seconds", delay)
                await asyncio.sleep(delay)

                try:
                    async with self._connect_lock:
                        await self._async_connect_once()
                    _LOGGER.info("Reconnected to Xiaozhi cloud")
                    return
                except XiaozhiAuthError as err:
                    self._last_error = str(err)
                    self._refresh_requested = True
                    _LOGGER.warning("Xiaozhi reauthentication required: %s", err)
                except (XiaozhiConnectionError, OSError) as err:
                    self._last_error = str(err)
                    _LOGGER.warning("Xiaozhi reconnect failed: %s", err)
                except Exception:
                    self._last_error = "Unexpected reconnect error"
                    _LOGGER.exception("Unexpected error during Xiaozhi reconnect")

                self._reconnect_step += 1
        finally:
            self._reconnect_task = None

    async def _async_refresh_credentials(self) -> None:
        """Refresh the WebSocket URL/token via the OTA endpoint."""
        ota_client = XiaozhiOTAClient(self._session, self._config.ota_url)
        try:
            result = await ota_client.async_request(
                self._config.device_id,
                self._config.client_id,
                self._config.language or "vi-VN",
            )
        except OTAError as err:
            raise XiaozhiAuthError(f"Could not refresh OTA credentials: {err}") from err

        if result.state is not OTAState.ACTIVATED or result.config is None:
            raise XiaozhiAuthError(
                "Device is no longer activated on xiaozhi.me; "
                "re-add the integration to obtain a new activation code"
            )

        config = result.config
        if (
            config.websocket_url != self._config.server_url
            or config.access_token != self._config.access_token
        ):
            self._config.server_url = config.websocket_url
            self._config.access_token = config.access_token
            _LOGGER.info("Refreshed Xiaozhi cloud WebSocket credentials")
            if self._on_credentials_update is not None:
                self._on_credentials_update(config.websocket_url, config.access_token)

    # ------------------------------------------------------------------
    # Read loop
    # ------------------------------------------------------------------
    async def _async_read_loop(self, ws: aiohttp.ClientWebSocketResponse) -> None:
        """Read messages until the socket closes."""
        close_code: int | None = None
        close_reason = ""
        try:
            async for message in ws:
                if message.type == aiohttp.WSMsgType.TEXT:
                    await self._async_handle_text(message.data)
                elif message.type == aiohttp.WSMsgType.BINARY:
                    self._handle_binary(message.data)
                elif message.type == aiohttp.WSMsgType.ERROR:
                    with contextlib.suppress(Exception):
                        _LOGGER.warning("Xiaozhi WebSocket error: %s", ws.exception())
                elif message.type == aiohttp.WSMsgType.CLOSED:
                    close_code, close_reason = _safe_close_info(ws)
                    break
        except asyncio.CancelledError:
            raise
        except Exception:
            _LOGGER.exception("Unexpected error in Xiaozhi WebSocket reader")
        finally:
            # Must never raise: a crash here previously skipped cleanup and
            # reconnect scheduling, leaving a zombie "connected" client.
            safe_code, safe_reason = _safe_close_info(ws)
            if safe_code is not None:
                close_code = safe_code
                close_reason = safe_reason

            # A stale reader from an old socket must never clobber the state
            # of a newer connection.
            if self._ws is ws:
                self._ws = None
                self._connected = False
                self._session_id = None
                self._fail_current(
                    f"Connection lost ({close_code or 'unknown'}"
                    f"{': ' + close_reason if close_reason else ''})"
                )
                self._notify_connection_change()

                if close_code in (4001, 4003, 4401, 4403, 1008):
                    self._refresh_requested = True
                if not self._closing:
                    _LOGGER.warning(
                        "Xiaozhi WebSocket closed (code=%s, reason=%s)",
                        close_code,
                        close_reason or "none",
                    )
                    self._schedule_reconnect()

    # ------------------------------------------------------------------
    # Message routing
    # ------------------------------------------------------------------
    async def _async_handle_text(self, raw: str) -> None:
        """Route one JSON text message."""
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            _LOGGER.warning("Malformed Xiaozhi JSON: %s", raw[:200])
            return
        if not isinstance(data, dict):
            return

        msg_type = data.get("type")
        if msg_type == MSG_TYPE_HELLO:
            self._handle_hello(data)
        elif msg_type == MSG_TYPE_STT:
            self._handle_stt(data)
        elif msg_type == MSG_TYPE_TTS:
            self._handle_tts(data)
        elif msg_type == MSG_TYPE_LLM:
            if self._current is not None:
                self._current.add_llm_text(str(data.get("text") or ""))
        elif msg_type == MSG_TYPE_MCP:
            await self._async_handle_mcp(data)
        elif msg_type == "alert":
            self._handle_alert(data)
        elif msg_type == "system":
            _LOGGER.info("Xiaozhi cloud system message: %s", data)
        else:
            _LOGGER.debug("Unhandled Xiaozhi message type=%s", msg_type)

    def _handle_alert(self, data: dict[str, Any]) -> None:
        """Handle server alerts, including the text-input rejection."""
        message = str(data.get("message") or "")
        status = str(data.get("status") or "")
        _LOGGER.info("Xiaozhi cloud alert: %s", data)

        # The official cloud rejects long text sent through listen/detect:
        # "Detect is only for wake words, do not send long texts." Fail the
        # request immediately so the user gets a clear answer instead of a
        # 45 second timeout.
        if (
            status.upper() == "ERROR"
            and "detect is only for wake words" in message.lower()
        ):
            request = self._current
            if request is not None:
                self._current = None
                request.fail(VOICE_ONLY_ERROR)

    def _handle_hello(self, data: dict[str, Any]) -> None:
        """Process the server hello and audio parameters."""
        if data.get("transport") not in (None, "websocket"):
            _LOGGER.warning("Unexpected Xiaozhi transport: %s", data.get("transport"))
        self._session_id = data.get("session_id")

        audio_params = data.get("audio_params")
        if isinstance(audio_params, dict):
            sample_rate = audio_params.get("sample_rate")
            if isinstance(sample_rate, int) and 8000 <= sample_rate <= 48000:
                self._output_sample_rate = sample_rate
            frame_duration = audio_params.get("frame_duration")
            if isinstance(frame_duration, int) and frame_duration in (10, 20, 40, 60):
                self._frame_duration_ms = frame_duration

        self._hello_event.set()

    def _handle_stt(self, data: dict[str, Any]) -> None:
        """Route an STT result to the active request."""
        request = self._current
        if request is None:
            _LOGGER.debug("STT result without an active request: %s", data.get("text"))
            return
        text = str(data.get("text") or "").strip()
        _LOGGER.debug("STT result: %s", text)
        request.set_stt(text)

    def _handle_tts(self, data: dict[str, Any]) -> None:
        """Route TTS state and sentence messages."""
        request = self._current
        if request is None:
            return

        state = data.get("state")
        if state == TTS_STATE_START:
            request.tts_started = True
            _LOGGER.debug("TTS started")
        elif state == TTS_STATE_SENTENCE_START:
            text = str(data.get("text") or "")
            request.add_sentence(text)
            _LOGGER.debug("TTS sentence: %s", text[:120])
        elif state == TTS_STATE_STOP:
            _LOGGER.debug("TTS stopped")
            # Keep the request active briefly so trailing binary frames are
            # still attributed to it, then finish it.
            self._hass.async_create_background_task(
                self._async_finish_request(request),
                "xiaozhi_cloud finish request",
            )

    async def _async_finish_request(self, request: XiaozhiRequest) -> None:
        """Finish a request after a short drain grace period."""
        await asyncio.sleep(TTS_DRAIN_GRACE)
        request.finish()
        if not request.stt_text:
            # Make sure a waiter cannot hang if the server skipped STT.
            request.stt_event.set()
        if self._current is request:
            self._current = None

    def _handle_binary(self, data: bytes) -> None:
        """Route an incoming Opus frame to the active request."""
        request = self._current
        if request is None:
            _LOGGER.debug(
                "Dropping %d bytes of audio without an active request", len(data)
            )
            return
        payload = unpack_audio_frame(data, version=PROTOCOL_VERSION)
        if payload:
            request.audio_frames.append(payload)

    def set_mcp_handler(self, handler: MCPHandler) -> None:
        """Register the MCP handler for device-channel tool calls."""
        self._mcp_handler = handler

    async def _async_handle_mcp(self, data: dict[str, Any]) -> None:
        """Route an MCP message to the registered handler and reply."""
        payload = data.get("payload")
        if not isinstance(payload, dict):
            return
        if self._mcp_handler is None:
            _LOGGER.warning("Received MCP message but no handler configured")
            return

        _LOGGER.debug(
            "MCP request id=%s method=%s",
            payload.get("id"),
            payload.get("method"),
        )
        response = await self._mcp_handler.handle_request(payload)
        if response is None:
            return  # notification, no response required

        # The outer session_id is the routing field the cloud uses to match
        # this reply to the waiting MCP request. Without it the backend waits
        # until the turn times out (and may close the socket with 1006).
        message: dict[str, Any] = {"type": MSG_TYPE_MCP, "payload": response}
        session_id = data.get("session_id") or self._session_id
        if session_id:
            message["session_id"] = session_id

        _LOGGER.debug(
            "MCP response id=%s error=%s",
            payload.get("id"),
            response.get("error"),
        )
        with contextlib.suppress(XiaozhiConnectionError):
            await self._async_send_json(message)

    # ------------------------------------------------------------------
    # Request lifecycle
    # ------------------------------------------------------------------
    async def async_start_voice(
        self,
        request: XiaozhiRequest,
        language: str | None = None,
    ) -> None:
        """Start a voice request, aborting any previous one."""
        if not await self._async_wait_until_connected():
            raise XiaozhiConnectionError(
                "Not connected to the Xiaozhi cloud (reconnecting)"
            )

        await self._async_abort_current("A new voice request started")
        self._current = request

        message: dict[str, Any] = self._with_session(
            {
                "type": MSG_TYPE_LISTEN,
                "state": LISTEN_STATE_START,
                "mode": "manual",
            }
        )
        if language:
            message["language"] = language
        try:
            await self._async_send_json(message)
        except Exception as err:
            if self._current is request:
                self._current = None
            request.fail(f"Could not start voice request: {err}")
            raise
        _LOGGER.debug(
            "Started voice request %s (language=%s)", request.request_id, language
        )

    async def async_stop_voice(self) -> None:
        """Tell the cloud that microphone audio has ended."""
        if not self.connected:
            return
        with contextlib.suppress(XiaozhiConnectionError):
            await self._async_send_json(
                {"type": MSG_TYPE_LISTEN, "state": LISTEN_STATE_STOP}
            )
        _LOGGER.debug("Stopped voice request")

    async def async_abort(self, reason: str = "cancelled") -> None:
        """Abort the active request (public wrapper)."""
        await self._async_abort_current(reason)

    async def async_send_audio(self, opus_frame: bytes) -> None:
        """Send one Opus frame as a binary WebSocket message."""
        ws = self._ws
        if ws is None or ws.closed:
            raise XiaozhiConnectionError("WebSocket is closed")
        framed = pack_audio_frame(opus_frame, version=PROTOCOL_VERSION)
        async with self._send_lock:
            try:
                await ws.send_bytes(framed)
            except (
                ConnectionResetError,
                RuntimeError,
                aiohttp.ClientError,
                OSError,
            ) as err:
                self._last_error = f"WebSocket send failed: {err}"
                raise XiaozhiConnectionError("WebSocket is closed") from err

    async def async_send_text(
        self,
        text: str,
        language: str | None = None,
    ) -> tuple[str, list[bytes]]:
        """Send a text turn and wait for the complete response and audio."""
        if not await self._async_wait_until_connected():
            raise XiaozhiConnectionError(
                "Not connected to the Xiaozhi cloud (reconnecting)"
            )

        await self._async_abort_current("A new text request started")
        request = XiaozhiRequest(mode=RequestMode.TEXT, language=language)
        self._current = request

        message: dict[str, Any] = self._with_session(
            {
                "type": MSG_TYPE_LISTEN,
                "state": LISTEN_STATE_DETECT,
                "text": text,
            }
        )
        if language:
            message["language"] = language
        try:
            await self._async_send_json(message)
        except Exception as err:
            if self._current is request:
                self._current = None
            request.fail(f"Could not send text request: {err}")
            raise XiaozhiRequestError(str(err)) from err

        try:
            async with asyncio.timeout(self._config.response_timeout):
                await request.tts_done.wait()
        except TimeoutError as err:
            if request.response_text:
                # Long answers can outlive the TTS stream timeout; keep the
                # partial text/audio instead of discarding the whole turn.
                _LOGGER.warning(
                    "Text request timed out; using partial response (%d chars)",
                    len(request.response_text),
                )
                return request.response_text, list(request.audio_frames)
            request.fail("Text request timed out")
            if self._current is request:
                self._current = None
            with contextlib.suppress(XiaozhiConnectionError):
                await self._async_send_json(
                    self._with_session({"type": MSG_TYPE_ABORT, "reason": "timeout"})
                )
            raise XiaozhiRequestError("Xiaozhi response timed out") from err
        finally:
            if self._current is request:
                self._current = None

        if request.failed:
            raise XiaozhiRequestError(request.error or "Xiaozhi request failed")
        if not request.response_text:
            raise XiaozhiRequestError("Xiaozhi returned an empty response")

        return request.response_text, list(request.audio_frames)

    async def _async_abort_current(self, reason: str) -> None:
        """Abort the active request, if any."""
        request = self._current
        if request is None:
            return
        self._current = None
        if self.connected:
            # Aborting is best-effort; a broken socket must never block the
            # new request that triggered the abort.
            with contextlib.suppress(Exception):
                await self._async_send_json(
                    self._with_session({"type": MSG_TYPE_ABORT, "reason": reason})
                )
        request.fail(reason)

    def _fail_current(self, error: str) -> None:
        """Fail the active request without sending anything."""
        request = self._current
        self._current = None
        if request is not None:
            request.fail(error)

    # ------------------------------------------------------------------
    # Low-level send / notify
    # ------------------------------------------------------------------
    async def _async_send_json(self, payload: dict[str, Any]) -> None:
        """Send a JSON text message."""
        ws = self._ws
        if ws is None or ws.closed:
            raise XiaozhiConnectionError("WebSocket is closed")
        async with self._send_lock:
            try:
                await ws.send_str(json.dumps(payload, ensure_ascii=False))
            except (
                ConnectionResetError,
                RuntimeError,
                aiohttp.ClientError,
                OSError,
            ) as err:
                self._last_error = f"WebSocket send failed: {err}"
                raise XiaozhiConnectionError("WebSocket is closed") from err

    def _with_session(self, message: dict[str, Any]) -> dict[str, Any]:
        """Add the hello session_id to a message when known (like firmware)."""
        if self._session_id:
            message["session_id"] = self._session_id
        return message

    def _notify_connection_change(self) -> None:
        """Notify the entities that the connection state changed."""
        try:
            self._on_connection_change()
        except Exception:
            _LOGGER.exception("Error in Xiaozhi connection change callback")
