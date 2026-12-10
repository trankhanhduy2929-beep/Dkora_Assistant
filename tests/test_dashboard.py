"""Tests for the auto-created Lovelace dashboard config."""

from __future__ import annotations

from custom_components.xiaozhi_cloud.dashboard import build_dashboard_config


def _entity_ids() -> dict[str, str]:
    return {
        "conversation": "conversation.dkora_assistant",
        "stt": "stt.dkora_assistant_speech_to_text",
        "tts": "tts.dkora_assistant_text_to_speech",
        "switch": "switch.dkora_assistant_text_bridge",
        "button": "button.dkora_assistant_reconnect",
        "sensor": "sensor.dkora_assistant_connection",
    }


def test_dashboard_config_structure() -> None:
    """The dashboard has chat, status, quick commands, and guidance cards."""
    config = build_dashboard_config(
        _entity_ids(), camera_entity_id="camera.phong_khach"
    )
    view = config["views"][0]
    card_types = [card["type"] for card in view["cards"]]

    assert "voice-chat-card" in card_types
    assert "entities" in card_types
    assert "grid" in card_types
    assert "picture-glance" in card_types

    entities_card = next(c for c in view["cards"] if c["type"] == "entities")
    entity_ids = {entry["entity"] for entry in entities_card["entities"]}
    assert "switch.dkora_assistant_text_bridge" in entity_ids
    assert "sensor.dkora_assistant_connection" in entity_ids

    grid = next(c for c in view["cards"] if c["type"] == "grid")
    actions = [card["tap_action"] for card in grid["cards"]]
    services = {
        (a.get("service"), a.get("data", {}).get("agent_id"))
        for a in actions
        if a["action"] == "call-service" and "data" in a
    }
    assert ("conversation.process", "conversation.dkora_assistant") in services


def test_dashboard_without_camera_omits_picture() -> None:
    """No camera entity means no picture-glance card."""
    config = build_dashboard_config(_entity_ids())
    card_types = [card["type"] for card in config["views"][0]["cards"]]
    assert "picture-glance" not in card_types
