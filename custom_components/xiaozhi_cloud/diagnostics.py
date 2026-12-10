"""Diagnostics for the Xiaozhi Cloud integration."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import CONF_ACCESS_TOKEN
from .runtime import XiaozhiRuntime


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant,
    entry: ConfigEntry,
) -> dict[str, Any]:
    """Return non-secret diagnostics for a config entry."""
    runtime: XiaozhiRuntime | None = getattr(entry, "runtime_data", None)
    if runtime is None:
        return {"runtime": "not_loaded"}

    client = runtime.client
    data = dict(entry.data)
    if data.get(CONF_ACCESS_TOKEN):
        data[CONF_ACCESS_TOKEN] = "**REDACTED**"

    return {
        "entry_data": data,
        "options": dict(entry.options),
        "connected": client.connected,
        "session_id": client.session_id,
        "last_error": client.last_error,
        "output_sample_rate": client.output_sample_rate,
        "frame_duration_ms": client.frame_duration_ms,
        "language": runtime.config.language,
        "response_timeout": runtime.config.response_timeout,
        "pipeline_timeout": runtime.config.pipeline_timeout,
        "ffmpeg_path": runtime.config.ffmpeg_path,
        "ffmpeg_available": runtime.ffmpeg_available,
        "text_tts_engine": runtime.text_tts_engine,
        "text_bridge_enabled": runtime.text_bridge_enabled,
        "skill_home_enabled": runtime.skill_home_enabled,
        "skill_camera_enabled": runtime.skill_camera_enabled,
        "pipelines_pending": runtime.cache.pending_count,
        "pipelines_completed": runtime.cache.completed_count,
    }
