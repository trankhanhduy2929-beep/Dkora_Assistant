"""Speech-to-text entity backed by the Xiaozhi cloud pipeline."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterable

from homeassistant.components.stt import (
    AudioBitRates,
    AudioChannels,
    AudioCodecs,
    AudioFormats,
    AudioSampleRates,
    SpeechMetadata,
    SpeechResult,
    SpeechResultState,
    SpeechToTextEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .audio import AudioError, pcm_to_opus_frames
from .const import (
    INPUT_CHANNELS,
    INPUT_SAMPLE_RATE,
    STT_TIMEOUT,
    SUPPORTED_LANGUAGES,
)
from .entity import XiaozhiBaseEntity
from .exceptions import XiaozhiConnectionError
from .models import PipelineResult, RequestMode, XiaozhiRequest
from .runtime import XiaozhiRuntime

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the Xiaozhi STT entity."""
    runtime: XiaozhiRuntime = entry.runtime_data
    async_add_entities([XiaozhiSTTEntity(runtime)])


class XiaozhiSTTEntity(XiaozhiBaseEntity, SpeechToTextEntity):
    """Stream one utterance to Xiaozhi and return its transcript.

    Xiaozhi answers the same request with STT + LLM + TTS. The transcript is
    returned immediately while a background task keeps collecting the answer
    and audio for the conversation and TTS stages.
    """

    _attr_name = "Speech-to-text"
    _attr_unique_id: str

    def __init__(self, runtime: XiaozhiRuntime) -> None:
        super().__init__(runtime)
        self._attr_unique_id = f"{runtime.entry.entry_id}_stt"

    @property
    def supported_languages(self) -> list[str]:
        """Return accepted languages."""
        return SUPPORTED_LANGUAGES

    @property
    def supported_formats(self) -> list[AudioFormats]:
        """Return supported audio formats."""
        return [AudioFormats.WAV]

    @property
    def supported_codecs(self) -> list[AudioCodecs]:
        """Return supported audio codecs."""
        return [AudioCodecs.PCM]

    @property
    def supported_bit_rates(self) -> list[AudioBitRates]:
        """Return supported bit rates."""
        return [AudioBitRates.BITRATE_16]

    @property
    def supported_sample_rates(self) -> list[AudioSampleRates]:
        """Return supported sample rates."""
        return [AudioSampleRates.SAMPLERATE_16000]

    @property
    def supported_channels(self) -> list[AudioChannels]:
        """Return supported channels."""
        return [AudioChannels.CHANNEL_MONO]

    @callback
    def check_metadata(self, metadata: SpeechMetadata) -> bool:
        """Accept any language; the cloud agent decides the ASR language."""
        return (
            metadata.format in self.supported_formats
            and metadata.codec in self.supported_codecs
            and metadata.bit_rate in self.supported_bit_rates
            and metadata.sample_rate in self.supported_sample_rates
            and metadata.channel in self.supported_channels
        )

    async def async_process_audio_stream(
        self,
        metadata: SpeechMetadata,
        stream: AsyncIterable[bytes],
    ) -> SpeechResult:
        """Stream audio to Xiaozhi and return the transcript."""
        if not self.runtime.client.connected:
            _LOGGER.warning("STT requested while Xiaozhi is disconnected")
            return SpeechResult(text=None, result=SpeechResultState.ERROR)

        if not self.runtime.ffmpeg_available:
            _LOGGER.error("STT requested but FFmpeg is unavailable")
            return SpeechResult(text=None, result=SpeechResultState.ERROR)

        request = XiaozhiRequest(
            mode=RequestMode.VOICE,
            language=metadata.language,
        )

        try:
            await self.runtime.client.async_start_voice(
                request, language=metadata.language
            )

            frame_count = 0
            async for opus_frame in pcm_to_opus_frames(
                stream,
                ffmpeg_path=self.runtime.config.ffmpeg_path,
                sample_rate=INPUT_SAMPLE_RATE,
                channels=INPUT_CHANNELS,
            ):
                await self.runtime.client.async_send_audio(opus_frame)
                frame_count += 1

            if frame_count == 0:
                _LOGGER.warning("No audio frames were produced from the STT stream")
                await self._async_abort("empty audio")
                return SpeechResult(text=None, result=SpeechResultState.ERROR)

            await self.runtime.client.async_stop_voice()
            _LOGGER.debug("Sent %d Opus frames to Xiaozhi", frame_count)

            async with asyncio.timeout(STT_TIMEOUT):
                await request.stt_event.wait()

        except asyncio.CancelledError:
            await self._async_abort("stt cancelled")
            raise
        except TimeoutError:
            _LOGGER.warning("Timed out waiting for Xiaozhi STT result")
            await self._async_abort("stt timeout")
            return SpeechResult(text=None, result=SpeechResultState.ERROR)
        except AudioError as err:
            _LOGGER.error("Audio conversion failed: %s", err)
            await self._async_abort("audio error")
            return SpeechResult(text=None, result=SpeechResultState.ERROR)
        except (XiaozhiConnectionError, OSError) as err:
            _LOGGER.warning("STT streaming failed: %s", err)
            await self._async_abort("connection error")
            return SpeechResult(text=None, result=SpeechResultState.ERROR)
        except Exception:
            _LOGGER.exception("Unexpected error while streaming STT audio")
            await self._async_abort("unexpected error")
            return SpeechResult(text=None, result=SpeechResultState.ERROR)

        if request.failed:
            _LOGGER.warning("Xiaozhi pipeline failed before STT: %s", request.error)
            return SpeechResult(text=None, result=SpeechResultState.ERROR)

        stt_text = (request.stt_text or "").strip()
        if not stt_text:
            _LOGGER.warning("Xiaozhi returned an empty transcript")
            await self._async_abort("empty transcript")
            return SpeechResult(text=None, result=SpeechResultState.ERROR)

        pipeline = self.runtime.cache.register(request.request_id, stt_text)
        request.pipeline = pipeline
        self.hass.async_create_background_task(
            self._async_collect_pipeline(request, pipeline),
            "xiaozhi_cloud collect pipeline",
        )

        _LOGGER.debug("STT result: %s (collecting answer in background)", stt_text)
        return SpeechResult(text=stt_text, result=SpeechResultState.SUCCESS)

    async def async_will_remove_from_hass(self) -> None:
        """Abort an in-flight request when the entity is removed."""
        await self._async_abort("entity removed")
        await super().async_will_remove_from_hass()

    async def _async_abort(self, reason: str) -> None:
        """Abort the active Xiaozhi request, ignoring transport errors."""
        with contextlib.suppress(Exception):
            await self.runtime.client.async_abort(reason)

    async def _async_collect_pipeline(
        self,
        request: XiaozhiRequest,
        pipeline: PipelineResult,
    ) -> None:
        """Collect LLM text and TTS audio after the STT result was returned."""
        try:
            async with asyncio.timeout(self.runtime.config.pipeline_timeout):
                await request.tts_done.wait()
        except TimeoutError:
            if request.response_text:
                # Long answers may outlive the collect timeout; deliver the
                # partial response/audio instead of failing the whole turn.
                _LOGGER.warning(
                    "Timed out collecting full Xiaozhi answer; using partial "
                    "response for: %s",
                    pipeline.stt_text,
                )
                self.runtime.cache.complete(
                    pipeline,
                    request.response_text,
                    list(request.audio_frames),
                )
                await self._async_abort("pipeline timeout")
                return
            _LOGGER.warning(
                "Timed out collecting the Xiaozhi answer for: %s", pipeline.stt_text
            )
            self.runtime.cache.fail(pipeline, "Timed out waiting for Xiaozhi")
            await self._async_abort("pipeline timeout")
            return
        except asyncio.CancelledError:
            self.runtime.cache.fail(pipeline, "Pipeline collection cancelled")
            raise

        if request.failed:
            self.runtime.cache.fail(
                pipeline, request.error or "Xiaozhi pipeline failed"
            )
            return

        response_text = request.response_text
        if not response_text:
            _LOGGER.warning("Xiaozhi produced audio but no response text")
            self.runtime.cache.fail(pipeline, "Xiaozhi returned no text")
            return

        self.runtime.cache.complete(
            pipeline,
            response_text,
            list(request.audio_frames),
        )
        _LOGGER.debug(
            "Pipeline complete: stt=%r response=%r audio_frames=%d",
            pipeline.stt_text,
            response_text[:80],
            len(request.audio_frames),
        )
