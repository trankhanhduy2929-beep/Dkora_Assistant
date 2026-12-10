"""Text-to-speech entity that replays Xiaozhi pipeline audio."""

from __future__ import annotations

import asyncio
import logging

from homeassistant.components.tts import (
    ATTR_PREFERRED_SAMPLE_CHANNELS,
    ATTR_PREFERRED_SAMPLE_RATE,
    TextToSpeechEntity,
    TtsAudioType,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .audio import generate_silence_wav, opus_frames_to_wav
from .const import (
    DEFAULT_OUTPUT_CHANNELS,
    SUPPORTED_LANGUAGES,
)
from .entity import XiaozhiBaseEntity
from .runtime import XiaozhiRuntime

_LOGGER = logging.getLogger(__name__)

_WAIT_FOR_AUDIO = 15.0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the Xiaozhi TTS entity."""
    runtime: XiaozhiRuntime = entry.runtime_data
    async_add_entities([XiaozhiTTSEntity(runtime)])


class XiaozhiTTSEntity(XiaozhiBaseEntity, TextToSpeechEntity):
    """Serve the TTS audio that Xiaozhi produced during the voice pipeline.

    Xiaozhi's cloud protocol synthesizes speech as part of a full request; it
    has no standalone "speak this arbitrary text" endpoint. This entity
    therefore reuses the audio from the matching pipeline result. When there
    is no matching audio (for example a local intent or a notification), a
    short silence is returned so the Assist pipeline does not fail.
    """

    _attr_name = "Text-to-speech"
    _attr_supported_languages = SUPPORTED_LANGUAGES

    def __init__(self, runtime: XiaozhiRuntime) -> None:
        super().__init__(runtime)
        self._attr_unique_id = f"{runtime.entry.entry_id}_tts"
        self._attr_default_language = runtime.config.language or "vi"
        languages = list(SUPPORTED_LANGUAGES)
        if runtime.config.language and runtime.config.language not in languages:
            languages.append(runtime.config.language)
        self._attr_supported_languages = languages

    async def async_get_tts_audio(
        self,
        message: str,
        language: str,
        options: dict | None = None,
    ) -> TtsAudioType:
        """Return cached Xiaozhi audio for a pipeline response."""
        options = options or {}
        pipeline = self.runtime.cache.take_for_tts(message)

        if pipeline is None:
            _LOGGER.debug("No cached Xiaozhi audio for TTS text: %r", message[:100])
            return ("wav", generate_silence_wav())

        if not pipeline.ready.is_set():
            try:
                async with asyncio.timeout(_WAIT_FOR_AUDIO):
                    await pipeline.ready.wait()
            except TimeoutError:
                _LOGGER.warning("Timed out waiting for Xiaozhi TTS audio")
                return ("wav", generate_silence_wav())

        if pipeline.failed or not pipeline.audio_frames:
            _LOGGER.debug(
                "Pipeline has no usable audio (failed=%s, frames=%d)",
                pipeline.failed,
                len(pipeline.audio_frames),
            )
            return ("wav", generate_silence_wav())

        preferred_rate = _as_int(options.get(ATTR_PREFERRED_SAMPLE_RATE))
        preferred_channels = _as_int(options.get(ATTR_PREFERRED_SAMPLE_CHANNELS))
        if preferred_rate is not None and not 8000 <= preferred_rate <= 48000:
            preferred_rate = None
        if preferred_channels is not None and preferred_channels not in (1, 2):
            preferred_channels = None

        wav_data = await opus_frames_to_wav(
            pipeline.audio_frames,
            ffmpeg_path=self.runtime.config.ffmpeg_path,
            frame_duration_ms=self.runtime.client.frame_duration_ms,
            sample_rate=self.runtime.client.output_sample_rate,
            channels=DEFAULT_OUTPUT_CHANNELS,
            preferred_sample_rate=preferred_rate,
            preferred_channels=preferred_channels,
        )
        if not wav_data:
            _LOGGER.warning("Failed to decode Xiaozhi TTS audio")
            return ("wav", generate_silence_wav())

        _LOGGER.debug(
            "Serving Xiaozhi TTS audio: %d Opus frames, %d WAV bytes",
            len(pipeline.audio_frames),
            len(wav_data),
        )
        return ("wav", wav_data)


def _as_int(value: object) -> int | None:
    """Return an int for values coming from service options."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None
