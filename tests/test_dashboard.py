"""Tests for the auto-created Lovelace dashboard config."""

from __future__ import annotations

from custom_components.xiaozhi_cloud.dashboard import (
    _dashboard_needs_layout_update,
    build_dashboard_config,
)


def _entity_ids() -> dict[str, str]:
    return {
        "conversation": "conversation.dkora_assistant",
        "stt": "stt.dkora_assistant_speech_to_text",
        "tts": "tts.dkora_assistant_text_to_speech",
        "switch": "switch.dkora_assistant_text_bridge",
        "skill_home": "switch.dkora_assistant_skill_smart_home",
        "skill_camera": "switch.dkora_assistant_skill_camera",
        "skill_media": "switch.dkora_assistant_skill_media",
        "skill_climate": "switch.dkora_assistant_skill_climate",
        "skill_weather": "switch.dkora_assistant_skill_weather",
        "skill_lunar": "switch.dkora_assistant_skill_lunar_calendar",
        "skill_automations": "switch.dkora_assistant_skill_automations",
        "skill_timers": "switch.dkora_assistant_skill_timers",
        "skill_notify": "switch.dkora_assistant_skill_notify",
        "skill_system": "switch.dkora_assistant_skill_system",
        "skill_status": "switch.dkora_assistant_skill_home_status",
        "button": "button.dkora_assistant_reconnect",
        "sensor": "sensor.dkora_assistant_connection",
    }


def test_dashboard_config_structure() -> None:
    """Focused layout: chat hero, control entities, Skills & MCP toggles."""
    config = build_dashboard_config(_entity_ids())
    view = config["views"][0]
    card_types = [card["type"] for card in view["cards"]]

    assert card_types[0] == "heading"
    assert "voice-chat-card" in card_types
    # The old quick-command grid and camera card are gone by design.
    assert "grid" not in card_types
    assert "picture-glance" not in card_types

    entities_cards = [c for c in view["cards"] if c["type"] == "entities"]
    assert len(entities_cards) == 2
    all_entities = {
        entry["entity"] for card in entities_cards for entry in card["entities"]
    }
    assert "switch.dkora_assistant_skill_smart_home" in all_entities
    assert "switch.dkora_assistant_skill_camera" in all_entities
    assert "switch.dkora_assistant_skill_media" in all_entities
    assert "switch.dkora_assistant_skill_climate" in all_entities
    assert "switch.dkora_assistant_skill_weather" in all_entities
    assert "switch.dkora_assistant_skill_lunar_calendar" in all_entities
    assert "switch.dkora_assistant_skill_automations" in all_entities
    assert "switch.dkora_assistant_skill_timers" in all_entities
    assert "switch.dkora_assistant_skill_notify" in all_entities
    assert "switch.dkora_assistant_skill_system" in all_entities
    assert "switch.dkora_assistant_skill_home_status" in all_entities
    assert "switch.dkora_assistant_text_bridge" in all_entities
    assert "button.dkora_assistant_reconnect" in all_entities
    assert "sensor.dkora_assistant_connection" in all_entities


def test_dashboard_ignores_camera_argument() -> None:
    """Passing a camera entity no longer adds a picture card."""
    config = build_dashboard_config(
        _entity_ids(), camera_entity_id="camera.phong_khach"
    )
    card_types = [card["type"] for card in config["views"][0]["cards"]]
    assert "picture-glance" not in card_types


def test_old_layout_is_detected_for_migration() -> None:
    """Configs with grid/picture cards are flagged for layout update."""
    old_config = {
        "views": [
            {
                "cards": [
                    {"type": "grid", "cards": [{"type": "button"}]},
                    {"type": "picture-glance", "entities": ["camera.x"]},
                ]
            }
        ]
    }
    assert _dashboard_needs_layout_update(old_config) is True

    new_config = build_dashboard_config(_entity_ids())
    assert _dashboard_needs_layout_update(new_config) is False
