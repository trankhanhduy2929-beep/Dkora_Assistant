"""Tests for the Dkora Assistant custom panel registration config."""

from __future__ import annotations

from custom_components.xiaozhi_cloud import panel


def _entity_ids() -> dict[str, str]:
    return {
        "conversation": "conversation.dkora_assistant",
        "stt": "stt.dkora_assistant_speech_to_text",
        "tts": "tts.dkora_assistant_text_to_speech",
        "sensor": "sensor.dkora_assistant_connection",
        "switch": "switch.dkora_assistant_text_bridge",
        "button": "button.dkora_assistant_reconnect",
        "skill_home": "switch.dkora_assistant_skill_smart_home",
        "skill_camera": "switch.dkora_assistant_skill_camera",
        "skill_media": "switch.dkora_assistant_skill_media",
        "skill_climate": "switch.dkora_assistant_skill_climate",
        "skill_automations": "switch.dkora_assistant_skill_automations",
        "skill_timers": "switch.dkora_assistant_skill_timers",
        "skill_notify": "switch.dkora_assistant_skill_notify",
        "skill_system": "switch.dkora_assistant_skill_system",
        "skill_status": "switch.dkora_assistant_skill_home_status",
        "skill_weather": "switch.dkora_assistant_skill_weather",
        "skill_lunar": "switch.dkora_assistant_skill_lunar_calendar",
    }


def test_build_panel_config(monkeypatch) -> None:
    """The panel config carries entity IDs and all skill switches."""

    class FakeStates:
        def async_all(self):
            return []

    monkeypatch.setattr(
        "custom_components.xiaozhi_cloud.dashboard._resolve_entity_ids",
        lambda hass, entry_id: _entity_ids(),
    )
    config = panel.build_panel_config(
        type("Hass", (), {"states": FakeStates()})(), "entry", "vi"
    )
    assert config["agent_id"] == "conversation.dkora_assistant"
    assert config["sensor_id"] == "sensor.dkora_assistant_connection"
    assert config["text_bridge_id"] == "switch.dkora_assistant_text_bridge"
    assert config["language"] == "vi"
    assert config["entry_id"] == "entry"
    assert config["media_players"] == []
    assert len(config["skills"]) == 11
    assert all(skill["entity_id"].startswith("switch.") for skill in config["skills"])


def test_panel_assets_exist() -> None:
    """The custom panel JS is shipped with the integration."""
    js_file = panel.FRONTEND_DIR / "dkora-panel.js"
    assert js_file.is_file()
    content = js_file.read_text()
    assert 'customElements.define("dkora-assistant-panel"' in content
    assert "dkora-assistant-panel" in panel.PANEL_ELEMENT


def test_skill_keys_unique() -> None:
    """Each skill has a unique key."""
    keys = [skill["key"] for skill in panel.SKILLS]
    assert len(keys) == len(set(keys)) == 11


def test_panel_has_dkore_ecosystem_footer() -> None:
    """The panel ends with a safe link to the DKore ecosystem."""
    content = (panel.FRONTEND_DIR / "dkora-panel.js").read_text()
    assert "https://dkore.vndns.io.vn/" in content
    assert 'target="_blank"' in content
    assert 'rel="noopener noreferrer"' in content
    assert "Hệ sinh thái DKore" in content
    assert "prefers-reduced-motion" in content
    assert "eco-orbit" in content
