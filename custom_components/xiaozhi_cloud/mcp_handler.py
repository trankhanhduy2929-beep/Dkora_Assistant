"""MCP JSON-RPC handler exposing Home Assistant tools to the Xiaozhi agent.

The Xiaozhi cloud agent calls device tools over the same WebSocket
(``{"type": "mcp", "payload": {JSON-RPC 2.0}}``). Before this handler existed,
control requests got an empty tool list or a method-not-found error, so the
agent answered that it cannot control the home and long tool-using turns
stalled until timeout.

Tools provided:

- ``homeassistant_call_service`` — call any HA service (lights, switches…)
- ``homeassistant_get_states`` — current state/attributes of entities
- ``homeassistant_list_entities`` — discover entities, optionally by domain
- ``homeassistant_get_areas`` — list areas with optional devices/entities
- ``homeassistant_list_cameras`` — discover camera entities
- ``homeassistant_describe_camera`` — snapshot a camera and return the image
  (MCP image content block) so a vision-capable agent model can describe it

Every tool execution is logged. A small blocklist prevents the cloud agent
from restarting/stopping Home Assistant or calling Supervisor services.
"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import logging
import re
import unicodedata
from typing import Any

from homeassistant.core import HomeAssistant

from .const import VERSION

_LOGGER = logging.getLogger(__name__)

_NAME_PATTERN = re.compile(r"^[a-z_][a-z0-9_]*$")
_BLOCKED_SERVICES = frozenset(
    {
        ("homeassistant", "restart"),
        ("homeassistant", "stop"),
        ("homeassistant", "reload_core_config"),
    }
)

TOOLS: list[dict[str, Any]] = [
    {
        "name": "homeassistant_call_service",
        "description": (
            "Call a Home Assistant service to control devices. Use this when "
            "the user asks to turn lights, switches or appliances on/off or "
            "to change a device setting. The target object accepts entity_id, "
            "area_id or device_id."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "domain": {
                    "type": "string",
                    "description": "Service domain, e.g. light, switch, climate.",
                },
                "service": {
                    "type": "string",
                    "description": "Service name, e.g. turn_on, turn_off, set_temperature.",
                },
                "service_data": {
                    "type": "object",
                    "description": "Optional extra service parameters, e.g. brightness or color.",
                },
                "target": {
                    "type": "object",
                    "description": "Target with entity_id, area_id or device_id.",
                    "properties": {
                        "entity_id": {
                            "type": "string",
                            "description": "Entity ID to control, e.g. light.kitchen.",
                        },
                        "area_id": {
                            "type": "string",
                            "description": "Area ID to control all devices in a room.",
                        },
                        "device_id": {
                            "type": "string",
                            "description": "Device ID to control.",
                        },
                    },
                    "additionalProperties": True,
                },
            },
            "required": ["domain", "service"],
        },
    },
    {
        "name": "homeassistant_turn_on",
        "description": (
            "Turn on a device by its entity_id, e.g. a light or switch. "
            "Use this only when you know the exact entity_id. If the user "
            "gives a room/device name (e.g. đèn nhà tắm), use "
            "homeassistant_turn_on_by_name instead. For lights you may "
            "also pass brightness (0-100 percent)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "entity_id": {
                    "type": "string",
                    "description": "Entity ID to turn on, e.g. light.kitchen.",
                },
                "brightness": {
                    "type": "integer",
                    "description": "Optional brightness percent 0-100 for lights.",
                },
            },
            "required": ["entity_id"],
        },
    },
    {
        "name": "homeassistant_turn_off",
        "description": "Turn off a device by its entity_id. Use homeassistant_turn_off_by_name when the user gives a name/room instead of an entity_id.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "entity_id": {
                    "type": "string",
                    "description": "Entity ID to turn off, e.g. light.kitchen.",
                }
            },
            "required": ["entity_id"],
        },
    },
    {
        "name": "homeassistant_toggle",
        "description": "Toggle a device by its entity_id. Use homeassistant_toggle_by_name when the user gives a name/room instead of an entity_id.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "entity_id": {
                    "type": "string",
                    "description": "Entity ID to toggle, e.g. light.kitchen.",
                }
            },
            "required": ["entity_id"],
        },
    },
    {
        "name": "homeassistant_find_entity",
        "description": (
            "Search Home Assistant entities by name, room, alias or entity_id. "
            "Use this before telling the user a device does not exist. "
            "Vietnamese names without accents also match, so 'den nha tam' "
            "finds 'Đèn nhà tắm' and switch.den_nha_tam."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Name, room or entity_id to search for.",
                },
                "limit": {
                    "type": "integer",
                    "description": "Maximum matches (default 8).",
                },
            },
            "required": ["query"],
        },
    },
    {
        "name": "homeassistant_get_state_by_name",
        "description": (
            "Get the state of a device by its spoken name or room, without "
            "needing its entity_id. Use for questions like 'đèn nhà tắm có "
            "đang bật không?'."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Device or room name."}
            },
            "required": ["name"],
        },
    },
    {
        "name": "homeassistant_turn_on_by_name",
        "description": (
            "Turn on a device by its spoken name or room. Use this when the "
            "user says 'bật đèn nhà tắm' instead of giving an entity_id. "
            "The integration resolves the name itself. For lights you may "
            "also pass brightness (0-100 percent)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Device or room name."},
                "brightness": {
                    "type": "integer",
                    "description": "Optional brightness percent 0-100 for lights.",
                },
            },
            "required": ["name"],
        },
    },
    {
        "name": "homeassistant_turn_off_by_name",
        "description": "Turn off a device by its spoken name or room.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Device or room name."}
            },
            "required": ["name"],
        },
    },
    {
        "name": "homeassistant_toggle_by_name",
        "description": "Toggle a device by its spoken name or room.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Device or room name."}
            },
            "required": ["name"],
        },
    },
    {
        "name": "homeassistant_get_states",
        "description": (
            "Get the current state and attributes of Home Assistant entities. "
            "Use this to answer questions about devices such as whether a "
            "light is on or what the temperature is."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "entity_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Entity IDs to look up.",
                }
            },
            "required": ["entity_ids"],
        },
    },
    {
        "name": "homeassistant_list_entities",
        "description": (
            "List Home Assistant entities with their current state. Use this "
            "to discover entity IDs when the user asks about devices you do "
            "not know yet. Optionally filter by domain such as light or sensor. "
            "For domain=light it also includes switch entities that look like "
            "lights (e.g. a relay named Đèn nhà tắm)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "domain": {
                    "type": "string",
                    "description": "Optional domain filter, e.g. light, switch, sensor, climate.",
                },
                "limit": {
                    "type": "integer",
                    "description": "Maximum entities to return (default 200, max 500).",
                },
            },
        },
    },
    {
        "name": "homeassistant_get_areas",
        "description": (
            "List Home Assistant areas (rooms). Optionally include the "
            "devices or entities in each area."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "include_devices": {"type": "boolean", "default": False},
                "include_entities": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "homeassistant_get_weather",
        "description": (
            "Get current weather and optionally a forecast from a Home "
            "Assistant weather entity. If entity_id is omitted, use the "
            "first weather entity. Use for temperature, rain, wind, "
            "humidity or forecast questions."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "entity_id": {
                    "type": "string",
                    "description": "Weather entity ID, e.g. weather.home.",
                },
                "forecast": {
                    "type": "string",
                    "enum": ["none", "daily", "hourly"],
                    "description": "Forecast type; default none.",
                },
                "limit": {
                    "type": "integer",
                    "description": "Forecast entries (default 7 daily / 12 hourly).",
                },
            },
        },
    },
    {
        "name": "homeassistant_lunar_date",
        "description": (
            "Convert a solar (Gregorian) date to the Vietnamese lunar "
            "calendar, including Can-Chi year/month/day. Use for questions "
            "like 'hôm nay âm lịch bao nhiêu?'. Date defaults to today in "
            "the Home Assistant timezone."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "date": {
                    "type": "string",
                    "description": "Solar date YYYY-MM-DD or DD/MM/YYYY; default today.",
                },
            },
        },
    },
    {
        "name": "homeassistant_lunar_to_solar",
        "description": (
            "Convert a Vietnamese lunar date to the solar (Gregorian) date, "
            "including leap-month support and Can-Chi. Use for questions "
            "like '15/8 âm lịch là ngày dương nào?'."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "day": {"type": "integer", "description": "Lunar day 1-30."},
                "month": {"type": "integer", "description": "Lunar month 1-12."},
                "year": {"type": "integer", "description": "Lunar year, e.g. 2024."},
                "leap": {"type": "boolean", "description": "True for a leap month."},
            },
            "required": ["day", "month", "year"],
        },
    },
    {
        "name": "homeassistant_list_cameras",
        "description": (
            "List camera entities in Home Assistant with their friendly "
            "names and areas. Use this to find the right camera entity_id "
            "before describing an image, for example when the user asks "
            "what their living-room camera sees."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "area_id": {
                    "type": "string",
                    "description": "Optional area ID or area name filter.",
                }
            },
        },
    },
    {
        "name": "homeassistant_describe_camera",
        "description": (
            "Take a snapshot from a Home Assistant camera and return the "
            "image so you can describe what is visible. Use this when the "
            "user asks what a camera sees, who/what is in a room, or to "
            "check on a place. First call homeassistant_list_cameras if you "
            "do not know the camera entity_id."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "entity_id": {
                    "type": "string",
                    "description": "Camera entity ID, e.g. camera.living_room.",
                },
                "prompt": {
                    "type": "string",
                    "description": "Optional specific question about the image.",
                },
            },
            "required": ["entity_id"],
        },
    },
    {
        "name": "homeassistant_media_play",
        "description": "Play media on a media_player entity. Optionally start specific media_content_id with its media_content_type.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "entity_id": {
                    "type": "string",
                    "description": "Media player entity ID.",
                },
                "media_content_id": {
                    "type": "string",
                    "description": "Optional media URL or media-source ID to play.",
                },
                "media_content_type": {
                    "type": "string",
                    "description": "Optional content type such as music or video.",
                },
            },
            "required": ["entity_id"],
        },
    },
    {
        "name": "homeassistant_media_pause",
        "description": "Pause playback on a media_player entity.",
        "inputSchema": {
            "type": "object",
            "properties": {"entity_id": {"type": "string"}},
            "required": ["entity_id"],
        },
    },
    {
        "name": "homeassistant_media_stop",
        "description": "Stop playback on a media_player entity.",
        "inputSchema": {
            "type": "object",
            "properties": {"entity_id": {"type": "string"}},
            "required": ["entity_id"],
        },
    },
    {
        "name": "homeassistant_media_next_track",
        "description": "Skip to the next track on a media_player entity.",
        "inputSchema": {
            "type": "object",
            "properties": {"entity_id": {"type": "string"}},
            "required": ["entity_id"],
        },
    },
    {
        "name": "homeassistant_media_set_volume",
        "description": "Set a media_player volume. volume_percent is 0-100.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "entity_id": {"type": "string"},
                "volume_percent": {
                    "type": "integer",
                    "description": "Volume percent 0-100.",
                },
            },
            "required": ["entity_id", "volume_percent"],
        },
    },
    {
        "name": "homeassistant_climate_set_temperature",
        "description": "Set the target temperature of a climate entity.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "entity_id": {"type": "string"},
                "temperature": {
                    "type": "number",
                    "description": "Target temperature in the entity's unit.",
                },
            },
            "required": ["entity_id", "temperature"],
        },
    },
    {
        "name": "homeassistant_climate_set_mode",
        "description": "Set HVAC mode of a climate entity, e.g. heat, cool, auto, off, dry, fan_only.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "entity_id": {"type": "string"},
                "hvac_mode": {"type": "string"},
            },
            "required": ["entity_id", "hvac_mode"],
        },
    },
    {
        "name": "homeassistant_activate_scene",
        "description": "Activate a scene entity.",
        "inputSchema": {
            "type": "object",
            "properties": {"entity_id": {"type": "string"}},
            "required": ["entity_id"],
        },
    },
    {
        "name": "homeassistant_run_script",
        "description": "Run a script entity, optionally with variables.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "entity_id": {"type": "string"},
                "variables": {
                    "type": "object",
                    "description": "Optional script variables.",
                },
            },
            "required": ["entity_id"],
        },
    },
    {
        "name": "homeassistant_set_automation_enabled",
        "description": "Enable or disable an automation entity.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "entity_id": {"type": "string"},
                "enabled": {"type": "boolean"},
            },
            "required": ["entity_id", "enabled"],
        },
    },
    {
        "name": "homeassistant_start_timer",
        "description": "Start a timer entity. duration may be seconds (number) or a string like 00:05:00.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "entity_id": {"type": "string"},
                "duration": {
                    "description": "Optional duration: seconds number or HH:MM:SS string."
                },
            },
            "required": ["entity_id"],
        },
    },
    {
        "name": "homeassistant_pause_timer",
        "description": "Pause a timer entity.",
        "inputSchema": {
            "type": "object",
            "properties": {"entity_id": {"type": "string"}},
            "required": ["entity_id"],
        },
    },
    {
        "name": "homeassistant_cancel_timer",
        "description": "Cancel/reset a timer entity.",
        "inputSchema": {
            "type": "object",
            "properties": {"entity_id": {"type": "string"}},
            "required": ["entity_id"],
        },
    },
    {
        "name": "homeassistant_notify",
        "description": "Send a notification to the user (persistent notification in Home Assistant).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "message": {"type": "string", "description": "Notification text."},
                "title": {
                    "type": "string",
                    "description": "Optional notification title.",
                },
            },
            "required": ["message"],
        },
    },
    {
        "name": "homeassistant_get_system_info",
        "description": "Get Home Assistant system information: version, location, language, timezone, entity counts and sun state.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "homeassistant_home_summary",
        "description": "Summarize the whole home at once: lights on, locks, covers, climates, people home, media players, timers. Use for questions like 'is everything off at home?'.",
        "inputSchema": {"type": "object", "properties": {}},
    },
]


TOOL_SKILLS: dict[str, str] = {
    "homeassistant_call_service": "home",
    "homeassistant_turn_on": "home",
    "homeassistant_turn_off": "home",
    "homeassistant_toggle": "home",
    "homeassistant_find_entity": "home",
    "homeassistant_get_state_by_name": "home",
    "homeassistant_turn_on_by_name": "home",
    "homeassistant_turn_off_by_name": "home",
    "homeassistant_toggle_by_name": "home",
    "homeassistant_get_states": "home",
    "homeassistant_list_entities": "home",
    "homeassistant_get_areas": "home",
    "homeassistant_get_weather": "weather",
    "homeassistant_lunar_date": "lunar",
    "homeassistant_lunar_to_solar": "lunar",
    "homeassistant_list_cameras": "camera",
    "homeassistant_describe_camera": "camera",
    "homeassistant_media_play": "media",
    "homeassistant_media_pause": "media",
    "homeassistant_media_stop": "media",
    "homeassistant_media_next_track": "media",
    "homeassistant_media_set_volume": "media",
    "homeassistant_climate_set_temperature": "climate",
    "homeassistant_climate_set_mode": "climate",
    "homeassistant_activate_scene": "automations",
    "homeassistant_run_script": "automations",
    "homeassistant_set_automation_enabled": "automations",
    "homeassistant_start_timer": "timers",
    "homeassistant_pause_timer": "timers",
    "homeassistant_cancel_timer": "timers",
    "homeassistant_notify": "notify",
    "homeassistant_get_system_info": "system",
    "homeassistant_home_summary": "status",
}
"""Tool name -> skill pack that enables it."""

_CONTROLLABLE_DOMAINS = frozenset(
    {
        "light",
        "switch",
        "fan",
        "input_boolean",
        "climate",
        "media_player",
        "cover",
        "scene",
        "script",
        "automation",
        "vacuum",
    }
)
_LIGHT_KEYWORDS = (
    "den",
    "light",
    "lamp",
    "led",
    "downlight",
    "bulb",
    "spot",
    "floodlight",
)


def _normalize_entity_text(value: object) -> str:
    """Normalize names/entity IDs for accent-insensitive matching."""
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(char for char in text if not unicodedata.combining(char))
    text = text.replace("đ", "d").replace("Đ", "D")
    text = re.sub(r"[_\-./]+", " ", text.lower())
    return re.sub(r"\s+", " ", text).strip()


def _is_light_like(state: Any) -> bool:
    """Return True when a switch entity looks like a light."""
    text = " ".join(
        (
            _normalize_entity_text(state.entity_id),
            _normalize_entity_text(state.attributes.get("friendly_name")),
        )
    )
    return any(keyword in text for keyword in _LIGHT_KEYWORDS)


def _supports_action(domain: str, action: str) -> bool:
    """Return whether a domain supports on/off/toggle for the by-name tools."""
    if domain == "scene":
        return action == "on"
    if domain == "script":
        return action in ("on", "off")
    if domain in ("automation", "cover", "vacuum"):
        return action in ("on", "off", "toggle")
    return domain in _CONTROLLABLE_DOMAINS


def _service_for_action(domain: str, action: str) -> str:
    """Map an action to the domain-specific service name."""
    if domain == "cover":
        return {"on": "open_cover", "off": "close_cover", "toggle": "toggle"}[action]
    if domain == "vacuum":
        return {"on": "start", "off": "stop", "toggle": "toggle"}[action]
    if domain == "script":
        return "turn_on" if action == "on" else "turn_off"
    return {"on": "turn_on", "off": "turn_off", "toggle": "toggle"}[action]


class MCPHandler:
    """Handles MCP JSON-RPC payloads received from the Xiaozhi cloud."""

    def __init__(self, hass: HomeAssistant, runtime: Any = None) -> None:
        """Initialize the handler."""
        self._hass = hass
        self._runtime = runtime

    def set_runtime(self, runtime: Any) -> None:
        """Attach the integration runtime (skill flags live there)."""
        self._runtime = runtime

    def _skill_enabled(self, skill: str) -> bool:
        """Return whether a skill pack is enabled (default True)."""
        if self._runtime is None:
            return True
        attribute = f"skill_{skill}_enabled"
        return bool(getattr(self._runtime, attribute, True))

    def _enabled_tools(self) -> list[dict[str, Any]]:
        """Return only tools whose skill pack is enabled."""
        return [
            tool
            for tool in TOOLS
            if self._skill_enabled(TOOL_SKILLS.get(tool["name"], "home"))
        ]

    async def handle_request(self, payload: dict[str, Any]) -> dict[str, Any] | None:
        """Handle one JSON-RPC payload. Returns a response dict or None.

        Notifications (no ``id``) return None. Tool execution failures are
        reported as ``isError`` tool results so the LLM can recover; protocol
        errors use JSON-RPC error codes. This method never raises.
        """
        request_id = payload.get("id")
        if request_id is None:
            return None  # notification

        method = payload.get("method")
        try:
            if method == "initialize":
                params = payload.get("params") or {}
                result: dict[str, Any] = {
                    "protocolVersion": params.get("protocolVersion", "2024-11-05"),
                    "capabilities": {"tools": {}},
                    "serverInfo": {
                        "name": "Home Assistant Xiaozhi Cloud",
                        "version": VERSION,
                    },
                }
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": self._enabled_tools()}
            elif method == "resources/list":
                result = {"resources": []}
            elif method == "prompts/list":
                result = {"prompts": []}
            elif method == "tools/call":
                result = await self._call_tool(payload.get("params") or {})
            else:
                return {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "error": {"code": -32601, "message": "Method not found"},
                }
        except Exception:
            _LOGGER.exception("Error handling MCP method %s", method)
            return {
                "jsonrpc": "2.0",
                "id": request_id,
                "error": {"code": -32603, "message": "Internal error"},
            }

        return {"jsonrpc": "2.0", "id": request_id, "result": result}

    # ------------------------------------------------------------------
    # Tool dispatch
    # ------------------------------------------------------------------
    async def _call_tool(self, params: dict[str, Any]) -> dict[str, Any]:
        """Dispatch a tools/call request to a tool implementation."""
        if not isinstance(params, dict):
            params = {}
        name = params.get("name")
        arguments = params.get("arguments") or {}
        if not isinstance(arguments, dict):
            arguments = {}

        skill = TOOL_SKILLS.get(name) if isinstance(name, str) else None
        if skill is not None and not self._skill_enabled(skill):
            _LOGGER.info("MCP tool %s refused: skill %s is disabled", name, skill)
            return self._tool_error(
                f"Skill '{skill}' is disabled in Home Assistant. "
                "Ask the user to enable it in the Dkora Assistant dashboard."
            )

        try:
            if name == "homeassistant_call_service":
                data: Any = await self._call_service(arguments)
            elif name in (
                "homeassistant_turn_on",
                "homeassistant_turn_off",
                "homeassistant_toggle",
            ):
                data = await self._turn_entity(name, arguments)
            elif name in (
                "homeassistant_turn_on_by_name",
                "homeassistant_turn_off_by_name",
                "homeassistant_toggle_by_name",
            ):
                data = await self._turn_by_name(name, arguments)
            elif name == "homeassistant_find_entity":
                data = self._find_entity_tool(arguments)
            elif name == "homeassistant_get_state_by_name":
                data = self._get_state_by_name(arguments)
            elif name == "homeassistant_get_states":
                data = self._get_states(arguments)
            elif name == "homeassistant_list_entities":
                data = self._list_entities(arguments)
            elif name == "homeassistant_get_areas":
                data = self._get_areas(arguments)
            elif name == "homeassistant_get_weather":
                data = await self._get_weather(arguments)
            elif name == "homeassistant_lunar_date":
                data = self._lunar_date(arguments)
            elif name == "homeassistant_lunar_to_solar":
                data = self._lunar_to_solar(arguments)
            elif name == "homeassistant_list_cameras":
                data = self._list_cameras(arguments)
            elif name == "homeassistant_describe_camera":
                data = await self._describe_camera(arguments)
            elif name in (
                "homeassistant_media_play",
                "homeassistant_media_pause",
                "homeassistant_media_stop",
                "homeassistant_media_next_track",
                "homeassistant_media_set_volume",
            ):
                data = await self._media_control(name, arguments)
            elif name in (
                "homeassistant_climate_set_temperature",
                "homeassistant_climate_set_mode",
            ):
                data = await self._climate_control(name, arguments)
            elif name in (
                "homeassistant_activate_scene",
                "homeassistant_run_script",
                "homeassistant_set_automation_enabled",
            ):
                data = await self._automation_control(name, arguments)
            elif name in (
                "homeassistant_start_timer",
                "homeassistant_pause_timer",
                "homeassistant_cancel_timer",
            ):
                data = await self._timer_control(name, arguments)
            elif name == "homeassistant_notify":
                data = await self._notify(arguments)
            elif name == "homeassistant_get_system_info":
                data = self._system_info()
            elif name == "homeassistant_home_summary":
                data = self._home_summary()
            else:
                return self._tool_error(f"Unknown tool: {name}")
        except Exception as err:
            _LOGGER.warning("MCP tool %s failed: %s", name, err)
            return self._tool_error(str(err) or type(err).__name__)

        # Tools may return a full MCP result (e.g. image content blocks).
        if isinstance(data, dict) and isinstance(data.get("content"), list):
            return data

        return {
            "content": [
                {
                    "type": "text",
                    "text": json.dumps(data, default=str, ensure_ascii=False),
                }
            ],
            "isError": False,
        }

    @staticmethod
    def _tool_error(message: str) -> dict[str, Any]:
        """Build an isError tool result the LLM can react to."""
        return {
            "content": [{"type": "text", "text": message}],
            "isError": True,
        }

    # ------------------------------------------------------------------
    # Tools
    # ------------------------------------------------------------------
    async def _call_service(self, args: dict[str, Any]) -> dict[str, Any]:
        """Call a Home Assistant service and return affected states."""
        domain = str(args.get("domain") or "").strip()
        service = str(args.get("service") or "").strip()
        if not _NAME_PATTERN.match(domain) or not _NAME_PATTERN.match(service):
            raise ValueError(f"Invalid service name: {domain}.{service}")
        if domain == "hassio" or (domain, service) in _BLOCKED_SERVICES:
            raise ValueError(f"Service {domain}.{service} is not allowed")

        service_data = args.get("service_data") or {}
        if not isinstance(service_data, dict):
            raise ValueError("service_data must be an object")
        target = args.get("target") or None
        if target is not None and not isinstance(target, dict):
            raise ValueError("target must be an object")

        _LOGGER.info(
            "MCP homeassistant_call_service %s.%s target=%s service_data=%s",
            domain,
            service,
            target,
            service_data,
        )
        await self._hass.services.async_call(
            domain,
            service,
            service_data,
            target=target,
            blocking=True,
        )
        # Give integrations a moment to publish their new state.
        await asyncio.sleep(0.5)

        entity_ids = self._target_entity_ids(target)
        states = [self._serialize_state(eid) for eid in entity_ids]
        return {
            "success": True,
            "domain": domain,
            "service": service,
            "states": states,
        }

    async def _turn_entity(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        """Turn a single entity on/off/toggle using its domain service."""
        entity_id = str(args.get("entity_id") or "").strip()
        if "." not in entity_id:
            raise ValueError("entity_id is required, e.g. light.kitchen")
        domain = entity_id.split(".", 1)[0]
        if not _NAME_PATTERN.match(domain):
            raise ValueError(f"Invalid entity_id: {entity_id}")

        service = {
            "homeassistant_turn_on": "turn_on",
            "homeassistant_turn_off": "turn_off",
            "homeassistant_toggle": "toggle",
        }[name]
        service_data: dict[str, Any] = {}
        if name == "homeassistant_turn_on" and domain == "light":
            brightness = args.get("brightness")
            if brightness is not None:
                try:
                    brightness_value = int(brightness)
                except (TypeError, ValueError) as err:
                    raise ValueError("brightness must be an integer 0-100") from err
                if not 0 <= brightness_value <= 100:
                    raise ValueError("brightness must be between 0 and 100")
                service_data["brightness_pct"] = brightness_value

        _LOGGER.info(
            "MCP %s %s.%s target=%s",
            name,
            domain,
            service,
            entity_id,
        )
        await self._hass.services.async_call(
            domain,
            service,
            service_data,
            target={"entity_id": entity_id},
            blocking=True,
        )
        await asyncio.sleep(0.5)
        return {
            "success": True,
            "action": name,
            "entity_id": entity_id,
            "state": self._serialize_state(entity_id),
        }

    async def _call_entity_service(
        self,
        entity_id: str,
        service: str,
        service_data: dict[str, Any] | None = None,
        *,
        expected_domain: str | None = None,
    ) -> dict[str, Any]:
        """Call one entity service and return the fresh state."""
        entity_id = str(entity_id or "").strip()
        if "." not in entity_id:
            raise ValueError(f"Invalid entity_id: {entity_id!r}")
        domain = entity_id.split(".", 1)[0]
        if not _NAME_PATTERN.match(domain):
            raise ValueError(f"Invalid entity_id: {entity_id!r}")
        if expected_domain is not None and domain != expected_domain:
            raise ValueError(
                f"entity_id must be a {expected_domain} entity, got {entity_id}"
            )

        _LOGGER.info(
            "MCP entity service %s.%s target=%s data=%s",
            domain,
            service,
            entity_id,
            service_data or {},
        )
        await self._hass.services.async_call(
            domain,
            service,
            service_data or {},
            target={"entity_id": entity_id},
            blocking=True,
        )
        await asyncio.sleep(0.5)
        return {
            "success": True,
            "service": f"{domain}.{service}",
            "entity_id": entity_id,
            "state": self._serialize_state(entity_id),
        }

    async def _media_control(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        """Handle media_player tools."""
        entity_id = str(args.get("entity_id") or "")
        if name == "homeassistant_media_play":
            service_data: dict[str, Any] = {}
            for key in ("media_content_id", "media_content_type"):
                value = args.get(key)
                if value:
                    service_data[key] = str(value)
            return await self._call_entity_service(
                entity_id, "media_play", service_data, expected_domain="media_player"
            )
        if name == "homeassistant_media_set_volume":
            volume = args.get("volume_percent")
            if isinstance(volume, bool) or not isinstance(volume, (int, float)):
                raise ValueError("volume_percent (0-100) is required")
            if not 0 <= volume <= 100:
                raise ValueError("volume_percent must be between 0 and 100")
            return await self._call_entity_service(
                entity_id,
                "volume_set",
                {"volume_level": float(volume) / 100.0},
                expected_domain="media_player",
            )
        service_by_tool = {
            "homeassistant_media_pause": "media_pause",
            "homeassistant_media_stop": "media_stop",
            "homeassistant_media_next_track": "media_next_track",
        }
        return await self._call_entity_service(
            entity_id,
            service_by_tool[name],
            expected_domain="media_player",
        )

    async def _climate_control(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        """Handle climate tools."""
        entity_id = str(args.get("entity_id") or "")
        if name == "homeassistant_climate_set_temperature":
            temperature = args.get("temperature")
            if isinstance(temperature, bool) or not isinstance(
                temperature, (int, float)
            ):
                raise ValueError("temperature (number) is required")
            return await self._call_entity_service(
                entity_id,
                "set_temperature",
                {"temperature": float(temperature)},
                expected_domain="climate",
            )
        hvac_mode = str(args.get("hvac_mode") or "").strip().lower()
        if not hvac_mode:
            raise ValueError("hvac_mode is required")
        return await self._call_entity_service(
            entity_id,
            "set_hvac_mode",
            {"hvac_mode": hvac_mode},
            expected_domain="climate",
        )

    async def _automation_control(
        self, name: str, args: dict[str, Any]
    ) -> dict[str, Any]:
        """Handle scene/script/automation tools."""
        entity_id = str(args.get("entity_id") or "")
        if name == "homeassistant_activate_scene":
            return await self._call_entity_service(
                entity_id, "turn_on", expected_domain="scene"
            )
        if name == "homeassistant_run_script":
            variables = args.get("variables") or {}
            if not isinstance(variables, dict):
                raise ValueError("variables must be an object")
            service_data = {"variables": variables} if variables else {}
            return await self._call_entity_service(
                entity_id, "turn_on", service_data, expected_domain="script"
            )
        enabled = args.get("enabled")
        if not isinstance(enabled, bool):
            raise ValueError("enabled (boolean) is required")
        return await self._call_entity_service(
            entity_id,
            "turn_on" if enabled else "turn_off",
            expected_domain="automation",
        )

    async def _timer_control(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        """Handle timer tools."""
        entity_id = str(args.get("entity_id") or "")
        if name == "homeassistant_start_timer":
            service_data: dict[str, Any] = {}
            duration = args.get("duration")
            if duration is not None:
                service_data["duration"] = _format_timer_duration(duration)
            return await self._call_entity_service(
                entity_id, "start", service_data, expected_domain="timer"
            )
        service = "pause" if name == "homeassistant_pause_timer" else "cancel"
        return await self._call_entity_service(
            entity_id, service, expected_domain="timer"
        )

    async def _notify(self, args: dict[str, Any]) -> dict[str, Any]:
        """Send a persistent notification."""
        message = str(args.get("message") or "").strip()
        if not message:
            raise ValueError("message is required")
        title = str(args.get("title") or "").strip()
        service_data: dict[str, Any] = {"message": message}
        if title:
            service_data["title"] = title
        _LOGGER.info("MCP homeassistant_notify title=%s", title or None)
        await self._hass.services.async_call(
            "persistent_notification",
            "create",
            service_data,
            blocking=True,
        )
        return {
            "success": True,
            "delivered": "persistent_notification",
            "message": message,
        }

    def _system_info(self) -> dict[str, Any]:
        """Return basic Home Assistant system information."""
        from homeassistant.const import __version__ as ha_version

        config = getattr(self._hass, "config", None)
        states = self._hass.states.async_all()
        domains = {s.entity_id.split(".", 1)[0] for s in states}
        sun = self._hass.states.get("sun.sun")
        return {
            "version": ha_version,
            "location_name": getattr(config, "location_name", None),
            "language": getattr(config, "language", None),
            "country": getattr(config, "country", None),
            "time_zone": str(getattr(config, "time_zone", "") or "") or None,
            "entities_total": len(states),
            "domains_total": len(domains),
            "sun": (
                {
                    "state": sun.state,
                    "next_rising": sun.attributes.get("next_rising"),
                    "next_setting": sun.attributes.get("next_setting"),
                }
                if sun is not None
                else None
            ),
        }

    def _home_summary(self) -> dict[str, Any]:
        """Summarize the whole home in one read-only snapshot."""
        states = self._hass.states.async_all()

        def by_domain(domain: str):
            return [s for s in states if s.entity_id.startswith(f"{domain}.")]

        def names(items) -> list[str]:
            return [
                str(s.attributes.get("friendly_name") or s.entity_id) for s in items
            ]

        lights = by_domain("light")
        lights_on = [s for s in lights if s.state == "on"]
        locks = by_domain("lock")
        covers = by_domain("cover")
        climates = by_domain("climate")
        persons = by_domain("person")
        players = by_domain("media_player")
        timers = by_domain("timer")

        return {
            "lights": {
                "on": len(lights_on),
                "total": len(lights),
                "on_entities": names(lights_on),
            },
            "locks": {
                "locked": sum(1 for s in locks if s.state == "locked"),
                "unlocked": sum(1 for s in locks if s.state == "unlocked"),
                "total": len(locks),
            },
            "covers": {
                "open": sum(1 for s in covers if s.state == "open"),
                "closed": sum(1 for s in covers if s.state == "closed"),
                "total": len(covers),
            },
            "climates": [
                {
                    "entity_id": s.entity_id,
                    "state": s.state,
                    "hvac_mode": s.attributes.get("hvac_mode"),
                    "current_temperature": s.attributes.get("current_temperature"),
                    "target_temperature": s.attributes.get("temperature"),
                }
                for s in climates
            ],
            "people": {
                "home": names([s for s in persons if s.state == "home"]),
                "not_home": names([s for s in persons if s.state == "not_home"]),
            },
            "media_players": {
                "playing": sum(1 for s in players if s.state == "playing"),
                "paused": sum(1 for s in players if s.state == "paused"),
                "idle": sum(1 for s in players if s.state == "idle"),
                "playing_entities": names([s for s in players if s.state == "playing"]),
            },
            "timers": {
                "active": sum(1 for s in timers if s.state == "active"),
                "paused": sum(1 for s in timers if s.state == "paused"),
                "idle": sum(1 for s in timers if s.state == "idle"),
                "total": len(timers),
            },
        }

    def _find_entities(
        self,
        query: str,
        *,
        limit: int = 8,
        controllable_only: bool = False,
    ) -> list[dict[str, Any]]:
        """Find entities by accent-insensitive name, alias, area or entity_id."""
        query_norm = _normalize_entity_text(query)
        if not query_norm:
            return []

        tokens = query_norm.split()
        try:
            from homeassistant.helpers import area_registry as ar
            from homeassistant.helpers import entity_registry as er

            registry = er.async_get(self._hass)
            area_registry = ar.async_get(self._hass)
        except Exception:
            registry = None
            area_registry = None

        results: list[dict[str, Any]] = []
        for state in self._hass.states.async_all():
            domain = state.entity_id.split(".", 1)[0]
            if controllable_only and domain not in _CONTROLLABLE_DOMAINS:
                continue

            name = str(state.attributes.get("friendly_name") or "")
            entity_norm = _normalize_entity_text(state.entity_id)
            name_norm = _normalize_entity_text(name)
            alias_norm = ""
            area_name = ""
            if registry is not None:
                entry = registry.async_get(state.entity_id)
                if entry is not None:
                    aliases = getattr(entry, "aliases", []) or []
                    alias_norm = " ".join(
                        _normalize_entity_text(alias) for alias in aliases
                    )
                    area_id = _entry_area_id(self._hass, registry, entry)
                    if area_id and area_registry is not None:
                        area = area_registry.async_get_area(area_id)
                        area_name = _normalize_entity_text(area.name) if area else ""

            haystack = " ".join(
                part for part in (entity_norm, name_norm, alias_norm, area_name) if part
            )
            score = 0
            if query_norm in (name_norm, entity_norm):
                score = 100
            elif query_norm in name_norm:
                score = 90
            elif query_norm in entity_norm:
                score = 85
            elif query_norm in alias_norm or query_norm in area_name:
                score = 80
            elif tokens and all(token in haystack for token in tokens):
                score = 65
            else:
                matched = sum(1 for token in tokens if token in haystack)
                if matched >= max(2, len(tokens) - 1):
                    score = 45

            if not score:
                continue
            results.append(
                {
                    "entity_id": state.entity_id,
                    "name": name or state.entity_id,
                    "domain": domain,
                    "state": state.state,
                    "area": area_name or None,
                    "score": score,
                }
            )

        results.sort(key=lambda item: (-item["score"], item["entity_id"]))
        return results[: max(1, min(limit, 20))]

    def _find_entity_tool(self, args: dict[str, Any]) -> dict[str, Any]:
        """Handle homeassistant_find_entity."""
        query = str(args.get("query") or "").strip()
        if not query:
            raise ValueError("query is required")
        try:
            limit = int(args.get("limit") or 8)
        except (TypeError, ValueError):
            limit = 8
        matches = self._find_entities(query, limit=limit)
        return {"query": query, "count": len(matches), "matches": matches}

    def _get_state_by_name(self, args: dict[str, Any]) -> dict[str, Any]:
        """Handle homeassistant_get_state_by_name."""
        name = str(args.get("name") or "").strip()
        if not name:
            raise ValueError("name is required")
        matches = self._find_entities(name, limit=8)
        if not matches:
            return {"success": False, "reason": "not_found", "query": name}
        if len(matches) > 1 and not (
            matches[0]["score"] >= 90 and matches[1]["score"] < 70
        ):
            return {
                "success": False,
                "reason": "multiple_matches",
                "query": name,
                "matches": matches[:5],
            }
        match = matches[0]
        return {
            "success": True,
            "query": name,
            "match": match,
            "state": self._serialize_state(match["entity_id"]),
        }

    async def _turn_by_name(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        """Turn on/off/toggle the best entity matching a spoken name."""
        query = str(args.get("name") or "").strip()
        if not query:
            raise ValueError("name is required")
        action = {
            "homeassistant_turn_on_by_name": "on",
            "homeassistant_turn_off_by_name": "off",
            "homeassistant_toggle_by_name": "toggle",
        }[name]

        matches = [
            match
            for match in self._find_entities(query, limit=8, controllable_only=True)
            if _supports_action(match["domain"], action)
        ]
        if not matches:
            return {"success": False, "reason": "not_found", "query": query}
        if len(matches) > 1 and not (
            matches[0]["score"] >= 90 and matches[1]["score"] < 70
        ):
            return {
                "success": False,
                "reason": "multiple_matches",
                "query": query,
                "matches": matches[:5],
            }

        target = matches[0]
        service = _service_for_action(target["domain"], action)
        service_data: dict[str, Any] = {}
        if action == "on" and target["domain"] == "light":
            brightness = args.get("brightness")
            if brightness is not None:
                try:
                    brightness_value = int(brightness)
                except (TypeError, ValueError) as err:
                    raise ValueError("brightness must be an integer 0-100") from err
                if not 0 <= brightness_value <= 100:
                    raise ValueError("brightness must be between 0 and 100")
                service_data["brightness_pct"] = brightness_value

        result = await self._call_entity_service(
            target["entity_id"], service, service_data
        )
        result["query"] = query
        result["matched_name"] = target["name"]
        return result

    async def _get_weather(self, args: dict[str, Any]) -> dict[str, Any]:
        """Return current weather and an optional forecast."""
        entity_id = str(args.get("entity_id") or "").strip()
        if not entity_id:
            entity_id = next(
                (
                    state.entity_id
                    for state in self._hass.states.async_all()
                    if state.entity_id.startswith("weather.")
                ),
                "",
            )
        if not entity_id:
            return {"success": False, "reason": "no_weather_entity"}
        if not entity_id.startswith("weather."):
            raise ValueError("entity_id must be a weather entity")
        state = self._hass.states.get(entity_id)
        if state is None:
            return {
                "success": False,
                "reason": "weather_entity_not_found",
                "entity_id": entity_id,
            }

        attributes = state.attributes
        current_keys = (
            "temperature",
            "apparent_temperature",
            "dew_point",
            "humidity",
            "pressure",
            "wind_speed",
            "wind_bearing",
            "wind_gust_speed",
            "visibility",
            "uv_index",
            "cloud_coverage",
            "precipitation_unit",
            "temperature_unit",
            "pressure_unit",
            "wind_speed_unit",
            "visibility_unit",
        )
        current = {
            key: attributes.get(key)
            for key in current_keys
            if attributes.get(key) is not None
        }

        forecast_type = str(args.get("forecast") or "none").lower()
        forecast: list[dict[str, Any]] = []
        forecast_error: str | None = None
        if forecast_type in ("daily", "hourly"):
            try:
                limit = int(
                    args.get("limit") or (7 if forecast_type == "daily" else 12)
                )
            except (TypeError, ValueError):
                limit = 7 if forecast_type == "daily" else 12
            limit = max(1, min(limit, 24))
            try:
                response = await self._hass.services.async_call(
                    "weather",
                    "get_forecasts",
                    {"type": forecast_type},
                    target={"entity_id": entity_id},
                    blocking=True,
                    return_response=True,
                )
                payload = (response or {}).get(entity_id, {})
                forecast = list(payload.get("forecast") or [])[:limit]
            except Exception as err:
                forecast_error = str(err)

        result: dict[str, Any] = {
            "success": True,
            "entity_id": entity_id,
            "name": attributes.get("friendly_name") or entity_id,
            "state": state.state,
            "current": current,
            "forecast_type": forecast_type,
            "forecast": forecast,
        }
        if forecast_error:
            result["forecast_error"] = forecast_error
        return result

    def _lunar_date(self, args: dict[str, Any]) -> dict[str, Any]:
        """Convert a solar date (default today) to the Vietnamese lunar date."""
        from datetime import datetime

        from homeassistant.util import dt as dt_util

        from .lunar import solar_info

        raw = str(args.get("date") or "").strip()
        if raw:
            parsed = None
            for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
                try:
                    parsed = datetime.strptime(raw, fmt).date()
                    break
                except ValueError:
                    continue
            if parsed is None:
                raise ValueError("date must be YYYY-MM-DD or DD/MM/YYYY")
        else:
            parsed = dt_util.now().date()

        if not 1800 <= parsed.year <= 2199:
            raise ValueError("date year must be between 1800 and 2199")
        try:
            return {
                "success": True,
                **solar_info(parsed.day, parsed.month, parsed.year),
            }
        except ValueError as err:
            return {"success": False, "reason": "invalid_date", "error": str(err)}

    def _lunar_to_solar(self, args: dict[str, Any]) -> dict[str, Any]:
        """Convert a Vietnamese lunar date to a solar date."""
        from .lunar import lunar_info

        try:
            day = int(args.get("day"))
            month = int(args.get("month"))
            year = int(args.get("year"))
        except (TypeError, ValueError) as err:
            raise ValueError("day, month and year are required integers") from err
        leap = bool(args.get("leap", False))
        if not 1 <= day <= 30:
            raise ValueError("day must be between 1 and 30")
        if not 1 <= month <= 12:
            raise ValueError("month must be between 1 and 12")
        if not 1800 <= year <= 2199:
            raise ValueError("year must be between 1800 and 2199")
        info = lunar_info(day, month, year, leap)
        if info is None:
            return {
                "success": False,
                "reason": "invalid_lunar_date",
                "lunar": {"day": day, "month": month, "year": year, "leap": leap},
            }
        return {"success": True, **info}

    def _get_states(self, args: dict[str, Any]) -> dict[str, Any]:
        """Return current states for the requested entities."""
        raw_ids = args.get("entity_ids") or args.get("entity_id")
        if isinstance(raw_ids, str):
            entity_ids = [raw_ids]
        elif isinstance(raw_ids, list):
            entity_ids = [str(item) for item in raw_ids if item]
        else:
            entity_ids = []
        if not entity_ids:
            raise ValueError("entity_ids is required")
        return {"states": [self._serialize_state(eid) for eid in entity_ids]}

    def _list_entities(self, args: dict[str, Any]) -> dict[str, Any]:
        """List entities, optionally filtered by domain."""
        domain = str(args.get("domain") or "").strip()
        try:
            limit = int(args.get("limit") or 200)
        except (TypeError, ValueError):
            limit = 200
        limit = max(1, min(limit, 500))

        entities: list[dict[str, Any]] = []
        total = 0
        for state in self._hass.states.async_all():
            state_domain = state.entity_id.split(".", 1)[0]
            if domain == "light":
                # Many installs expose lights as switches (e.g. a smart
                # relay named "Đèn nhà tắm"). Include switch entities that
                # look like lights so the agent can find them.
                if state_domain != "light" and not (
                    state_domain == "switch" and _is_light_like(state)
                ):
                    continue
            elif domain and state_domain != domain:
                continue
            total += 1
            if len(entities) < limit:
                entities.append(
                    {
                        "entity_id": state.entity_id,
                        "domain": state_domain,
                        "state": state.state,
                        "friendly_name": state.attributes.get("friendly_name"),
                    }
                )
        return {
            "entities": entities,
            "total": total,
            "truncated": total > len(entities),
        }

    def _get_areas(self, args: dict[str, Any]) -> dict[str, Any]:
        """List areas with optional devices/entities."""
        from homeassistant.helpers import area_registry as ar
        from homeassistant.helpers import device_registry as dr
        from homeassistant.helpers import entity_registry as er

        include_devices = bool(args.get("include_devices", False))
        include_entities = bool(args.get("include_entities", False))

        area_registry = ar.async_get(self._hass)
        device_registry = dr.async_get(self._hass)
        entity_registry = er.async_get(self._hass)

        areas: list[dict[str, Any]] = []
        area_items = getattr(area_registry, "areas", {})
        for area in list(area_items.values()):
            entry: dict[str, Any] = {"area_id": area.area_id, "name": area.name}
            if include_devices:
                entry["devices"] = [
                    {"device_id": device.id, "name": device.name}
                    for device in dr.async_entries_for_area(
                        device_registry, area.area_id
                    )
                ]
            if include_entities:
                entry["entities"] = [
                    {
                        "entity_id": entity.entity_id,
                        "state": (
                            state_obj.state
                            if (state_obj := self._hass.states.get(entity.entity_id))
                            else None
                        ),
                    }
                    for entity in entity_registry.entities.values()
                    if _entry_area_id(self._hass, entity_registry, entity)
                    == area.area_id
                ]
            areas.append(entry)
        return {"areas": areas}

    def _list_cameras(self, args: dict[str, Any]) -> dict[str, Any]:
        """List camera entities with friendly names and areas."""
        from homeassistant.helpers import area_registry as ar
        from homeassistant.helpers import entity_registry as er

        area_filter = str(args.get("area_id") or "").strip().casefold()
        entity_registry = area_registry = None
        try:
            entity_registry = er.async_get(self._hass)
            area_registry = ar.async_get(self._hass)
        except Exception:
            entity_registry = area_registry = None

        cameras: list[dict[str, Any]] = []
        for state in self._hass.states.async_all():
            if not state.entity_id.startswith("camera."):
                continue
            area_id: str | None = None
            area_name: str | None = None
            if entity_registry is not None:
                entry = entity_registry.async_get(state.entity_id)
                if entry is not None:
                    area_id = _entry_area_id(self._hass, entity_registry, entry)
                    if area_id and area_registry is not None:
                        area = area_registry.async_get_area(area_id)
                        area_name = area.name if area is not None else None
            if area_filter and area_filter not in {
                (area_id or "").casefold(),
                (area_name or "").casefold(),
            }:
                continue
            cameras.append(
                {
                    "entity_id": state.entity_id,
                    "friendly_name": state.attributes.get("friendly_name"),
                    "state": state.state,
                    "area_id": area_id,
                    "area_name": area_name,
                }
            )
        return {"cameras": cameras, "total": len(cameras)}

    async def _describe_camera(self, args: dict[str, Any]) -> dict[str, Any]:
        """Snapshot a camera and return the image as an MCP image block."""
        entity_id = str(args.get("entity_id") or "").strip()
        if not entity_id.startswith("camera."):
            raise ValueError(
                "entity_id must be a camera entity, e.g. camera.living_room"
            )
        prompt = str(
            args.get("prompt") or "Describe what you see in this image."
        ).strip()

        _LOGGER.info("MCP homeassistant_describe_camera %s", entity_id)
        content_type, image_bytes = await _fetch_camera_image(self._hass, entity_id)
        if not image_bytes:
            raise ValueError(f"Camera {entity_id} returned no image")

        encoded, mime_type = await self._hass.async_add_executor_job(
            _encode_image, image_bytes, content_type
        )

        friendly_name = entity_id
        state = self._hass.states.get(entity_id)
        if state is not None:
            friendly_name = str(state.attributes.get("friendly_name") or entity_id)

        context = (
            f"Image from camera {entity_id} ({friendly_name}). "
            f"User request: {prompt} "
            "Describe the image in Vietnamese: mention people, animals, "
            "objects, activities, and anything unusual."
        )
        return {
            "content": [
                {"type": "text", "text": context},
                {
                    "type": "image",
                    "data": base64.b64encode(encoded).decode("ascii"),
                    "mimeType": mime_type,
                },
            ],
            "isError": False,
        }

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _serialize_state(self, entity_id: str) -> dict[str, Any]:
        """Serialize one entity state for a tool result."""
        state = self._hass.states.get(entity_id)
        if state is None:
            return {"entity_id": entity_id, "state": None, "error": "not found"}
        return {
            "entity_id": state.entity_id,
            "state": state.state,
            "attributes": dict(state.attributes),
        }

    def _target_entity_ids(self, target: dict[str, Any] | None) -> list[str]:
        """Resolve a service target to concrete entity IDs."""
        if not target:
            return []

        entity_ids = _normalize_id_list(target.get("entity_id"))
        if entity_ids:
            return entity_ids

        if target.get("device_id"):
            from homeassistant.helpers import entity_registry as er

            registry = er.async_get(self._hass)
            return [
                entry.entity_id
                for device_id in _normalize_id_list(target.get("device_id"))
                for entry in er.async_entries_for_device(registry, device_id)
                if entry.disabled_by is None
            ]

        if target.get("area_id"):
            from homeassistant.helpers import entity_registry as er

            registry = er.async_get(self._hass)
            area_ids = set(_normalize_id_list(target.get("area_id")))
            return [
                entry.entity_id
                for entry in registry.entities.values()
                if entry.disabled_by is None
                and _entry_area_id(self._hass, registry, entry) in area_ids
            ]

        return []


def _normalize_id_list(value: Any) -> list[str]:
    """Normalize a string/list ID value to a list of strings."""
    if isinstance(value, str) and value:
        return [value]
    if isinstance(value, list):
        return [str(item) for item in value if item]
    return []


def _format_timer_duration(duration: Any) -> Any:
    """Normalize a timer duration to an HA time_period string/dict."""
    if isinstance(duration, bool):
        raise ValueError("duration must be seconds or an HH:MM:SS string")
    if isinstance(duration, (int, float)):
        total_seconds = max(0, round(duration))
        hours, remainder = divmod(total_seconds, 3600)
        minutes, seconds = divmod(remainder, 60)
        return f"{hours:02d}:{minutes:02d}:{seconds:02d}"
    if isinstance(duration, str) and duration.strip():
        return duration.strip()
    if isinstance(duration, dict) and duration:
        return duration
    raise ValueError("duration must be seconds, an HH:MM:SS string, or an object")


def _entry_area_id(hass: HomeAssistant, registry: Any, entry: Any) -> str | None:
    """Return the effective area ID for an entity registry entry."""
    from homeassistant.helpers import entity_registry as er

    getter = getattr(er, "async_get_effective_area_id", None)
    if getter is not None:
        try:
            return getter(hass, entry)
        except Exception:
            pass
    return getattr(entry, "area_id", None)


async def _fetch_camera_image(hass: HomeAssistant, entity_id: str) -> tuple[str, bytes]:
    """Fetch one snapshot from a camera entity.

    Handles both the current ``Image`` return type and the legacy
    ``(content_type, bytes)`` tuple across HA versions.
    """
    from homeassistant.components import camera as camera_component

    image = await camera_component.async_get_image(
        hass, entity_id, timeout=15, width=1280
    )
    if hasattr(image, "content"):
        return str(image.content_type or "image/jpeg"), bytes(image.content)
    content_type, content = image  # type: ignore[misc]
    return str(content_type or "image/jpeg"), bytes(content)


def _encode_image(data: bytes, content_type: str) -> tuple[bytes, str]:
    """Downscale an image to JPEG for the MCP image block (executor-safe)."""
    mime_type = content_type if content_type.startswith("image/") else "image/jpeg"
    try:
        from PIL import Image as PILImage

        image = PILImage.open(io.BytesIO(data))
        image.load()
        if image.mode not in ("RGB", "L"):
            image = image.convert("RGB")
        image.thumbnail((1280, 1280))
        buffer = io.BytesIO()
        image.save(buffer, format="JPEG", quality=82)
        return buffer.getvalue(), "image/jpeg"
    except Exception:
        _LOGGER.debug("Could not re-encode camera image; sending original")
        return data, mime_type
