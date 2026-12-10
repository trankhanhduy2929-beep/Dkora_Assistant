"""Conversation agent for the Xiaozhi cloud pipeline."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import uuid
from typing import Literal

from homeassistant.components.conversation import (
    AssistantContent,
    ChatLog,
    ConversationEntity,
    ConversationEntityFeature,
    ConversationInput,
    ConversationResult,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import intent
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .audio import AudioError, decode_audio_to_pcm16, pcm_to_opus_frames
from .const import STT_TIMEOUT, VOICE_ONLY_ERROR
from .entity import XiaozhiBaseEntity, connection_signal
from .exceptions import XiaozhiConnectionError, XiaozhiError, XiaozhiRequestError
from .models import RequestMode, XiaozhiRequest
from .runtime import XiaozhiRuntime

_LOGGER = logging.getLogger(__name__)

_TIMEOUT_TEXT = "Xiaozhi did not send an answer in time. Please try again."
_ERROR_TEXT = "Xiaozhi could not answer that request. Please try again."
_RECONNECT_TEXT = (
    "Xiaozhi is reconnecting to the cloud. Please try again in a few seconds."
)
_VOICE_ONLY_TEXT = (
    "Xiaozhi Cloud chỉ hỗ trợ lệnh thoại cho câu dài và điều khiển thiết bị. "
    "Anh bấm nút micro và nói lệnh, ví dụ “bật đèn phòng khách”."
)
_NO_TEXT_TTS_TEXT = (
    "Chưa có TTS engine phụ để đọc câu gõ tay. Vào Settings → Devices & "
    "services → Xiaozhi Cloud → Configure và chọn một TTS engine như "
    "Google Translate hoặc Piper, hoặc bấm micro để nói trực tiếp."
)
_MAX_TEXT_CHARS = 40
_TEXT_TTS_CHUNK_CHARS = 180


def _split_text(text: str, max_chars: int = _TEXT_TTS_CHUNK_CHARS) -> list[str]:
    """Split text into chunks the TTS engine can handle.

    Google Translate TTS rejects very long requests, so split on sentence
    punctuation and hard-wrap any remaining long segment.
    """
    text = " ".join(text.split())
    if not text:
        return []

    parts = re.split(r"(?<=[.!?;:])\s+", text)
    chunks: list[str] = []
    current = ""
    for part in parts:
        if not part:
            continue
        if len(current) + len(part) + 1 <= max_chars:
            current = f"{current} {part}".strip()
            continue
        if current:
            chunks.append(current)
        while len(part) > max_chars:
            chunks.append(part[:max_chars])
            part = part[max_chars:]
        current = part
    if current:
        chunks.append(current)
    return chunks


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the Xiaozhi conversation agent."""
    runtime: XiaozhiRuntime = entry.runtime_data
    async_add_entities([XiaozhiConversationEntity(runtime)])


