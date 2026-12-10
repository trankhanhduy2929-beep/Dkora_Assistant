"""Register the Dkora Assistant custom frontend panel.

A custom panel is intentionally used instead of a Lovelace dashboard: it is
a complete, modern UI that users cannot enter Lovelace edit mode on. The old
auto-created Lovelace dashboard (if present) is backed up and replaced.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from homeassistant.components import frontend, panel_custom
from homeassistant.components.http import StaticPathConfig
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
from homeassistant.core import HomeAssistant, callback

from .const import NAME, VERSION

_LOGGER = logging.getLogger(__name__)

PANEL_URL_PATH = "dkora-assistant"
PANEL_ELEMENT = "dkora-assistant-panel"
STATIC_URL_PATH = "/dkora_assistant_static"
FRONTEND_DIR = Path(__file__).parent / "frontend"
PANEL_ICON = "mdi:robot-happy-outline"

_STATIC_REGISTERED = False

SKILLS: list[dict[str, str]] = [
    {
        "key": "home",
        "name": "Smart Home",
        "icon": "mdi:home-automation",
        "description": "Bật/tắt theo tên, độ sáng, trạng thái thiết bị",
    },
    {
        "key": "camera",
        "name": "Camera",
        "icon": "mdi:cctv",
        "description": "Xem và mô tả hình ảnh camera",
    },
    {
        "key": "media",
        "name": "Media",
        "icon": "mdi:speaker",
        "description": "Phát nhạc, âm lượng, chuyển bài",
    },
    {
        "key": "climate",
        "name": "Climate",
        "icon": "mdi:thermostat",
        "description": "Nhiệt độ và chế độ máy lạnh",
    },
    {
        "key": "automations",
        "name": "Automations",
        "icon": "mdi:script-text",
        "description": "Scene, script, tự động hoá",
    },
    {
        "key": "timers",
        "name": "Timers",
        "icon": "mdi:timer-outline",
        "description": "Hẹn giờ, tạm dừng, huỷ",
    },
    {
        "key": "notify",
        "name": "Notify",
        "icon": "mdi:bell-outline",
        "description": "Gửi thông báo vào HA",
    },
    {
        "key": "system",
        "name": "System",
        "icon": "mdi:cog-outline",
        "description": "Thông tin hệ thống HA",
    },
    {
        "key": "status",
        "name": "Home Status",
        "icon": "mdi:home-account",
        "description": "Tổng quan đèn, khoá, người",
    },
    {
        "key": "weather",
        "name": "Weather",
        "icon": "mdi:weather-partly-cloudy",
        "description": "Thời tiết hiện tại và dự báo",
    },
    {
        "key": "lunar",
        "name": "Lunar Calendar",
        "icon": "mdi:calendar-moon",
        "description": "Âm lịch, can chi, đổi ngày",
    },
]


def build_panel_config(
    hass: HomeAssistant,
    entry_id: str,
    language: str,
) -> dict[str, Any]:
    """Build the configuration passed to the custom panel."""
    from .dashboard import _resolve_entity_ids

    entity_ids = _resolve_entity_ids(hass, entry_id)
    skills = [
        {
            **skill,
            "entity_id": entity_ids.get(
                f"skill_{skill['key']}",
                f"switch.dkora_assistant_skill_{skill['key']}",
            ),
        }
        for skill in SKILLS
    ]
    media_players = [
        {
            "entity_id": state.entity_id,
            "name": str(state.attributes.get("friendly_name") or state.entity_id),
        }
        for state in hass.states.async_all()
        if state.entity_id.startswith("media_player.")
        and state.state not in ("unavailable", "unknown")
    ]

    return {
        "title": NAME,
        "version": VERSION,
        "language": language,
        "entry_id": entry_id,
        "media_players": media_players,
        "agent_id": entity_ids.get("conversation", "conversation.dkora_assistant"),
        "stt_id": entity_ids.get("stt", "stt.dkora_assistant_speech_to_text"),
        "tts_id": entity_ids.get("tts", "tts.dkora_assistant_text_to_speech"),
        "sensor_id": entity_ids.get("sensor", "sensor.dkora_assistant_connection"),
        "text_bridge_id": entity_ids.get(
            "switch", "switch.dkora_assistant_text_bridge"
        ),
        "reconnect_id": entity_ids.get("button", "button.dkora_assistant_reconnect"),
        "skills": skills,
    }


async def _async_register_static(hass: HomeAssistant) -> None:
    """Serve the panel JS from the integration directory."""
    global _STATIC_REGISTERED
    if _STATIC_REGISTERED:
        return
    if hass.http is None:
        return
    try:
        await hass.http.async_register_static_paths(
            [
                StaticPathConfig(
                    STATIC_URL_PATH,
                    str(FRONTEND_DIR),
                    False,
                )
            ]
        )
    except (RuntimeError, ValueError):
        _LOGGER.debug("Dkora static path already registered")
    _STATIC_REGISTERED = True


def _write_json(path: str, data: Any) -> None:
    """Write a JSON backup in the executor."""
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2))


async def _async_remove_legacy_dashboard(hass: HomeAssistant) -> None:
    """Back up and remove the old auto-created Lovelace dashboard.

    The custom panel uses the same sidebar URL path. The old dashboard was
    generated by this integration; back it up before replacing it so a user
    who customised it can recover the YAML.
    """
    try:
        from homeassistant.components.lovelace import dashboard as ll_dashboard
        from homeassistant.components.lovelace.const import LOVELACE_DATA
    except Exception:
        return

    lovelace_data = hass.data.get(LOVELACE_DATA)
    if lovelace_data is None:
        return

    store = lovelace_data.dashboards.get(PANEL_URL_PATH)
    if store is None:
        return

    try:
        old_config = await store.async_load(False)
        if old_config:
            backup_path = hass.config.path("dkora_dashboard_backup.json")
            await hass.async_add_executor_job(_write_json, backup_path, old_config)
            _LOGGER.info("Backed up old Dkora dashboard to %s", backup_path)
    except Exception:
        _LOGGER.debug("Could not back up the old Dkora dashboard", exc_info=True)

    try:
        collection = ll_dashboard.DashboardsCollection(hass)
        await collection.async_load()
        item = next(
            (
                item
                for item in collection.async_items()
                if item.get("url_path") == PANEL_URL_PATH
            ),
            None,
        )
        if item is not None:
            # The collection listener removes the panel and deletes storage.
            await collection.async_delete_item(item["id"])
        else:
            await store.async_delete()
            lovelace_data.dashboards.pop(PANEL_URL_PATH, None)
            frontend.async_remove_panel(hass, PANEL_URL_PATH, warn_if_unknown=False)
        _LOGGER.info("Removed legacy Dkora Lovelace dashboard")
    except Exception:
        _LOGGER.warning(
            "Could not remove the legacy Dkora Lovelace dashboard",
            exc_info=True,
        )


async def async_register_dkora_panel(
    hass: HomeAssistant,
    entry_id: str,
    language: str,
) -> None:
    """Register the custom panel and its static assets."""
    if "frontend" not in hass.config.components:
        if hass.is_running:
            _LOGGER.debug("Frontend is not loaded; skipping the Dkora custom panel")
            return

        @callback
        def _retry_after_start(_event: object) -> None:
            hass.async_create_background_task(
                async_register_dkora_panel(hass, entry_id, language),
                "dkora_assistant register panel",
            )

        hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STARTED, _retry_after_start)
        _LOGGER.debug("Waiting for Home Assistant start to register the Dkora panel")
        return

    try:
        await _async_register_static(hass)
        await _async_remove_legacy_dashboard(hass)

        if frontend.async_panel_exists(hass, PANEL_URL_PATH):
            frontend.async_remove_panel(hass, PANEL_URL_PATH, warn_if_unknown=False)

        await panel_custom.async_register_panel(
            hass,
            frontend_url_path=PANEL_URL_PATH,
            webcomponent_name=PANEL_ELEMENT,
            sidebar_title=NAME,
            sidebar_icon=PANEL_ICON,
            module_url=f"{STATIC_URL_PATH}/dkora-panel.js?v={VERSION}",
            config=build_panel_config(hass, entry_id, language),
            embed_iframe=False,
            trust_external=False,
            require_admin=False,
            handle_safe_area=True,
        )
        _LOGGER.info("Registered %s custom panel at /%s", NAME, PANEL_URL_PATH)
    except Exception:
        _LOGGER.warning("Could not register the %s custom panel", NAME, exc_info=True)


def async_remove_dkora_panel(hass: HomeAssistant) -> None:
    """Remove the custom panel (used when the integration unloads)."""
    try:
        if frontend.async_panel_exists(hass, PANEL_URL_PATH):
            frontend.async_remove_panel(hass, PANEL_URL_PATH, warn_if_unknown=False)
    except Exception:
        _LOGGER.debug("Could not remove the Dkora custom panel", exc_info=True)
