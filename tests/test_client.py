"""Tests for the Xiaozhi WebSocket client message routing."""

from __future__ import annotations

import asyncio
import json

from custom_components.xiaozhi_cloud.audio import pack_audio_frame
from custom_components.xiaozhi_cloud.client import XiaozhiClient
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
