"""Tests for the conversation entity declaration."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

# The HA conversation component needs these optional runtime libraries;
# skip cleanly on minimal test environments that do not ship them.
pytest.importorskip("hassil")
pytest.importorskip("gazetteer_matcher")

from homeassistant.components.conversation import (
    ConversationEntityFeature,
    ConversationInput,
)
from homeassistant.core import Context

from custom_components.xiaozhi_cloud.conversation import (
    XiaozhiConversationEntity,
    _split_text,
)


def test_advertises_control_feature() -> None:
    """Assist must see this agent as able to control the home.

    Without the CONTROL feature the Assist UI shows "This assistant cannot
    control your home" even when the pipeline is configured correctly.

    HA turns ``_attr_*`` class attributes into descriptors, so the value is
    read through an instance rather than the class.
    """
    entity = object.__new__(XiaozhiConversationEntity)
    assert entity.supported_features & ConversationEntityFeature.CONTROL


def test_split_text_for_tts_engine() -> None:
    """Long text is split into TTS-sized chunks without losing content."""
    text = "Câu một. " + ("Câu hai rất dài " * 30) + "Hết."
    chunks = _split_text(text, max_chars=60)
    assert chunks
    assert all(len(chunk) <= 60 for chunk in chunks)
    assert "".join(chunks).replace(" ", "") == text.replace(" ", "")


async def test_long_typed_text_returns_voice_hint() -> None:
    """Long typed text fails fast with a voice-only hint, no cloud call."""

    class ExplodingClient:
        async def async_send_text(self, *args, **kwargs):
            raise AssertionError("cloud must not be called for long typed text")

    entity = object.__new__(XiaozhiConversationEntity)
    entity.runtime = SimpleNamespace(client=ExplodingClient())

    user_input = ConversationInput(
        text="x" * 100,
        context=Context(),
        conversation_id=None,
        device_id=None,
        satellite_id=None,
        language="vi",
        agent_id="conversation.xiaozhi_cloud",
    )
    response = await entity._async_run_text_turn(user_input)
    assert "micro" in response
