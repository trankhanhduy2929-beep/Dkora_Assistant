"""Switch to enable or disable the typed-text voice bridge."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from .entity import XiaozhiBaseEntity, connection_signal
from .runtime import XiaozhiRuntime


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the text bridge and skill switches."""
    runtime: XiaozhiRuntime = entry.runtime_data
    async_add_entities(
        [
            XiaozhiTextBridgeSwitch(runtime),
            XiaozhiSkillSwitch(runtime, skill="home"),
            XiaozhiSkillSwitch(runtime, skill="camera"),
            XiaozhiSkillSwitch(runtime, skill="media"),
            XiaozhiSkillSwitch(runtime, skill="climate"),
            XiaozhiSkillSwitch(runtime, skill="automations"),
            XiaozhiSkillSwitch(runtime, skill="timers"),
            XiaozhiSkillSwitch(runtime, skill="notify"),
            XiaozhiSkillSwitch(runtime, skill="system"),
            XiaozhiSkillSwitch(runtime, skill="status"),
            XiaozhiSkillSwitch(runtime, skill="weather"),
            XiaozhiSkillSwitch(runtime, skill="lunar"),
        ]
    )


class XiaozhiTextBridgeSwitch(XiaozhiBaseEntity, SwitchEntity, RestoreEntity):
    """Toggle speaking typed text before sending it to Xiaozhi."""

    _attr_name = "Text bridge"
    _attr_icon = "mdi:message-text"

    def __init__(self, runtime: XiaozhiRuntime) -> None:
        """Initialize the switch."""
        super().__init__(runtime)
        self._attr_unique_id = f"{runtime.entry.entry_id}_text_bridge"
        self._attr_is_on = runtime.text_bridge_enabled

    @property
    def available(self) -> bool:
        """The switch is a local setting and stays available offline."""
        return True

    async def async_added_to_hass(self) -> None:
        """Restore the previous switch state."""
        await super().async_added_to_hass()
        last_state = await self.async_get_last_state()
        if last_state is not None and last_state.state in ("on", "off"):
            self._attr_is_on = last_state.state == "on"
            self.runtime.text_bridge_enabled = self._attr_is_on

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Enable the typed-text voice bridge."""
        self._set_enabled(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Disable the typed-text voice bridge."""
        self._set_enabled(False)

    def _set_enabled(self, enabled: bool) -> None:
        """Update runtime flag, state, and dependent entities."""
        self._attr_is_on = enabled
        self.runtime.text_bridge_enabled = enabled
        self.async_write_ha_state()
        async_dispatcher_send(self.hass, connection_signal(self.runtime.entry.entry_id))


_SKILL_METADATA: dict[str, tuple[str, str, str]] = {
    # skill key -> (entity name, icon, runtime attribute)
    "home": ("Skill Smart Home", "mdi:home-automation", "skill_home_enabled"),
    "camera": ("Skill Camera", "mdi:cctv", "skill_camera_enabled"),
    "media": ("Skill Media", "mdi:speaker", "skill_media_enabled"),
    "climate": ("Skill Climate", "mdi:thermostat", "skill_climate_enabled"),
    "automations": (
        "Skill Automations",
        "mdi:script-text",
        "skill_automations_enabled",
    ),
    "timers": ("Skill Timers", "mdi:timer-outline", "skill_timers_enabled"),
    "notify": ("Skill Notify", "mdi:bell-outline", "skill_notify_enabled"),
    "system": ("Skill System", "mdi:cog-outline", "skill_system_enabled"),
    "status": ("Skill Home Status", "mdi:home-account", "skill_status_enabled"),
    "weather": ("Skill Weather", "mdi:weather-partly-cloudy", "skill_weather_enabled"),
    "lunar": ("Skill Lunar Calendar", "mdi:calendar-moon", "skill_lunar_enabled"),
}


class XiaozhiSkillSwitch(XiaozhiBaseEntity, SwitchEntity, RestoreEntity):
    """Toggle one MCP skill pack exposed to the cloud agent.

    Disabled skills are removed from tools/list and their tools/call
    requests are refused, so the agent simply does not see those abilities.
    """

    def __init__(self, runtime: XiaozhiRuntime, *, skill: str) -> None:
        """Initialize the skill switch."""
        super().__init__(runtime)
        self._skill = skill
        name, icon, attribute = _SKILL_METADATA[skill]
        self._attribute = attribute
        self._attr_name = name
        self._attr_icon = icon
        self._attr_unique_id = f"{runtime.entry.entry_id}_skill_{skill}"
        self._attr_is_on = bool(getattr(runtime, attribute, True))

    @property
    def available(self) -> bool:
        """The switch is a local setting and stays available offline."""
        return True

    async def async_added_to_hass(self) -> None:
        """Restore the previous skill state."""
        await super().async_added_to_hass()
        last_state = await self.async_get_last_state()
        if last_state is not None and last_state.state in ("on", "off"):
            self._attr_is_on = last_state.state == "on"
            setattr(self.runtime, self._attribute, self._attr_is_on)

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Enable this MCP skill for the agent."""
        self._set_enabled(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Disable this MCP skill for the agent."""
        self._set_enabled(False)

    def _set_enabled(self, enabled: bool) -> None:
        """Update runtime flag, state, and dependent entities."""
        self._attr_is_on = enabled
        setattr(self.runtime, self._attribute, enabled)
        self.async_write_ha_state()
        async_dispatcher_send(self.hass, connection_signal(self.runtime.entry.entry_id))
