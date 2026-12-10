"""Tests for the Xiaozhi WebSocket client message routing."""

from __future__ import annotations

import asyncio
import contextlib
import json
from types import SimpleNamespace

import pytest

from custom_components.xiaozhi_cloud.audio import pack_audio_frame
from custom_components.xiaozhi_cloud.client import (
    XiaozhiClient,
    _safe_close_info,
)
from custom_components.xiaozhi_cloud.const import VOICE_ONLY_ERROR
from custom_components.xiaozhi_cloud.exceptions import XiaozhiConnectionError
from custom_components.xiaozhi_cloud.models import (
    RequestMode,
    XiaozhiConfig,
    XiaozhiRequest,
)


class FakeHass:
    """Small HomeAssistant surface used by the client."""

    def async_create_background_task(self, target, name=None, eager_start=True):
        return asyncio.create_task(target, name=name)


class FakeWS:
    """Capturing WebSocket stub."""

    closed = False

    def __init__(self) -> None:
        self.sent: list[dict] = []

    async def send_str(self, data: str) -> None:
        self.sent.append(json.loads(data))

    async def close(self) -> None:
        self.closed = True


def _client() -> XiaozhiClient:
    config = XiaozhiConfig(
        server_url="wss://example.invalid/xiaozhi/v1/",
        access_token="token",
        device_id="02:11:22:33:44:55",
        client_id="client",
        language="vi-VN",
    )
    return XiaozhiClient(
        FakeHass(),  # type: ignore[arg-type]
        config,
        on_connection_change=lambda: None,
        session=object(),  # type: ignore[arg-type]
    )


def test_message_routing() -> None:
    """STT, TTS and binary frames reach the active request."""
    client = _client()
    request = XiaozhiRequest(mode=RequestMode.VOICE)
    client._connected = True
    client._current = request

    client._handle_stt({"text": "  xin chào  "})
    assert request.stt_text == "xin chào"
    assert request.stt_event.is_set()

    client._handle_tts({"state": "start"})
    client._handle_tts({"state": "sentence_start", "text": "Xin chào"})
    assert request.tts_started is True
    assert request.response_chunks == ["Xin chào"]

    client._handle_binary(pack_audio_frame(b"opus-frame"))
    assert request.audio_frames == [b"opus-frame"]


async def test_send_text_roundtrip() -> None:
    """A typed turn is sent and completed by the TTS stop message."""
    client = _client()
    ws = FakeWS()
    client._ws = ws  # type: ignore[assignment]
    client._connected = True

    task = asyncio.create_task(client.async_send_text("hello", "vi"))
    await asyncio.sleep(0.05)

    request = client._current
    assert request is not None
    client._handle_stt({"text": "hello"})
    client._handle_tts({"state": "start"})
    client._handle_tts({"state": "sentence_start", "text": "Xin chào"})
    client._handle_binary(pack_audio_frame(b"opus-frame"))
    client._handle_tts({"state": "stop"})

    text, frames = await asyncio.wait_for(task, 2)
    assert text == "Xin chào"
    assert frames == [b"opus-frame"]
    assert ws.sent[0]["type"] == "listen"
    assert ws.sent[0]["state"] == "detect"
    assert ws.sent[0]["text"] == "hello"
    assert ws.sent[0]["language"] == "vi"


def test_safe_close_info_without_close_reason() -> None:
    """Newer aiohttp has no close_reason; cleanup must not raise."""
    ws = SimpleNamespace(close_code=1006)
    assert _safe_close_info(ws) == (1006, "")  # type: ignore[arg-type]

    ws_with_reason = SimpleNamespace(close_code=1000, close_reason="bye")
    assert _safe_close_info(ws_with_reason) == (1000, "bye")  # type: ignore[arg-type]

    ws_broken = SimpleNamespace()
    assert _safe_close_info(ws_broken) == (None, "")  # type: ignore[arg-type]


