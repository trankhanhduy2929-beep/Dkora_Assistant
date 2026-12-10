"""Sensor reporting the Xiaozhi cloud connection state."""

from __future__ import annotations

from typing import Any, ClassVar

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import VERSION
from .entity import XiaozhiBaseEntity
from .runtime import XiaozhiRuntime


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the connection sensor."""
    runtime: XiaozhiRuntime = entry.runtime_data
    async_add_entities([XiaozhiConnectionSensor(runtime)])


class XiaozhiConnectionSensor(XiaozhiBaseEntity, SensorEntity):
    """Show connected/disconnected plus session diagnostics."""

    _attr_name = "Connection"
    _attr_icon = "mdi:lan-connect"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options: ClassVar[list[str]] = ["connected", "disconnected"]

    def __init__(self, runtime: XiaozhiRuntime) -> None:
        """Initialize the sensor."""
        super().__init__(runtime)
        self._attr_unique_id = f"{runtime.entry.entry_id}_connection_sensor"

    @property
    def available(self) -> bool:
        """The sensor stays available to report a dropped connection."""
        return True

    @property
    def native_value(self) -> str:
        """Return the current connection state."""
        return "connected" if self.runtime.client.connected else "disconnected"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return session and runtime details for dashboards."""
        client = self.runtime.client
        return {
            "session_id": client.session_id,
            "last_error": client.last_error,
            "text_tts_engine": self.runtime.text_tts_engine,
            "text_bridge_enabled": self.runtime.text_bridge_enabled,
            "skill_home_enabled": self.runtime.skill_home_enabled,
            "skill_camera_enabled": self.runtime.skill_camera_enabled,
            "skill_media_enabled": self.runtime.skill_media_enabled,
            "skill_climate_enabled": self.runtime.skill_climate_enabled,
            "skill_automations_enabled": self.runtime.skill_automations_enabled,
            "skill_timers_enabled": self.runtime.skill_timers_enabled,
            "skill_notify_enabled": self.runtime.skill_notify_enabled,
            "skill_system_enabled": self.runtime.skill_system_enabled,
            "skill_status_enabled": self.runtime.skill_status_enabled,
            "skill_weather_enabled": self.runtime.skill_weather_enabled,
            "skill_lunar_enabled": self.runtime.skill_lunar_enabled,
            "version": VERSION,
        }
