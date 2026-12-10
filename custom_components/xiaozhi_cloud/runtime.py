"""Runtime data shared by Xiaozhi Cloud platforms."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from homeassistant.config_entries import ConfigEntry

from .client import XiaozhiClient
from .models import PipelineCache, XiaozhiConfig


@dataclass(slots=True)
class XiaozhiRuntime:
    """Objects shared by the conversation, STT and TTS platforms."""

    entry: ConfigEntry
    config: XiaozhiConfig
    client: XiaozhiClient
    cache: PipelineCache
    ffmpeg_available: bool
    text_tts_engine: str | None
    options_snapshot: dict[str, Any]
    text_bridge_enabled: bool = True
    skill_home_enabled: bool = True
    skill_camera_enabled: bool = True
    skill_media_enabled: bool = True
    skill_climate_enabled: bool = True
    skill_automations_enabled: bool = True
    skill_timers_enabled: bool = True
    skill_notify_enabled: bool = True
    skill_system_enabled: bool = True
    skill_status_enabled: bool = True
    skill_weather_enabled: bool = True
    skill_lunar_enabled: bool = True


type XiaozhiCloudConfigEntry = ConfigEntry[XiaozhiRuntime]