def test_connected_reflects_closed_socket() -> None:
    """A dead socket must not report as connected."""
    client = _client()
    ws = FakeWS()
    client._ws = ws  # type: ignore[assignment]
    client._connected = True
    assert client.connected is True

    ws.closed = True
    assert client.connected is False


class FailingWS(FakeWS):
    """WebSocket whose sends fail like a dead aiohttp socket."""

    async def send_str(self, data: str) -> None:
        raise ConnectionResetError("WebSocket is closed")

    async def send_bytes(self, data: bytes) -> None:
        raise ConnectionResetError("WebSocket is closed")


async def test_send_failure_is_wrapped() -> None:
    """Transport send errors become XiaozhiConnectionError."""
    client = _client()
    client._ws = FailingWS()  # type: ignore[assignment]
    client._connected = True

    with pytest.raises(XiaozhiConnectionError, match="WebSocket is closed"):
        await client._async_send_json({"type": "listen"})
    with pytest.raises(XiaozhiConnectionError, match="WebSocket is closed"):
        await client.async_send_audio(b"opus")


async def test_send_text_includes_session_id_when_known() -> None:
    """Listen messages carry the hello session_id like real firmware."""
    client = _client()
    ws = FakeWS()
    client._ws = ws  # type: ignore[assignment]
    client._connected = True
    client._session_id = "session-123"

    task = asyncio.create_task(client.async_send_text("hello", "vi"))
    await asyncio.sleep(0.05)
    client._handle_tts({"state": "sentence_start", "text": "Xin chào"})
    client._handle_tts({"state": "stop"})
    await asyncio.wait_for(task, 2)

    assert ws.sent[0]["session_id"] == "session-123"


class FakeMCPHandler:
    """Returns a fixed MCP result for routing tests."""

    async def handle_request(self, payload):
        return {
            "jsonrpc": "2.0",
            "id": payload.get("id"),
            "result": {"tools": []},
        }


async def test_mcp_response_includes_session_id() -> None:
    """MCP replies must carry the outer session_id for cloud routing."""
    client = _client()
    ws = FakeWS()
    client._ws = ws  # type: ignore[assignment]
    client._connected = True
    client._session_id = "session-abc"
    client.set_mcp_handler(FakeMCPHandler())  # type: ignore[arg-type]

    await client._async_handle_mcp(
        {
            "type": "mcp",
            "payload": {"jsonrpc": "2.0", "id": 7, "method": "tools/list"},
        }
    )

    assert ws.sent[0]["type"] == "mcp"
    assert ws.sent[0]["session_id"] == "session-abc"
    assert ws.sent[0]["payload"]["id"] == 7


def test_alert_voice_only_fails_request() -> None:
    """The cloud's wake-word-only alert fails the turn immediately."""
    client = _client()
    request = XiaozhiRequest(mode=RequestMode.TEXT)
    client._current = request

    client._handle_alert(
        {
            "type": "alert",
            "status": "ERROR",
            "message": "Detect is only for wake words, do not send long texts.",
        }
    )

    assert request.failed is True
    assert request.error == VOICE_ONLY_ERROR
    assert request.tts_done.is_set()
    assert client._current is None


async def test_reconnect_now_closes_and_schedules() -> None:
    """Forcing a reconnect closes the socket and schedules a new attempt."""
    client = _client()
    ws = FakeWS()
    client._ws = ws  # type: ignore[assignment]
    client._connected = True

    await client.async_reconnect_now()

    assert ws.closed is True
    assert client._ws is None
    assert client._reconnect_task is not None
    client._reconnect_task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await client._reconnect_task


async def test_send_text_waits_then_fails_fast_when_configured() -> None:
    """Without a socket, text waits for reconnect then reports reconnecting."""
    client = _client()
    client._connect_wait_timeout = 0.2
    client._ws = None
    client._connected = False

    with pytest.raises(XiaozhiConnectionError, match="reconnecting"):
        await asyncio.wait_for(client.async_send_text("hello"), timeout=3)
