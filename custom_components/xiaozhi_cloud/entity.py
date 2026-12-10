"""Base entity for Xiaozhi Cloud."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity

from .const import DOMAIN, NAME, VERSION
from .runtime import XiaozhiRuntime


def connection_signal(entry_id: str) -> str:
    """Return the dispatcher signal used for connection updates."""
    return f"{DOMAIN}_{entry_id}_connection"


class XiaozhiBaseEntity(Entity):
    """Common device information and connection availability."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, runtime: XiaozhiRuntime) -> None:
        self.runtime = runtime

    @property
    def device_info(self) -> DeviceInfo:
        """Return the virtual Xiaozhi device information."""
        return DeviceInfo(
            identifiers={(DOMAIN, self.runtime.config.device_id)},
            name=NAME,
            manufacturer="Xiaozhi",
            model="Cloud Voice Bridge",
            sw_version=VERSION,
        )

    @property
    def available(self) -> bool:
        """Return True while the cloud WebSocket is authenticated."""
        return self.runtime.client.connected

    async def async_added_to_hass(self) -> None:
        """Subscribe to connection state changes."""
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                connection_signal(self.runtime.entry.entry_id),
                self.async_write_ha_state,
            )
        )
