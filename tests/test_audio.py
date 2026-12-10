"""Tests for Opus framing and audio conversion."""

from __future__ import annotations

import io
import math
import os
import shutil
import struct
import subprocess
import tempfile
import wave
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from custom_components.xiaozhi_cloud.audio import (
    decode_audio_to_pcm16,
    generate_silence_wav,
    opus_frames_to_wav,
    pack_audio_frame,
    pcm_to_opus_frames,
    resolve_ffmpeg,
    unpack_audio_frame,
)

FFMPEG = os.environ.get("XIAOZHI_FFMPEG") or shutil.which("ffmpeg")


def test_pack_unpack_v3() -> None:
    """Protocol v3 frames round-trip."""
    payload = b"\xdb\x83\x02\x02" + bytes(range(32))
    assert unpack_audio_frame(pack_audio_frame(payload, 3), 3) == payload


def test_pack_unpack_v2() -> None:
    """Protocol v2 frames round-trip."""
    payload = b"\xdb\x83\x02\x02"
    assert unpack_audio_frame(pack_audio_frame(payload, 2), 2) == payload


def test_unpack_raw_fallback() -> None:
    """Servers that send raw Opus are still accepted."""
    payload = b"\xdb\x83\x02\x02\xff\xfe"
    assert unpack_audio_frame(payload, 3) == payload


def test_invalid_frame_is_ignored() -> None:
    """A non-audio frame type yields no payload."""
    frame = struct.pack(">BBH", 1, 0, 4) + b"data"
    assert unpack_audio_frame(frame, 3) is None


def test_silence_wav() -> None:
    """The TTS fallback is a valid 16-bit WAV file."""
    data = generate_silence_wav(100, 24000, 1)
    with wave.open(io.BytesIO(data), "rb") as wav:
        assert wav.getnchannels() == 1
        assert wav.getsampwidth() == 2
        assert wav.getframerate() == 24000
        assert wav.getnframes() == 2400


def test_resolve_ffmpeg_missing() -> None:
    """Missing FFmpeg is reported as None."""
    assert resolve_ffmpeg("definitely-not-an-ffmpeg-binary") is None


def _sine_pcm(sample_rate: int = 16000, seconds: float = 1.0) -> bytes:
    frames = int(sample_rate * seconds)
    samples = bytearray()
    for index in range(frames):
        value = int(12000 * math.sin(2 * math.pi * 440 * index / sample_rate))
        samples += struct.pack("<h", value)
    return bytes(samples)


async def _pcm_chunks(data: bytes, size: int = 3200) -> AsyncIterator[bytes]:
    for offset in range(0, len(data), size):
        yield data[offset : offset + size]


@pytest.mark.skipif(FFMPEG is None, reason="FFmpeg is not available")
async def test_decode_tts_mp3_to_pcm16() -> None:
    """A TTS MP3 blob is decoded to 16 kHz mono PCM for the cloud."""
    with tempfile.TemporaryDirectory() as tmp_dir:
        mp3_path = Path(tmp_dir) / "tts.mp3"
        subprocess.run(
            [
                FFMPEG,
                "-hide_banner",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:duration=0.5",
                "-ac",
                "1",
                "-ar",
                "16000",
                "-b:a",
                "32k",
                str(mp3_path),
            ],
            check=True,
        )
        audio = mp3_path.read_bytes()

    pcm = await decode_audio_to_pcm16(audio, "mp3", FFMPEG)
    assert pcm
    assert len(pcm) > 10000


@pytest.mark.skipif(FFMPEG is None, reason="FFmpeg is not available")
async def test_pcm_opus_wav_roundtrip() -> None:
    """PCM -> Opus -> WAV keeps roughly the same duration."""
    pcm = _sine_pcm()
    frames = [
        frame
        async for frame in pcm_to_opus_frames(
            _pcm_chunks(pcm),
            ffmpeg_path=FFMPEG,
        )
    ]
    assert frames
    assert all(frame for frame in frames)

    wav_data = await opus_frames_to_wav(
        frames,
        ffmpeg_path=FFMPEG,
        frame_duration_ms=60,
        sample_rate=24000,
    )
    assert wav_data

    with wave.open(io.BytesIO(wav_data), "rb") as wav:
        duration = wav.getnframes() / wav.getframerate()
    assert 0.8 <= duration <= 1.2
