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
            "For lights you may also pass brightness (0-100 percent)."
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
        "description": "Turn off a device by its entity_id, e.g. a light or switch.",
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
        "description": "Toggle a device on or off by its entity_id.",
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
            "not know yet. Optionally filter by domain such as light or sensor."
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
]


TOOL_SKILLS: dict[str, str] = {
    "homeassistant_call_service": "home",
    "homeassistant_turn_on": "home",
    "homeassistant_turn_off": "home",
    "homeassistant_toggle": "home",
    "homeassistant_get_states": "home",
    "homeassistant_list_entities": "home",
    "homeassistant_get_areas": "home",
    "homeassistant_list_cameras": "camera",
    "homeassistant_describe_camera": "camera",
}
"""Tool name -> skill pack that enables it."""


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
            elif name == "homeassistant_get_states":
                data = self._get_states(arguments)
            elif name == "homeassistant_list_entities":
                data = self._list_entities(arguments)
            elif name == "homeassistant_get_areas":
                data = self._get_areas(arguments)
            elif name == "homeassistant_list_cameras":
                data = self._list_cameras(arguments)
            elif name == "homeassistant_describe_camera":
                data = await self._describe_camera(arguments)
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
            if domain and not state.entity_id.startswith(f"{domain}."):
                continue
            total += 1
            if len(entities) < limit:
                entities.append(
                    {
                        "entity_id": state.entity_id,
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
