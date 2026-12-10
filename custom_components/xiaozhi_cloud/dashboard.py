"""Auto-create the Dkora Assistant Lovelace dashboard on first setup.

Uses Lovelace's own dashboards collection/storage so the dashboard appears
in the sidebar right after installation. Idempotent: an existing dashboard
at the same URL path is left untouched.
"""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.core import HomeAssistant

from .const import DOMAIN, NAME

_LOGGER = logging.getLogger(__name__)

DASHBOARD_URL_PATH = "dkora-assistant"
DASHBOARD_ICON = "mdi:robot-happy-outline"


def build_dashboard_config(
    entity_ids: dict[str, str],
    camera_entity_id: str | None = None,
) -> dict[str, Any]:
    """Build the focused storage-mode Lovelace config.

    Layout: chat hero, connection/control entities, then Skills & MCP
    toggles. Quick-command buttons and camera cards are intentionally not
    included; camera capability lives behind the Camera skill switch.
    """
    cards: list[dict[str, Any]] = [
        {"type": "heading", "heading": NAME, "icon": DASHBOARD_ICON},
        {"type": "voice-chat-card"},
        {
            "type": "entities",
            "title": "Kết nối & điều khiển",
            "entities": [
                {
                    "entity": entity_ids.get(
                        "sensor", "sensor.dkora_assistant_connection"
                    ),
                    "name": "Kết nối Xiaozhi Cloud",
                },
                {
                    "entity": entity_ids.get(
                        "switch", "switch.dkora_assistant_text_bridge"
                    ),
                    "name": "Cầu nối chat text (Google TTS)",
                },
                {
                    "entity": entity_ids.get(
                        "button", "button.dkora_assistant_reconnect"
                    ),
                    "name": "Kết nối lại",
                },
                {
                    "entity": entity_ids.get(
                        "conversation", "conversation.dkora_assistant"
                    ),
                    "name": "Trợ lý hội thoại",
                },
                {
                    "entity": entity_ids.get(
                        "stt", "stt.dkora_assistant_speech_to_text"
                    ),
                    "name": "Nhận dạng giọng nói",
                },
                {
                    "entity": entity_ids.get(
                        "tts", "tts.dkora_assistant_text_to_speech"
                    ),
                    "name": "Phát tiếng nói",
                },
            ],
        },
        {
            "type": "entities",
            "title": "Skills & MCP",
            "entities": [
                {
                    "entity": entity_ids.get(
                        "skill_home", "switch.dkora_assistant_skill_smart_home"
                    ),
                    "name": "Smart Home (bật/tắt, xem trạng thái thiết bị)",
                },
                {
                    "entity": entity_ids.get(
                        "skill_camera", "switch.dkora_assistant_skill_camera"
                    ),
                    "name": "Camera (xem & mô tả ảnh)",
                },
                {
                    "entity": entity_ids.get(
                        "skill_media", "switch.dkora_assistant_skill_media"
                    ),
                    "name": "Media (phát/dừng loa, âm lượng)",
                },
                {
                    "entity": entity_ids.get(
                        "skill_climate", "switch.dkora_assistant_skill_climate"
                    ),
                    "name": "Climate (nhiệt độ, chế độ máy lạnh)",
                },
                {
                    "entity": entity_ids.get(
                        "skill_weather", "switch.dkora_assistant_skill_weather"
                    ),
                    "name": "Weather (thời tiết, dự báo)",
                },
                {
                    "entity": entity_ids.get(
                        "skill_lunar", "switch.dkora_assistant_skill_lunar_calendar"
                    ),
                    "name": "Lunar Calendar (âm lịch, can chi)",
                },
                {
                    "entity": entity_ids.get(
                        "skill_automations",
                        "switch.dkora_assistant_skill_automations",
                    ),
                    "name": "Automations & Scenes",
                },
                {
                    "entity": entity_ids.get(
                        "skill_timers", "switch.dkora_assistant_skill_timers"
                    ),
                    "name": "Timers (hẹn giờ)",
                },
                {
                    "entity": entity_ids.get(
                        "skill_notify", "switch.dkora_assistant_skill_notify"
                    ),
                    "name": "Notify (thông báo)",
                },
                {
                    "entity": entity_ids.get(
                        "skill_system", "switch.dkora_assistant_skill_system"
                    ),
                    "name": "System (thông tin hệ thống)",
                },
                {
                    "entity": entity_ids.get(
                        "skill_status", "switch.dkora_assistant_skill_home_status"
                    ),
                    "name": "Home Status (tổng quan ngôi nhà)",
                },
                {
                    "entity": entity_ids.get(
                        "sensor", "sensor.dkora_assistant_connection"
                    ),
                    "name": "MCP đang hoạt động",
                },
            ],
        },
        {
            "type": "markdown",
            "content": (
                "**Skills & MCP**\n"
                "- **Smart Home**: agent gọi được service HA, bật/tắt/toggle thiết bị, xem trạng thái, liệt kê thiết bị và khu vực.\n"
                "- **Camera**: agent chụp snapshot camera HA và mô tả ảnh khi được hỏi.\n"
                "- **Media / Climate / Weather / Lunar Calendar / Automations / Timers / Notify / System / Home Status**: phát nhạc, chỉnh máy lạnh, xem thời tiết và dự báo, đổi âm lịch/can chi, chạy scene/script, hẹn giờ, gửi thông báo, xem thông tin hệ thống và tổng quan ngôi nhà.\n"
                "Tắt một skill thì agent không còn thấy các tool thuộc skill đó. \n"
                "**Chat text**: gõ chữ trong ô chat ở trên; integration sẽ đọc bằng Google TTS rồi gửi như giọng nói."
            ),
        },
    ]
    return {"views": [{"title": NAME, "cards": cards}]}


