#!/usr/bin/env python3
"""Probe the Xiaozhi cloud with the integration's real protocol code.

This is a lab script, not part of the HACS integration. It exercises OTA,
WebSocket hello, text turns and optionally the full STT voice path.

Examples:
    python scripts/cloud_probe.py --text "你好"
    python scripts/cloud_probe.py --stt-wav /tmp/prompt.wav
"""

from __future__ import annotations

import argparse
import asyncio
import json
import secrets
import subprocess
import sys
import uuid
import wave
from pathlib import Path

import aiohttp

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from custom_components.xiaozhi_cloud.audio import (
    opus_frames_to_wav,
    pcm_to_opus_frames,
)
from custom_components.xiaozhi_cloud.client import XiaozhiClient
from custom_components.xiaozhi_cloud.const import (
    DEFAULT_OTA_URL,
    DEFAULT_SERVER_URL,
)
from custom_components.xiaozhi_cloud.models import (
    OTAConfig,
    OTAState,
    RequestMode,
    XiaozhiConfig,
    XiaozhiRequest,
)
from custom_components.xiaozhi_cloud.ota import XiaozhiOTAClient


class FakeHass:
    """Minimal HomeAssistant surface used by XiaozhiClient."""

    def async_create_background_task(self, target, name=None, eager_start=True):
        return asyncio.create_task(target, name=name)


def _load_identity(path: Path) -> dict[str, str]:
    if path.exists():
        return json.loads(path.read_text())
    raw = bytes([0x02]) + secrets.token_bytes(5)
    identity = {
        "device_id": ":".join(f"{byte:02x}" for byte in raw),
        "client_id": str(uuid.uuid4()),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(identity, indent=2))
    return identity


def _wav_to_pcm16(path: Path, ffmpeg: str) -> bytes:
    result = subprocess.run(
        [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(path),
            "-f",
            "s16le",
            "-ac",
            "1",
            "-ar",
            "16000",
            "pipe:1",
        ],
        check=True,
        capture_output=True,
    )
    return result.stdout


async def _pcm_chunks(data: bytes, chunk_size: int = 3200):
    for offset in range(0, len(data), chunk_size):
        yield data[offset : offset + chunk_size]
        await asyncio.sleep(0)


async def _save_wav(
    path: Path, frames: list[bytes], sample_rate: int, frame_ms: int, ffmpeg: str
) -> None:
    wav = await opus_frames_to_wav(
        frames,
        ffmpeg_path=ffmpeg,
        frame_duration_ms=frame_ms,
        sample_rate=sample_rate,
    )
    if not wav:
        print("!! could not decode audio")
        return
    path.write_bytes(wav)
    with wave.open(str(path), "rb") as handle:
        duration = handle.getnframes() / handle.getframerate()
    print(f"audio saved: {path} ({duration:.2f}s, {len(wav)} bytes)")


async def async_main(args: argparse.Namespace) -> int:
    identity = _load_identity(Path(args.identity))
    print("device:", identity)

    async with aiohttp.ClientSession() as session:
        ota = XiaozhiOTAClient(session, args.ota_url)
        result = await ota.async_request(
            identity["device_id"], identity["client_id"], args.language
        )
        print("OTA state:", result.state)
        if result.code:
            print("activation code:", result.code, "(add it on xiaozhi.me)")

        if result.state is OTAState.ACTIVATED and result.config:
            config = result.config
        elif result.config:
            config = result.config
            print("using the pre-activation test token")
        else:
            config = OTAConfig(DEFAULT_SERVER_URL, "test-token")

        config = XiaozhiConfig(
            server_url=config.websocket_url,
            access_token=config.access_token,
            device_id=identity["device_id"],
            client_id=identity["client_id"],
            ota_url=args.ota_url,
            language=args.language,
            ffmpeg_path=args.ffmpeg,
        )

        client = XiaozhiClient(
            FakeHass(),  # type: ignore[arg-type]
            config,
            on_connection_change=lambda: print("connection state changed"),
            session=session,
        )

        try:
            await client.async_connect()
            print(
                f"connected: session={client.session_id} "
                f"out={client.output_sample_rate}Hz "
                f"frame={client.frame_duration_ms}ms"
            )

            if args.text:
                response, frames = await client.async_send_text(
                    args.text, language=args.language
                )
                print("RESPONSE:", response)
                print("OPUS FRAMES:", len(frames))
                await _save_wav(
                    Path(args.out),
                    frames,
                    client.output_sample_rate,
                    client.frame_duration_ms,
                    args.ffmpeg,
                )

            if args.stt_wav:
                pcm = _wav_to_pcm16(Path(args.stt_wav), args.ffmpeg)
                print(f"feeding {len(pcm) / 2 / 16000:.2f}s of PCM to STT")
                request = XiaozhiRequest(mode=RequestMode.VOICE, language=args.language)
                await client.async_start_voice(request, language=args.language)
                count = 0
                async for opus_frame in pcm_to_opus_frames(
                    _pcm_chunks(pcm), ffmpeg_path=args.ffmpeg
                ):
                    await client.async_send_audio(opus_frame)
                    count += 1
                await client.async_stop_voice()
                print("sent opus frames:", count)

                async with asyncio.timeout(30):
                    await request.stt_event.wait()
                print("STT:", request.stt_text)

                async with asyncio.timeout(60):
                    await request.tts_done.wait()
                print("RESPONSE:", request.response_text)
                await _save_wav(
                    Path(args.out),
                    request.audio_frames,
                    client.output_sample_rate,
                    client.frame_duration_ms,
                    args.ffmpeg,
                )

            return 0
        finally:
            await client.async_disconnect()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--text", default="你好，请介绍一下你自己")
    parser.add_argument("--stt-wav", default=None)
    parser.add_argument("--out", default="/tmp/xiaozhi_probe.wav")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--language", default="vi-VN")
    parser.add_argument("--ota-url", default=DEFAULT_OTA_URL)
    parser.add_argument(
        "--identity",
        default=str(ROOT / "scripts" / ".probe_device.json"),
    )
    args = parser.parse_args()
    raise SystemExit(asyncio.run(async_main(args)))


if __name__ == "__main__":
    main()
