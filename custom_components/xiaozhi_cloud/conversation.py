"""Conversation agent for the Xiaozhi cloud pipeline."""

from __future__ import annotations

import asyncio
import logging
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
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import VOICE_ONLY_ERROR
from .entity import XiaozhiBaseEntity
from .exceptions import XiaozhiConnectionError, XiaozhiError, XiaozhiRequestError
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
_MAX_TEXT_CHARS = 40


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
        """Handle a typed Assist message without a preceding STT turn."""
        if len(user_input.text) > _MAX_TEXT_CHARS:
            # The official cloud rejects long text in listen/detect; fail
            # fast with a clear instruction instead of waiting for a timeout.
            _LOGGER.info(
                "Typed text is too long for the Xiaozhi cloud (%d chars)",
                len(user_input.text),
            )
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
