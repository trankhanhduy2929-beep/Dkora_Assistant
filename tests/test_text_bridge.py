"""Tests for lazy text TTS engine resolution."""

from __future__ import annotations

from types import SimpleNamespace

from custom_components.xiaozhi_cloud import text_bridge


class FakeStates:
    """Minimal state machine with TTS entities."""

    def __init__(self, entity_ids: list[str]) -> None:
        self._states = [
            SimpleNamespace(entity_id=entity_id, state="idle")
            for entity_id in entity_ids
        ]

    def async_all(self):
        return self._states


class FakeRegistry:
    """Registry where the Xiaozhi TTS entity belongs to this integration."""

    def async_get(self, entity_id: str):
        if entity_id == "tts.xiaozhi_cloud_text_to_speech":
            return SimpleNamespace(platform="xiaozhi_cloud")
        return None


def _patch_registry(monkeypatch) -> None:
    monkeypatch.setattr(
        "homeassistant.helpers.entity_registry.async_get",
        lambda hass: FakeRegistry(),
    )


def test_prefers_google_vietnamese(monkeypatch) -> None:
    """Google Vietnamese is preferred over other engines."""
    _patch_registry(monkeypatch)
    hass = SimpleNamespace(
        states=FakeStates(
            [
                "tts.xiaozhi_cloud_text_to_speech",
                "tts.edge_tts",
                "tts.google_vi_com",
            ]
        )
    )
    assert text_bridge.resolve_text_tts_engine(hass, None) == "tts.google_vi_com"


def test_configured_engine_wins(monkeypatch) -> None:
    """An explicitly configured engine wins when available."""
    _patch_registry(monkeypatch)
    hass = SimpleNamespace(
        states=FakeStates(["tts.google_vi_com", "tts.wyoming_vietnamese"])
    )
    assert (
        text_bridge.resolve_text_tts_engine(hass, "tts.wyoming_vietnamese")
        == "tts.wyoming_vietnamese"
    )


def test_ignores_own_tts_entity(monkeypatch) -> None:
    """Our own TTS entity is never used as the input bridge."""
    _patch_registry(monkeypatch)
    hass = SimpleNamespace(
        states=FakeStates(["tts.xiaozhi_cloud_text_to_speech", "tts.edge_tts"])
    )
    assert text_bridge.resolve_text_tts_engine(hass, None) == "tts.edge_tts"
