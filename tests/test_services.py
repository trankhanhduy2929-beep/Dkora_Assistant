"""Tests for the announcement service helpers."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from homeassistant.exceptions import ServiceValidationError

from custom_components.xiaozhi_cloud import services
from custom_components.xiaozhi_cloud.services import (
    async_announce,
    build_announce_prompt,
    extract_speech,
)


def test_build_announce_prompt() -> None:
    """The prompt asks the agent to read the message verbatim."""
    prompt = build_announce_prompt("  Cửa đã mở  ")
    assert "Cửa đã mở" in prompt
    assert "nguyên văn" in prompt
    assert "không thêm bớt" in prompt


def test_extract_speech_from_nested_response() -> None:
    """Speech is extracted from the conversation service response shapes."""
    assert (
        extract_speech(
            {"response": {"response": {"speech": {"plain": {"speech": "Xin chào"}}}}}
        )
        == "Xin chào"
    )
    assert extract_speech({"response": {"speech": {"plain": {"speech": "OK"}}}}) == "OK"
    assert extract_speech({"response": "Đã xong"}) == "Đã xong"
    assert extract_speech({}) is None


class FakeServices:
    """Records service calls and returns a fake conversation response."""

    def __init__(self) -> None:
        self.calls: list[dict] = []

    async def async_call(
        self,
        domain,
        service,
        service_data=None,
        target=None,
        blocking=False,
        return_response=False,
    ):
        self.calls.append(
            {
                "domain": domain,
                "service": service,
                "data": service_data or {},
                "target": target or {},
                "return_response": return_response,
            }
        )
        if domain == "conversation" and service == "process" and return_response:
            return {"response": {"speech": {"plain": {"speech": "Cửa đã mở"}}}}
        return None


class FakeStates:
    def get(self, entity_id):
        if entity_id == "media_player.living_room":
            return SimpleNamespace(state="idle")
        return None


async def test_announce_calls_conversation_and_tts(monkeypatch) -> None:
    """The announcement service speaks through Xiaozhi then TTS on the player."""
    fake_services = FakeServices()
    runtime = SimpleNamespace(
        entry=SimpleNamespace(entry_id="entry-1"),
        config=SimpleNamespace(language="vi"),
    )
    hass = SimpleNamespace(
        services=fake_services,
        states=FakeStates(),
        data={"xiaozhi_cloud": {"entry-1": runtime}},
    )
    monkeypatch.setattr(
        services,
        "_resolve_entity_ids",
        lambda hass, entry_id: {
            "conversation": "conversation.dkora_assistant",
            "tts": "tts.dkora_assistant_text_to_speech",
        },
    )

    call = SimpleNamespace(
        hass=hass,
        data={
            "message": "Cửa đã mở",
            "media_player": "media_player.living_room",
            "entry_id": "entry-1",
        },
    )
    await async_announce(call)

    assert len(fake_services.calls) == 2
    conversation_call, tts_call = fake_services.calls
    assert conversation_call["domain"] == "conversation"
    assert conversation_call["data"]["agent_id"] == "conversation.dkora_assistant"
    assert "Cửa đã mở" in conversation_call["data"]["text"]
    assert tts_call["domain"] == "tts"
    assert tts_call["service"] == "speak"
    assert tts_call["data"]["message"] == "Cửa đã mở"
    assert tts_call["data"]["media_player_entity_id"] == "media_player.living_room"
    assert tts_call["target"] == {"entity_id": "tts.dkora_assistant_text_to_speech"}


async def test_announce_rejects_unknown_player() -> None:
    """An unknown media player raises a validation error before cloud calls."""
    runtime = SimpleNamespace(
        entry=SimpleNamespace(entry_id="entry-1"),
        config=SimpleNamespace(language="vi"),
    )
    hass = SimpleNamespace(
        services=FakeServices(),
        states=FakeStates(),
        data={"xiaozhi_cloud": {"entry-1": runtime}},
    )
    call = SimpleNamespace(
        hass=hass,
        data={
            "message": "Thử",
            "media_player": "media_player.missing",
            "entry_id": "entry-1",
        },
    )
    with pytest.raises(ServiceValidationError):
        await async_announce(call)


class FakeServiceRegistry:
    """Minimal service registry for registration tests."""

    def __init__(self) -> None:
        self.registered: dict[tuple[str, str], object] = {}

    def has_service(self, domain: str, service: str) -> bool:
        return (domain, service) in self.registered

    def async_register(self, domain, service, handler, schema=None) -> None:
        self.registered[(domain, service)] = handler

    def async_remove(self, domain: str, service: str) -> None:
        self.registered.pop((domain, service), None)


def test_service_is_registered_under_brand_and_legacy_domains() -> None:
    """Both dkora_assistant.announce and xiaozhi_cloud.announce exist."""
    registry = FakeServiceRegistry()
    hass = SimpleNamespace(services=registry)
    services.async_setup_services(hass)
    assert ("dkora_assistant", "announce") in registry.registered
    assert ("xiaozhi_cloud", "announce") in registry.registered
    services.async_remove_services(hass)
    assert registry.registered == {}
