"""Tests for the MCP tool handler (HA control + camera tools)."""

from __future__ import annotations

import base64
import json
from types import SimpleNamespace
from typing import Any

import pytest

from custom_components.xiaozhi_cloud import mcp_handler
from custom_components.xiaozhi_cloud.mcp_handler import MCPHandler


class FakeServices:
    """Records service calls instead of executing them."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def async_call(
        self,
        domain,
        service,
        service_data=None,
        target=None,
        blocking=False,
        return_response=False,
    ):
        self.calls.append(
            {
                "domain": domain,
                "service": service,
                "service_data": service_data,
                "target": target,
                "blocking": blocking,
                "return_response": return_response,
            }
        )
        if domain == "weather" and return_response:
            return {
                "weather.home": {
                    "forecast": [
                        {
                            "datetime": "2026-12-10T00:00:00+07:00",
                            "temperature": 30,
                            "condition": "sunny",
                        }
                    ]
                }
            }


class FakeStates:
    """Minimal state machine stand-in."""

    def __init__(self, states: dict[str, Any] | None = None) -> None:
        self._states = states or {}

    def get(self, entity_id: str):
        return self._states.get(entity_id)

    def async_all(self):
        return list(self._states.values())


def _fake_state(entity_id: str, state: str, **attrs: Any):
    return SimpleNamespace(
        entity_id=entity_id,
        state=state,
        attributes={"friendly_name": entity_id.split(".")[-1].title(), **attrs},
    )


def _make_hass(states: dict[str, Any] | None = None):
    async def _run(func, *args):
        return func(*args)

    return SimpleNamespace(
        services=FakeServices(),
        states=FakeStates(states),
        async_add_executor_job=_run,
    )


async def test_initialize_and_notification() -> None:
    """Initialize returns server info; notifications get no response."""
    handler = MCPHandler(_make_hass())  # type: ignore[arg-type]
    response = await handler.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2024-11-05"},
        }
    )
    assert response is not None
    assert response["result"]["serverInfo"]["name"] == "Home Assistant Xiaozhi Cloud"

    assert (
        await handler.handle_request(
            {"jsonrpc": "2.0", "method": "notifications/initialized"}
        )
        is None
    )


async def test_tools_list_includes_control_and_camera() -> None:
    """The advertised tools cover device control and cameras."""
    handler = MCPHandler(_make_hass())  # type: ignore[arg-type]
    response = await handler.handle_request(
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}
    )
    names = {tool["name"] for tool in response["result"]["tools"]}  # type: ignore[index]
    assert "homeassistant_call_service" in names
    assert "homeassistant_describe_camera" in names
    assert "homeassistant_list_cameras" in names


async def test_call_service_executes_and_returns_state() -> None:
    """homeassistant_call_service calls the service and reports states."""
    hass = _make_hass(
        {"light.kitchen": _fake_state("light.kitchen", "off", brightness=128)}
    )
    handler = MCPHandler(hass)  # type: ignore[arg-type]
    response = await handler.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "homeassistant_call_service",
                "arguments": {
                    "domain": "light",
                    "service": "turn_on",
                    "target": {"entity_id": "light.kitchen"},
                },
            },
        }
    )
    assert response["result"]["isError"] is False  # type: ignore[index]
    assert hass.services.calls[0]["domain"] == "light"  # type: ignore[attr-defined]
    assert hass.services.calls[0]["blocking"] is True  # type: ignore[attr-defined]
    payload = json.loads(response["result"]["content"][0]["text"])  # type: ignore[index]
    assert payload["success"] is True
    assert payload["states"][0]["entity_id"] == "light.kitchen"


async def test_call_service_blocks_dangerous_services() -> None:
    """Restarting HA through the cloud agent is refused."""
    hass = _make_hass()
    handler = MCPHandler(hass)  # type: ignore[arg-type]
    response = await handler.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {
                "name": "homeassistant_call_service",
                "arguments": {"domain": "homeassistant", "service": "restart"},
            },
        }
    )
    assert response["result"]["isError"] is True  # type: ignore[index]
    assert hass.services.calls == []  # type: ignore[attr-defined]


async def test_unknown_tool_is_error_result() -> None:
    """Unknown tools return an isError result instead of raising."""
    handler = MCPHandler(_make_hass())  # type: ignore[arg-type]
    response = await handler.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {"name": "does_not_exist", "arguments": {}},
        }
    )
    assert response["result"]["isError"] is True  # type: ignore[index]
    assert "Unknown tool" in response["result"]["content"][0]["text"]  # type: ignore[index]


async def test_disabled_skill_hides_tools_and_refuses_calls() -> None:
    """Disabling a skill removes its tools and refuses executions."""
    runtime = SimpleNamespace(skill_home_enabled=False, skill_camera_enabled=True)
    hass = _make_hass({"light.kitchen": _fake_state("light.kitchen", "off")})
    handler = MCPHandler(hass, runtime)  # type: ignore[arg-type]

    listed = await handler.handle_request(
        {"jsonrpc": "2.0", "id": 20, "method": "tools/list"}
    )
    names = {tool["name"] for tool in listed["result"]["tools"]}  # type: ignore[index]
    assert "homeassistant_call_service" not in names
    assert "homeassistant_turn_on" not in names
    assert "homeassistant_describe_camera" in names

    called = await handler.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 21,
            "method": "tools/call",
            "params": {
                "name": "homeassistant_turn_on",
                "arguments": {"entity_id": "light.kitchen"},
            },
        }
    )
    assert called["result"]["isError"] is True  # type: ignore[index]
    assert "disabled" in called["result"]["content"][0]["text"]  # type: ignore[index]
    assert hass.services.calls == []  # type: ignore[attr-defined]


async def test_turn_tools_call_domain_service() -> None:
    """turn_on/off/toggle resolve the entity domain and call its service."""
    hass = _make_hass({"light.kitchen": _fake_state("light.kitchen", "off")})
    handler = MCPHandler(hass)  # type: ignore[arg-type]

    for tool_name, _expected_service in (
        ("homeassistant_turn_on", "turn_on"),
        ("homeassistant_turn_off", "turn_off"),
        ("homeassistant_toggle", "toggle"),
    ):
        response = await handler.handle_request(
            {
                "jsonrpc": "2.0",
                "id": 10,
                "method": "tools/call",
                "params": {
                    "name": tool_name,
                    "arguments": {"entity_id": "light.kitchen"},
                },
            }
        )
        assert response["result"]["isError"] is False  # type: ignore[index]

    calls = hass.services.calls  # type: ignore[attr-defined]
    assert [call["service"] for call in calls] == ["turn_on", "turn_off", "toggle"]
    assert all(call["domain"] == "light" for call in calls)
    assert all(call["target"] == {"entity_id": "light.kitchen"} for call in calls)


async def test_turn_on_light_with_brightness() -> None:
    """turn_on passes brightness_pct for light entities."""
    hass = _make_hass({"light.kitchen": _fake_state("light.kitchen", "off")})
    handler = MCPHandler(hass)  # type: ignore[arg-type]
    response = await handler.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 11,
            "method": "tools/call",
            "params": {
                "name": "homeassistant_turn_on",
                "arguments": {"entity_id": "light.kitchen", "brightness": 40},
            },
        }
    )
    assert response["result"]["isError"] is False  # type: ignore[index]
    assert hass.services.calls[0]["service_data"] == {"brightness_pct": 40}  # type: ignore[attr-defined]


async def test_describe_camera_returns_image_block(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """describe_camera returns text context plus a base64 image block."""
    fake_bytes = b"\xff\xd8\xff\xe0fake-jpeg-data"

    async def _fake_fetch(hass, entity_id):
        return "image/jpeg", fake_bytes

    monkeypatch.setattr(mcp_handler, "_fetch_camera_image", _fake_fetch)

    hass = _make_hass(
        {"camera.living_room": _fake_state("camera.living_room", "streaming")}
    )
    handler = MCPHandler(hass)  # type: ignore[arg-type]
    response = await handler.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 6,
            "method": "tools/call",
            "params": {
                "name": "homeassistant_describe_camera",
                "arguments": {
                    "entity_id": "camera.living_room",
                    "prompt": "Có ai trong phòng không?",
                },
            },
        }
    )
    result = response["result"]  # type: ignore[index]
    assert result["isError"] is False
    text_block, image_block = result["content"]
    assert "camera.living_room" in text_block["text"]
    assert image_block["type"] == "image"
    assert base64.b64decode(image_block["data"]) == fake_bytes


async def test_describe_camera_rejects_non_camera() -> None:
    """describe_camera requires a camera entity."""
    handler = MCPHandler(_make_hass())  # type: ignore[arg-type]
    response = await handler.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 7,
            "method": "tools/call",
            "params": {
                "name": "homeassistant_describe_camera",
                "arguments": {"entity_id": "light.kitchen"},
            },
        }
    )
    assert response["result"]["isError"] is True  # type: ignore[index]


async def test_list_cameras_and_get_states() -> None:
    """list_cameras discovers cameras; get_states returns their state."""
    hass = _make_hass(
        {
            "camera.living_room": _fake_state("camera.living_room", "streaming"),
            "light.kitchen": _fake_state("light.kitchen", "on"),
        }
    )
    handler = MCPHandler(hass)  # type: ignore[arg-type]

    response = await handler.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 8,
            "method": "tools/call",
            "params": {"name": "homeassistant_list_cameras", "arguments": {}},
        }
    )
    payload = json.loads(response["result"]["content"][0]["text"])  # type: ignore[index]
    assert [c["entity_id"] for c in payload["cameras"]] == ["camera.living_room"]

    response = await handler.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 9,
            "method": "tools/call",
            "params": {
                "name": "homeassistant_get_states",
                "arguments": {"entity_ids": ["light.kitchen", "camera.missing"]},
            },
        }
    )
    payload = json.loads(response["result"]["content"][0]["text"])  # type: ignore[index]
    assert payload["states"][0]["state"] == "on"
    assert payload["states"][1]["state"] is None


async def test_media_climate_and_timer_tools() -> None:
    """Media, climate, and timer tools call their domain services."""
    hass = _make_hass(
        {
            "media_player.speaker": _fake_state("media_player.speaker", "idle"),
            "climate.living_room": _fake_state("climate.living_room", "heat"),
            "timer.cooking": _fake_state("timer.cooking", "idle"),
        }
    )
    handler = MCPHandler(hass)  # type: ignore[arg-type]

    async def call(name: str, arguments: dict):
        return await handler.handle_request(
            {
                "jsonrpc": "2.0",
                "id": 10,
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments},
            }
        )

    response = await call(
        "homeassistant_media_set_volume",
        {"entity_id": "media_player.speaker", "volume_percent": 40},
    )
    assert response["result"]["isError"] is False  # type: ignore[index]

    response = await call(
        "homeassistant_climate_set_temperature",
        {"entity_id": "climate.living_room", "temperature": 24},
    )
    assert response["result"]["isError"] is False  # type: ignore[index]

    response = await call(
        "homeassistant_start_timer",
        {"entity_id": "timer.cooking", "duration": 300},
    )
    assert response["result"]["isError"] is False  # type: ignore[index]

    calls = hass.services.calls  # type: ignore[attr-defined]
    assert [c["service"] for c in calls] == ["volume_set", "set_temperature", "start"]
    assert calls[0]["service_data"] == {"volume_level": 0.4}
    assert calls[1]["service_data"] == {"temperature": 24.0}
    assert calls[2]["service_data"] == {"duration": "00:05:00"}


async def test_media_tool_rejects_wrong_domain() -> None:
    """Media tools require a media_player entity."""
    hass = _make_hass({"light.kitchen": _fake_state("light.kitchen", "off")})
    handler = MCPHandler(hass)  # type: ignore[arg-type]
    response = await handler.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 11,
            "method": "tools/call",
            "params": {
                "name": "homeassistant_media_pause",
                "arguments": {"entity_id": "light.kitchen"},
            },
        }
    )
    assert response["result"]["isError"] is True  # type: ignore[index]
    assert hass.services.calls == []  # type: ignore[attr-defined]


async def test_automation_notify_system_and_summary_tools() -> None:
    """Automations, notify, system info, and home summary tools work."""
    hass = _make_hass(
        {
            "light.kitchen": _fake_state("light.kitchen", "on"),
            "light.bedroom": _fake_state("light.bedroom", "off"),
            "lock.front_door": _fake_state("lock.front_door", "locked"),
            "person.dad": _fake_state("person.dad", "home"),
            "script.movie_night": _fake_state("script.movie_night", "off"),
        }
    )
    hass.config = SimpleNamespace(  # type: ignore[attr-defined]
        location_name="Home",
        language="vi",
        country="VN",
        time_zone="Asia/Ho_Chi_Minh",
    )
    handler = MCPHandler(hass)  # type: ignore[arg-type]

    async def call(name: str, arguments: dict | None = None):
        resp = await handler.handle_request(
            {
                "jsonrpc": "2.0",
                "id": 12,
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments or {}},
            }
        )
        assert resp["result"]["isError"] is False, resp  # type: ignore[index]
        return json.loads(resp["result"]["content"][0]["text"])  # type: ignore[index]

    payload = await call(
        "homeassistant_run_script",
        {"entity_id": "script.movie_night", "variables": {"scene": "movie"}},
    )
    assert payload["success"] is True

    payload = await call("homeassistant_notify", {"message": "Đèn đã tắt"})
    assert payload["delivered"] == "persistent_notification"

    payload = await call("homeassistant_get_system_info")
    assert payload["location_name"] == "Home"
    assert payload["entities_total"] == 5

    payload = await call("homeassistant_home_summary")
    assert payload["lights"]["on"] == 1
    assert payload["locks"]["locked"] == 1
    assert payload["people"]["home"] == ["Dad"]


async def test_find_entity_matches_vietnamese_name() -> None:
    """Accent-insensitive search finds a switch named Đèn nhà tắm."""
    hass = _make_hass(
        {
            "switch.den_nha_tam": _fake_state(
                "switch.den_nha_tam", "off", friendly_name="Đèn nhà tắm"
            ),
            "light.bedroom": _fake_state(
                "light.bedroom", "on", friendly_name="Đèn phòng ngủ"
            ),
        }
    )
    handler = MCPHandler(hass)  # type: ignore[arg-type]
    response = await handler.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 30,
            "method": "tools/call",
            "params": {
                "name": "homeassistant_find_entity",
                "arguments": {"query": "đèn nhà tắm"},
            },
        }
    )
    payload = json.loads(response["result"]["content"][0]["text"])  # type: ignore[index]
    assert payload["count"] >= 1
    assert payload["matches"][0]["entity_id"] == "switch.den_nha_tam"


async def test_turn_on_by_name_switch() -> None:
    """By-name control resolves switch.den_nha_tam and calls switch.turn_on."""
    hass = _make_hass(
        {
            "switch.den_nha_tam": _fake_state(
                "switch.den_nha_tam", "off", friendly_name="Đèn nhà tắm"
            ),
        }
    )
    handler = MCPHandler(hass)  # type: ignore[arg-type]
    response = await handler.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 31,
            "method": "tools/call",
            "params": {
                "name": "homeassistant_turn_on_by_name",
                "arguments": {"name": "đèn nhà tắm"},
            },
        }
    )
    assert response["result"]["isError"] is False  # type: ignore[index]
    calls = hass.services.calls  # type: ignore[attr-defined]
    assert calls[0]["domain"] == "switch"
    assert calls[0]["service"] == "turn_on"
    assert calls[0]["target"] == {"entity_id": "switch.den_nha_tam"}


async def test_turn_on_by_name_ambiguous_does_not_act() -> None:
    """Ambiguous names return candidates instead of switching something."""
    hass = _make_hass(
        {
            "switch.den_nha_tam": _fake_state(
                "switch.den_nha_tam", "off", friendly_name="Đèn nhà tắm"
            ),
            "switch.den_nha_tam_2": _fake_state(
                "switch.den_nha_tam_2", "off", friendly_name="Đèn nhà tắm 2"
            ),
        }
    )
    handler = MCPHandler(hass)  # type: ignore[arg-type]
    response = await handler.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 32,
            "method": "tools/call",
            "params": {
                "name": "homeassistant_turn_on_by_name",
                "arguments": {"name": "đèn nhà tắm"},
            },
        }
    )
    payload = json.loads(response["result"]["content"][0]["text"])  # type: ignore[index]
    assert payload["success"] is False
    assert payload["reason"] == "multiple_matches"
    assert len(payload["matches"]) >= 2
    assert hass.services.calls == []  # type: ignore[attr-defined]


async def test_list_light_includes_light_like_switch() -> None:
    """A switch whose name looks like a light appears in domain=light."""
    hass = _make_hass(
        {
            "switch.den_nha_tam": _fake_state(
                "switch.den_nha_tam", "off", friendly_name="Đèn nhà tắm"
            ),
            "switch.coffee": _fake_state(
                "switch.coffee", "off", friendly_name="Máy cà phê"
            ),
            "light.bedroom": _fake_state(
                "light.bedroom", "on", friendly_name="Đèn phòng ngủ"
            ),
        }
    )
    handler = MCPHandler(hass)  # type: ignore[arg-type]
    response = await handler.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 33,
            "method": "tools/call",
            "params": {
                "name": "homeassistant_list_entities",
                "arguments": {"domain": "light"},
            },
        }
    )
    payload = json.loads(response["result"]["content"][0]["text"])  # type: ignore[index]
    ids = {entity["entity_id"] for entity in payload["entities"]}
    assert "switch.den_nha_tam" in ids
    assert "light.bedroom" in ids
    assert "switch.coffee" not in ids


async def test_weather_tool_current_and_forecast() -> None:
    """The weather tool returns current conditions and a daily forecast."""
    hass = _make_hass(
        {
            "weather.home": _fake_state(
                "weather.home",
                "sunny",
                friendly_name="Thời tiết nhà",
                temperature=30,
                humidity=65,
                wind_speed=5,
            )
        }
    )
    handler = MCPHandler(hass)  # type: ignore[arg-type]
    response = await handler.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 40,
            "method": "tools/call",
            "params": {
                "name": "homeassistant_get_weather",
                "arguments": {"entity_id": "weather.home", "forecast": "daily"},
            },
        }
    )
    payload = json.loads(response["result"]["content"][0]["text"])  # type: ignore[index]
    assert payload["success"] is True
    assert payload["current"]["temperature"] == 30
    assert payload["current"]["humidity"] == 65
    assert payload["forecast"][0]["temperature"] == 30


async def test_lunar_tools() -> None:
    """Lunar tools convert both directions and include Can-Chi."""
    handler = MCPHandler(_make_hass())  # type: ignore[arg-type]

    response = await handler.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 41,
            "method": "tools/call",
            "params": {
                "name": "homeassistant_lunar_date",
                "arguments": {"date": "2024-09-17"},
            },
        }
    )
    payload = json.loads(response["result"]["content"][0]["text"])  # type: ignore[index]
    assert payload["lunar"]["day"] == 15
    assert payload["lunar"]["month"] == 8
    assert payload["can_chi"]["year"] == "Giáp Thìn"

    response = await handler.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 42,
            "method": "tools/call",
            "params": {
                "name": "homeassistant_lunar_to_solar",
                "arguments": {"day": 15, "month": 8, "year": 2024},
            },
        }
    )
    payload = json.loads(response["result"]["content"][0]["text"])  # type: ignore[index]
    assert payload["solar_date"] == "2024-09-17"


async def test_weather_and_lunar_skills_can_be_disabled() -> None:
    """Weather and lunar tools disappear when their skill is off."""
    runtime = SimpleNamespace(
        skill_home_enabled=True,
        skill_camera_enabled=True,
        skill_weather_enabled=False,
        skill_lunar_enabled=False,
    )
    handler = MCPHandler(_make_hass(), runtime=runtime)  # type: ignore[arg-type]
    response = await handler.handle_request(
        {"jsonrpc": "2.0", "id": 43, "method": "tools/list"}
    )
    names = {tool["name"] for tool in response["result"]["tools"]}  # type: ignore[index]
    assert "homeassistant_get_weather" not in names
    assert "homeassistant_lunar_date" not in names
    assert "homeassistant_lunar_to_solar" not in names

    refusal = await handler.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 44,
            "method": "tools/call",
            "params": {
                "name": "homeassistant_get_weather",
                "arguments": {"entity_id": "weather.home"},
            },
        }
    )
    assert refusal["result"]["isError"] is True  # type: ignore[index]
    assert "disabled" in refusal["result"]["content"][0]["text"]  # type: ignore[index]