def _dashboard_needs_layout_update(config: dict[str, Any]) -> bool:
    """Return True when a stored config still uses the old layout.

    The previous auto-generated layout contained a quick-command grid and a
    camera picture-glance card. Those markers mean it is safe to replace the
    config with the focused layout; hand-built dashboards without them are
    left untouched.
    """
    card_types: set[str] = set()

    def visit(node: Any) -> None:
        if isinstance(node, dict):
            node_type = node.get("type")
            if isinstance(node_type, str):
                card_types.add(node_type)
            for value in node.values():
                visit(value)
        elif isinstance(node, list):
            for value in node:
                visit(value)

    visit(config)
    return bool(card_types & {"grid", "picture-glance"})


def _resolve_entity_ids(hass: HomeAssistant, entry_id: str) -> dict[str, str]:
    """Resolve this integration's entity IDs from the entity registry."""
    fallbacks = {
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
    unique_suffixes = {
        "conversation": "conversation",
        "stt": "stt",
        "tts": "tts",
        "switch": "text_bridge",
        "skill_home": "skill_home",
        "skill_camera": "skill_camera",
        "skill_media": "skill_media",
        "skill_climate": "skill_climate",
        "skill_weather": "skill_weather",
        "skill_lunar": "skill_lunar",
        "skill_automations": "skill_automations",
        "skill_timers": "skill_timers",
        "skill_notify": "skill_notify",
        "skill_system": "skill_system",
        "skill_status": "skill_status",
        "button": "reconnect",
        "sensor": "connection_sensor",
    }

    resolved = dict(fallbacks)
    try:
        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(hass)
        for key, domain in (
            ("conversation", "conversation"),
            ("stt", "stt"),
            ("tts", "tts"),
            ("switch", "switch"),
            ("skill_home", "switch"),
            ("skill_camera", "switch"),
            ("skill_media", "switch"),
            ("skill_climate", "switch"),
            ("skill_weather", "switch"),
            ("skill_lunar", "switch"),
            ("skill_automations", "switch"),
            ("skill_timers", "switch"),
            ("skill_notify", "switch"),
            ("skill_system", "switch"),
            ("skill_status", "switch"),
            ("button", "button"),
            ("sensor", "sensor"),
        ):
            entity_id = registry.async_get_entity_id(
                domain, DOMAIN, f"{entry_id}_{unique_suffixes[key]}"
            )
            if entity_id:
                resolved[key] = entity_id
    except Exception:
        _LOGGER.debug("Could not resolve entity IDs for dashboard", exc_info=True)
    return resolved


def _first_camera_entity_id(hass: HomeAssistant) -> str | None:
    """Return the first camera entity ID, if any."""
    for state in hass.states.async_all():
        if state.entity_id.startswith("camera."):
            return state.entity_id
    return None


async def async_ensure_dashboard(hass: HomeAssistant, entry_id: str) -> bool:
    """Create the Dkora Assistant dashboard once Lovelace is available.

    Returns True when Lovelace is loaded (dashboard exists or was created),
    False when Lovelace is not loaded yet and the caller should retry after
    Home Assistant has started. Never raises.
    """
    try:
        from homeassistant.components.lovelace.const import LOVELACE_DATA
    except Exception:
        _LOGGER.debug("Lovelace component not importable; skipping dashboard")
        return True

    lovelace_data = hass.data.get(LOVELACE_DATA)
    if lovelace_data is None:
        return False

    # Dashboard already registered by Lovelace (previous boot): only rewrite
    # its config when it still carries the old quick-buttons/camera layout.
    existing_store = lovelace_data.dashboards.get(DASHBOARD_URL_PATH)
    if existing_store is not None:
        try:
            existing_config = await existing_store.async_load(False)
        except Exception:
            existing_config = None
        if existing_config is None or _dashboard_needs_layout_update(existing_config):
            await existing_store.async_save(
                build_dashboard_config(_resolve_entity_ids(hass, entry_id))
            )
            _LOGGER.info("Updated %s dashboard layout at /%s", NAME, DASHBOARD_URL_PATH)
        return True

    try:
        from homeassistant.components import frontend
        from homeassistant.components.lovelace import dashboard as ll_dashboard

        collection = ll_dashboard.DashboardsCollection(hass)
        await collection.async_load()

        existing_item = next(
            (
                item
                for item in collection.async_items()
                if item.get("url_path") == DASHBOARD_URL_PATH
            ),
            None,
        )

        entity_ids = _resolve_entity_ids(hass, entry_id)
        config = build_dashboard_config(
            entity_ids,
            camera_entity_id=_first_camera_entity_id(hass),
        )

        if existing_item is None:
            item = await collection.async_create_item(
                {
                    "allow_single_word": True,
                    "icon": DASHBOARD_ICON,
                    "title": NAME,
                    "url_path": DASHBOARD_URL_PATH,
                }
            )
        else:
            item = existing_item

        store = ll_dashboard.LovelaceStorage(hass, item)
        lovelace_data.dashboards[DASHBOARD_URL_PATH] = store

        if existing_item is None:
            await store.async_save(config)
        else:
            try:
                existing_config = await store.async_load(False)
            except Exception:
                await store.async_save(config)
            else:
                if _dashboard_needs_layout_update(existing_config):
                    await store.async_save(config)

        frontend.async_register_built_in_panel(
            hass,
            "lovelace",
            sidebar_title=NAME,
            sidebar_icon=DASHBOARD_ICON,
            frontend_url_path=DASHBOARD_URL_PATH,
            config={"mode": "storage"},
            require_admin=False,
            show_in_sidebar=True,
            update=False,
        )
        _LOGGER.info(
            "Created %s dashboard at /%s (sidebar entry registered)",
            NAME,
            DASHBOARD_URL_PATH,
        )
    except Exception:
        _LOGGER.warning(
            "Could not create the %s dashboard automatically; import "
            "docs/dkora-dashboard.yaml manually",
            NAME,
            exc_info=True,
        )
    return True
