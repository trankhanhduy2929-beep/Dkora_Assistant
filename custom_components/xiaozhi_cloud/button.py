"""Button to force a Xiaozhi cloud reconnect."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .entity import XiaozhiBaseEntity
from .runtime import XiaozhiRuntime


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the reconnect button."""
    runtime: XiaozhiRuntime = entry.runtime_data
    async_add_entities([XiaozhiReconnectButton(runtime)])


class XiaozhiReconnectButton(XiaozhiBaseEntity, ButtonEntity):
    """Bounce the WebSocket connection on demand."""

    _attr_name = "Reconnect"
    _attr_icon = "mdi:restart"

    def __init__(self, runtime: XiaozhiRuntime) -> None:
        """Initialize the button."""
        super().__init__(runtime)
        self._attr_unique_id = f"{runtime.entry.entry_id}_reconnect"

    @property
    def available(self) -> bool:
        """The button stays available so it can recover a dropped link."""
        return True

    async def async_press(self) -> None:
        """Close the socket; the reconnect loop picks a fresh session."""
        await self.runtime.client.async_reconnect_now()
