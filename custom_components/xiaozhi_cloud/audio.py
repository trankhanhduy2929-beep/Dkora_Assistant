"""Opus/PCM helpers for the Xiaozhi Cloud integration.

The Xiaozhi protocol transports raw Opus packets inside binary WebSocket
frames (protocol v3 framing). Home Assistant's Assist pipeline uses 16 kHz,
16-bit, mono PCM. This module converts between the two formats with FFmpeg,
which is included in Home Assistant OS/Supervised and in the official
Home Assistant Container image.

The OGG/Opus container helpers are intentionally dependency-free so the
integration does not need a native Opus binding.
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import logging
import shutil
import struct
import wave
from collections.abc import AsyncIterable, AsyncIterator, Iterable
from typing import Final

from .const import (
    BINARY_FRAME_TYPE_AUDIO,
    DEFAULT_OUTPUT_CHANNELS,
    DEFAULT_OUTPUT_SAMPLE_RATE,
    FRAME_DURATION_MS,
    INPUT_CHANNELS,
    INPUT_SAMPLE_RATE,
    OPUS_BITRATE,
)

_LOGGER = logging.getLogger(__name__)

# Binary frame header: type(u8) | reserved(u8) | size(u16 BE)
_FRAME_HEADER_V3: Final = struct.Struct(">BBH")
# Binary frame header v2: version(u16) | type(u16) | reserved(u32) |
# timestamp(u32) | payload_size(u32)
_FRAME_HEADER_V2: Final = struct.Struct("<HHIII")

_OGG_SERIAL: Final = 0x58495A48  # "XIZH"
_OGG_HEAD_MAGIC: Final = b"OpusHead"
_OGG_TAGS_MAGIC: Final = b"OpusTags"


class AudioError(Exception):
    """Raised when audio conversion fails."""


def resolve_ffmpeg(ffmpeg_path: str) -> str | None:
    """Return the absolute path of an executable FFmpeg, or None."""
    if not ffmpeg_path:
        return None
    if "/" in ffmpeg_path:
        return ffmpeg_path if shutil.which(ffmpeg_path) else None
    return shutil.which(ffmpeg_path)


# ---------------------------------------------------------------------------
# WebSocket binary framing
# ---------------------------------------------------------------------------
def pack_audio_frame(opus_data: bytes, version: int = 3) -> bytes:
    """Wrap raw Opus data in the binary frame used by the protocol."""
    if version == 2:
        return (
            _FRAME_HEADER_V2.pack(
                2,
                BINARY_FRAME_TYPE_AUDIO,
                0,
                0,
                len(opus_data),
            )
            + opus_data
        )
    return _FRAME_HEADER_V3.pack(BINARY_FRAME_TYPE_AUDIO, 0, len(opus_data)) + opus_data


def unpack_audio_frame(data: bytes, version: int = 3) -> bytes | None:
    """Extract the Opus payload from a binary frame.

    Falls back to treating the whole message as raw Opus when the header does
    not match, which keeps the integration compatible with servers that send
    unframed packets.
    """
    if version == 2:
        if len(data) >= _FRAME_HEADER_V2.size:
            _ver, msg_type, _reserved, _ts, size = _FRAME_HEADER_V2.unpack_from(data)
            if (
                msg_type == BINARY_FRAME_TYPE_AUDIO
                and _FRAME_HEADER_V2.size + size == len(data)
            ):
                return data[_FRAME_HEADER_V2.size :]
        return data or None

    if len(data) >= _FRAME_HEADER_V3.size:
        frame_type, _reserved, size = _FRAME_HEADER_V3.unpack_from(data)
        if _FRAME_HEADER_V3.size + size == len(data):
            if frame_type == BINARY_FRAME_TYPE_AUDIO:
                return data[_FRAME_HEADER_V3.size :]
            # A well-formed non-audio frame (for example a control frame).
            return None

    # Raw Opus fallback. An empty payload is not useful.
    return data or None


# ---------------------------------------------------------------------------
# PCM -> Opus (FFmpeg)
# ---------------------------------------------------------------------------
async def pcm_to_opus_frames(
    pcm_stream: AsyncIterable[bytes],
    ffmpeg_path: str = "ffmpeg",
    sample_rate: int = INPUT_SAMPLE_RATE,
    channels: int = INPUT_CHANNELS,
    frame_duration_ms: int = FRAME_DURATION_MS,
) -> AsyncIterator[bytes]:
    """Convert a raw PCM stream to individual Opus packets.

    The returned packets are suitable for packing with ``pack_audio_frame``.
    """
    if resolved := resolve_ffmpeg(ffmpeg_path):
        executable = resolved
    else:
        raise AudioError(f"FFmpeg executable not found: {ffmpeg_path}")

    proc = await asyncio.create_subprocess_exec(
        executable,
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "s16le",
        "-ar",
        str(sample_rate),
        "-ac",
        str(channels),
        "-i",
        "pipe:0",
        "-c:a",
        "libopus",
        "-b:a",
        OPUS_BITRATE,
        "-frame_duration",
        str(frame_duration_ms),
        "-application",
        "voip",
        "-vbr",
        "on",
        "-fflags",
        "+bitexact",
        "-flush_packets",
        "1",
        "-page_duration",
        "60000",
        "-f",
        "opus",
        "pipe:1",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )

    async def _feed_stdin() -> None:
        assert proc.stdin is not None
        try:
            async for chunk in pcm_stream:
                if chunk:
                    proc.stdin.write(chunk)
                    await proc.stdin.drain()
        except (BrokenPipeError, ConnectionResetError):
            _LOGGER.debug("FFmpeg closed its stdin while PCM was still streaming")
        finally:
            proc.stdin.close()
            with contextlib.suppress(BrokenPipeError, ConnectionResetError):
                await proc.stdin.wait_closed()

    feed_task = asyncio.create_task(_feed_stdin())
    frames = 0
    try:
        assert proc.stdout is not None
        async for opus_packet in _parse_ogg_opus_packets(proc.stdout):
            frames += 1
            yield opus_packet
    finally:
        if not feed_task.done():
            feed_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await feed_task

        stderr_data = b""
        if proc.stderr is not None:
            stderr_data = await proc.stderr.read()
        try:
            returncode = await asyncio.wait_for(proc.wait(), timeout=10)
        except TimeoutError:
            _LOGGER.warning("FFmpeg PCM->Opus did not exit; killing it")
            proc.kill()
            returncode = await proc.wait()

        if stderr_data:
            message = stderr_data.decode(errors="replace").strip()
            if returncode != 0:
                _LOGGER.error("FFmpeg PCM->Opus failed: %s", message)
            else:
                _LOGGER.debug("FFmpeg PCM->Opus: %s", message)

        if returncode != 0 and frames == 0:
            raise AudioError(
                f"FFmpeg PCM->Opus exited with code {returncode}: "
                f"{stderr_data.decode(errors='replace').strip()[:300]}"
            )


# ---------------------------------------------------------------------------
# OGG/Opus container builder and parser
# ---------------------------------------------------------------------------
def _build_ogg_opus_stream(
    opus_packets: Iterable[bytes],
    frame_duration_ms: int = FRAME_DURATION_MS,
    sample_rate: int = DEFAULT_OUTPUT_SAMPLE_RATE,
    channels: int = DEFAULT_OUTPUT_CHANNELS,
) -> bytes:
    """Build a valid OGG/Opus stream from raw Opus packets."""
    packets = list(opus_packets)
    pages: list[bytes] = []

    opus_head = struct.pack(
        "<8sBBHIhB",
        _OGG_HEAD_MAGIC,
        1,  # version
        channels,
        312,  # pre-skip, samples at 48 kHz
        sample_rate,  # original sample rate (informational)
        0,  # output gain
        0,  # channel mapping family
    )
    pages.append(_build_ogg_page(_OGG_SERIAL, 0, 0, 0x02, [opus_head]))

    vendor = b"xiaozhi-cloud"
    opus_tags = (
        struct.pack("<8sI", _OGG_TAGS_MAGIC, len(vendor))
        + vendor
        + struct.pack("<I", 0)
    )
    pages.append(_build_ogg_page(_OGG_SERIAL, 1, 0, 0, [opus_tags]))

    granule = 0
    # Opus always runs internally at 48 kHz. One 60 ms packet advances the
    # granule by 2880 samples, regardless of the original sample rate.
    samples_per_packet = max(1, frame_duration_ms) * 48
    for index, packet in enumerate(packets):
        granule += samples_per_packet
        pages.append(
            _build_ogg_page(
                _OGG_SERIAL,
                index + 2,
                granule,
                0x04 if index == len(packets) - 1 else 0,
                [packet],
            )
        )

    return b"".join(pages)


def _build_ogg_page(
    serial: int,
    page_seq: int,
    granule: int,
    flags: int,
    segments_data: list[bytes],
) -> bytes:
    """Build one OGG page. flags: 0x02 = BOS, 0x04 = EOS."""
    segment_table = bytearray()
    body = bytearray()
    for segment in segments_data:
        remaining = len(segment)
        while remaining >= 255:
            segment_table.append(255)
            remaining -= 255
        segment_table.append(remaining)
        body.extend(segment)

    header = struct.pack(
        "<4sBBqIIIB",
        b"OggS",
        0,
        flags,
        granule,
        serial,
        page_seq,
        0,
        len(segment_table),
    )
    page = bytearray(header + bytes(segment_table) + bytes(body))
    struct.pack_into("<I", page, 22, _ogg_crc32(page))
    return bytes(page)


_OGG_CRC_TABLE: list[int] = [0] * 256
for _table_index in range(256):
    _crc = _table_index << 24
    for _ in range(8):
        _crc = ((_crc << 1) ^ 0x04C11DB7) if _crc & 0x80000000 else _crc << 1
    _OGG_CRC_TABLE[_table_index] = _crc & 0xFFFFFFFF
del _table_index, _crc


def _ogg_crc32(data: bytes | bytearray) -> int:
    """Compute the OGG-specific CRC-32 (poly 0x04C11DB7, no reflection)."""
    crc = 0
    for byte in data:
        crc = ((crc << 8) ^ _OGG_CRC_TABLE[((crc >> 24) & 0xFF) ^ byte]) & 0xFFFFFFFF
    return crc


async def _parse_ogg_opus_packets(
    stdout: asyncio.StreamReader,
) -> AsyncIterator[bytes]:
    """Parse an OGG/Opus stream and yield raw Opus packets."""
    pending_parts: list[bytes] = []

    while True:
        try:
            sync = await stdout.readexactly(4)
        except asyncio.IncompleteReadError:
            break

        if sync != b"OggS":
            _LOGGER.warning("OGG sync lost, got %r", sync)
            break

        try:
            header_rest = await stdout.readexactly(23)
        except asyncio.IncompleteReadError:
            break

        num_segments = header_rest[22]
        try:
            segment_table = await stdout.readexactly(num_segments)
        except asyncio.IncompleteReadError:
            break

        total_data = sum(segment_table)
        try:
            data = await stdout.readexactly(total_data)
        except asyncio.IncompleteReadError:
            break

        offset = 0
        for segment_length in segment_table:
            pending_parts.append(data[offset : offset + segment_length])
            offset += segment_length
            if segment_length < 255:
                packet = b"".join(pending_parts)
                pending_parts = []
                if packet and not packet.startswith((_OGG_HEAD_MAGIC, _OGG_TAGS_MAGIC)):
                    yield packet

    if pending_parts:
        packet = b"".join(pending_parts)
        if packet and not packet.startswith((_OGG_HEAD_MAGIC, _OGG_TAGS_MAGIC)):
            yield packet


# ---------------------------------------------------------------------------
# Opus -> WAV (FFmpeg)
# ---------------------------------------------------------------------------
async def opus_frames_to_wav(
    opus_frames: list[bytes],
    ffmpeg_path: str = "ffmpeg",
    frame_duration_ms: int = FRAME_DURATION_MS,
    sample_rate: int = DEFAULT_OUTPUT_SAMPLE_RATE,
    channels: int = DEFAULT_OUTPUT_CHANNELS,
    preferred_sample_rate: int | None = None,
    preferred_channels: int | None = None,
) -> bytes | None:
    """Decode raw Opus packets to a WAV file, optionally resampling."""
    if not opus_frames:
        return None

    if resolved := resolve_ffmpeg(ffmpeg_path):
        executable = resolved
    else:
        _LOGGER.error("FFmpeg executable not found: %s", ffmpeg_path)
        return None

    output_rate = preferred_sample_rate or sample_rate
    output_channels = preferred_channels or channels
    opus_stream = _build_ogg_opus_stream(
        opus_frames,
        frame_duration_ms=frame_duration_ms,
        sample_rate=sample_rate,
        channels=channels,
    )

    proc = await asyncio.create_subprocess_exec(
        executable,
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "ogg",
        "-i",
        "pipe:0",
        "-f",
        "s16le",
        "-acodec",
        "pcm_s16le",
        "-ar",
        str(output_rate),
        "-ac",
        str(output_channels),
        "pipe:1",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )

    try:
        async with asyncio.timeout(30):
            stdout_data, stderr_data = await proc.communicate(input=opus_stream)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        _LOGGER.error("FFmpeg Opus->WAV timed out")
        return None
    if proc.returncode != 0:
        _LOGGER.error(
            "FFmpeg Opus->WAV failed: %s",
            stderr_data.decode(errors="replace").strip(),
        )
        return None

    if not stdout_data:
        _LOGGER.debug("FFmpeg returned empty PCM data")
        return None

    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav_file:
        wav_file.setnchannels(output_channels)
        wav_file.setsampwidth(2)
        wav_file.setframerate(output_rate)
        wav_file.writeframes(stdout_data)
    return buffer.getvalue()


_FFMPEG_INPUT_FORMATS: Final[dict[str, str]] = {
    "mp3": "mp3",
    "wav": "wav",
    "ogg": "ogg",
    "opus": "ogg",
    "flac": "flac",
    "m4a": "mp4",
    "aac": "aac",
    "webm": "webm",
}


async def decode_audio_to_pcm16(
    audio: bytes,
    extension: str,
    ffmpeg_path: str = "ffmpeg",
    sample_rate: int = INPUT_SAMPLE_RATE,
    channels: int = INPUT_CHANNELS,
) -> bytes | None:
    """Decode a TTS audio blob (mp3/wav/ogg/...) to raw 16-bit PCM.

    Used by the typed-text bridge: Home Assistant TTS engines return MP3 or
    WAV, while the Xiaozhi device protocol expects 16 kHz mono PCM frames.
    """
    if not audio:
        return None

    if resolved := resolve_ffmpeg(ffmpeg_path):
        executable = resolved
    else:
        _LOGGER.error("FFmpeg executable not found: %s", ffmpeg_path)
        return None

    args = [executable, "-hide_banner", "-loglevel", "error"]
    input_format = _FFMPEG_INPUT_FORMATS.get(extension.lower().lstrip("."))
    if input_format:
        args.extend(["-f", input_format])
    args.extend(
        [
            "-i",
            "pipe:0",
            "-f",
            "s16le",
            "-ar",
            str(sample_rate),
            "-ac",
            str(channels),
            "pipe:1",
        ]
    )

    proc = await asyncio.create_subprocess_exec(
        *args,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        async with asyncio.timeout(30):
            stdout_data, stderr_data = await proc.communicate(input=audio)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        _LOGGER.error("FFmpeg TTS decode timed out")
        return None

    if proc.returncode != 0:
        _LOGGER.error(
            "FFmpeg TTS decode failed: %s",
            stderr_data.decode(errors="replace").strip(),
        )
        return None
    return stdout_data or None


def generate_silence_wav(
    duration_ms: int = 300,
    sample_rate: int = DEFAULT_OUTPUT_SAMPLE_RATE,
    channels: int = DEFAULT_OUTPUT_CHANNELS,
) -> bytes:
    """Generate a short silence WAV used as a safe TTS fallback."""
    frames = max(1, sample_rate * duration_ms // 1000)
    silence = b"\x00\x00" * frames * channels
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav_file:
        wav_file.setnchannels(channels)
        wav_file.setsampwidth(2)
        wav_file.setframerate(sample_rate)
        wav_file.writeframes(silence)
    return buffer.getvalue()