class XiaozhiConversationEntity(XiaozhiBaseEntity, ConversationEntity):
    """Use Xiaozhi's LLM as a Home Assistant conversation agent."""

    _attr_name = None
    # Without CONTROL the Assist UI warns "This assistant cannot control
    # your home" and treats the agent as chat-only.
    _attr_supported_features = ConversationEntityFeature.CONTROL

    def __init__(self, runtime: XiaozhiRuntime) -> None:
        super().__init__(runtime)
        self._attr_unique_id = f"{runtime.entry.entry_id}_conversation"

    @property
    def supported_languages(self) -> Literal["*"]:
        """Return all languages; the cloud agent handles the language."""
        return "*"

    async def _async_handle_message(
        self,
        user_input: ConversationInput,
        chat_log: ChatLog,
    ) -> ConversationResult:
        """Handle one text or voice turn."""
        pipeline = self.runtime.cache.find_for_conversation(user_input.text)

        if pipeline is not None:
            _LOGGER.debug(
                "Using voice pipeline for %r (stt=%r, ready=%s)",
                user_input.text,
                pipeline.stt_text,
                pipeline.ready.is_set(),
            )
            self.runtime.cache.mark_conversation_used(pipeline)
            response_text = await self._async_wait_for_pipeline(pipeline)
        else:
            _LOGGER.debug(
                "No voice pipeline found for %r; running a text turn",
                user_input.text,
            )
            response_text = await self._async_run_text_turn(user_input)

        chat_log.async_add_assistant_content_without_tools(
            AssistantContent(
                agent_id=user_input.agent_id,
                content=response_text,
            )
        )

        response = intent.IntentResponse(language=user_input.language)
        response.async_set_speech(response_text)
        return ConversationResult(
            response=response,
            conversation_id=chat_log.conversation_id,
        )

    async def _async_wait_for_pipeline(self, pipeline) -> str:
        """Wait for the background collector that belongs to the STT turn."""
        try:
            async with asyncio.timeout(self.runtime.config.pipeline_timeout + 5):
                await pipeline.ready.wait()
        except TimeoutError:
            _LOGGER.warning(
                "Conversation timed out waiting for Xiaozhi: %s",
                pipeline.stt_text,
            )
            return _TIMEOUT_TEXT

        if pipeline.failed:
            _LOGGER.warning(
                "Xiaozhi pipeline failed for %r: %s",
                pipeline.stt_text,
                pipeline.error,
            )
            return _ERROR_TEXT

        if not pipeline.response_text:
            _LOGGER.warning("Xiaozhi returned no text for %r", pipeline.stt_text)
            return _ERROR_TEXT

        return pipeline.response_text

    async def _async_run_text_turn(self, user_input: ConversationInput) -> str:
        """Handle a typed Assist message without a preceding STT turn.

        The official cloud rejects long text in listen/detect, so first try
        to speak the text with a secondary TTS engine and send it through the
        normal voice pipeline. Fall back to the short cloud text mode when no
        bridge is available.
        """
        bridged = await self._async_voice_text_turn(user_input)
        if bridged:
            return bridged

        if len(user_input.text) > _MAX_TEXT_CHARS:
            # The official cloud rejects long text in listen/detect; fail
            # fast with a clear instruction instead of waiting for a timeout.
            _LOGGER.info(
                "Typed text is too long for the Xiaozhi cloud (%d chars)",
                len(user_input.text),
            )
            if not getattr(self.runtime, "text_tts_engine", None):
                return _NO_TEXT_TTS_TEXT
            return _VOICE_ONLY_TEXT

        try:
            response_text, audio_frames = await self.runtime.client.async_send_text(
                user_input.text,
                language=user_input.language,
            )
        except TimeoutError:
            _LOGGER.warning("Xiaozhi text request timed out")
            return _TIMEOUT_TEXT
        except XiaozhiConnectionError as err:
            _LOGGER.info("Xiaozhi text request while reconnecting: %s", err)
            return _RECONNECT_TEXT
        except XiaozhiRequestError as err:
            if VOICE_ONLY_ERROR in str(err):
                _LOGGER.info("Cloud rejected typed text; voice is required")
                return _VOICE_ONLY_TEXT
            _LOGGER.warning("Xiaozhi text request failed: %s", err)
            return _ERROR_TEXT
        except XiaozhiError as err:
            _LOGGER.warning("Xiaozhi text request failed: %s", err)
            return _ERROR_TEXT
        except Exception:
            _LOGGER.exception("Unexpected error in Xiaozhi text request")
            return _ERROR_TEXT

        # Cache the audio so the TTS stage can serve it even for typed chats.
        result = self.runtime.cache.register(
            request_id=uuid.uuid4().hex,
            stt_text=user_input.text,
        )
        self.runtime.cache.complete(result, response_text, audio_frames)
        self.runtime.cache.mark_conversation_used(result)
        return response_text

    # ------------------------------------------------------------------
    # Typed text -> voice bridge
    # ------------------------------------------------------------------
    async def _async_voice_text_turn(self, user_input: ConversationInput) -> str | None:
        """Speak typed text locally, then run it through the Xiaozhi voice path."""
        if not getattr(self.runtime, "text_bridge_enabled", True):
            _LOGGER.debug("Typed-text voice bridge is disabled by the switch")
            return None
        engine = getattr(self.runtime, "text_tts_engine", None)
        if not engine:
            # TTS entities from other integrations may load after this one.
            from .text_bridge import resolve_text_tts_engine

            engine = resolve_text_tts_engine(self.hass, None)
            if engine:
                self.runtime.text_tts_engine = engine
                _LOGGER.info("Auto-detected text TTS engine: %s", engine)
                async_dispatcher_send(
                    self.hass,
                    connection_signal(self.runtime.entry.entry_id),
                )
        if not engine:
            _LOGGER.debug("No secondary TTS engine configured for text chat")
            return None
        if not getattr(self.runtime, "ffmpeg_available", False):
            _LOGGER.warning("FFmpeg unavailable; cannot bridge typed text to voice")
            return None

        pcm = await self._async_synthesize_text(user_input.text, user_input.language)
        if not pcm:
            return None

        request = XiaozhiRequest(
            mode=RequestMode.VOICE,
            language=user_input.language,
        )
        try:
            await self.runtime.client.async_start_voice(
                request, language=user_input.language
            )

            async def pcm_stream():
                for offset in range(0, len(pcm), 3200):
                    yield pcm[offset : offset + 3200]
                    await asyncio.sleep(0)

            async for opus_frame in pcm_to_opus_frames(
                pcm_stream(),
                ffmpeg_path=self.runtime.config.ffmpeg_path,
            ):
                await self.runtime.client.async_send_audio(opus_frame)
            await self.runtime.client.async_stop_voice()

            async with asyncio.timeout(STT_TIMEOUT):
                await request.stt_event.wait()
            async with asyncio.timeout(self.runtime.config.pipeline_timeout):
                await request.tts_done.wait()
        except (TimeoutError, XiaozhiError, OSError, AudioError) as err:
            _LOGGER.warning("Typed-text voice bridge failed: %s", err)
            with contextlib.suppress(Exception):
                await self.runtime.client.async_abort("text bridge failed")
            return None

        if request.failed or not request.response_text:
            _LOGGER.warning(
                "Typed-text voice bridge returned no answer: %s", request.error
            )
            return None

        transcript = request.stt_text or user_input.text
        pipeline = self.runtime.cache.register(request.request_id, transcript)
        self.runtime.cache.complete(
            pipeline,
            request.response_text,
            list(request.audio_frames),
        )
        self.runtime.cache.mark_conversation_used(pipeline)
        _LOGGER.debug(
            "Typed-text bridge complete: heard=%r answer=%r",
            transcript,
            request.response_text[:80],
        )
        return request.response_text

    async def _async_synthesize_text(self, text: str, language: str) -> bytes | None:
        """Synthesize text with the configured HA TTS engine as 16 kHz PCM."""
        engine = getattr(self.runtime, "text_tts_engine", None)
        if not engine:
            return None

        chunks = _split_text(text)
        if not chunks:
            return None

        pcm_parts: list[bytes] = []
        for chunk in chunks:
            audio = await self._async_tts_chunk(engine, chunk, language)
            if audio is None:
                return None
            audio_bytes, extension = audio
            pcm = await decode_audio_to_pcm16(
                audio_bytes,
                extension,
                ffmpeg_path=self.runtime.config.ffmpeg_path,
            )
            if not pcm:
                return None
            pcm_parts.append(pcm)

        return b"".join(pcm_parts)

    async def _async_tts_chunk(
        self,
        engine: str,
        text: str,
        language: str,
    ) -> tuple[bytes, str] | None:
        """Render one chunk with the HA TTS engine, trying language variants."""
        base_language = (language or "vi").split("-")[0]
        languages: list[str] = []
        for candidate in (base_language, language or "vi", "vi"):
            if candidate and candidate not in languages:
                languages.append(candidate)

        from homeassistant.components import tts as tts_component

        last_error: Exception | None = None
        for candidate in languages:
            stream = None
            try:
                stream = tts_component.async_create_stream(
                    self.hass,
                    engine=engine,
                    language=candidate,
                    options={},
                )
                stream.async_set_message(text)
                audio = b"".join([part async for part in stream.async_stream_result()])
                extension = stream.extension
                if audio:
                    return audio, extension
            except Exception as err:
                last_error = err
            finally:
                if stream is not None:
                    with contextlib.suppress(Exception):
                        stream.delete()

        _LOGGER.warning(
            "TTS engine %s failed for %r: %s",
            engine,
            text[:60],
            last_error,
        )
        return None
