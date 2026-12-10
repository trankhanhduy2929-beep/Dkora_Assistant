"""Tests for OTA response parsing."""

from __future__ import annotations

import pytest

from custom_components.xiaozhi_cloud.models import OTAState
from custom_components.xiaozhi_cloud.ota import OTAError, XiaozhiOTAClient


def test_parse_activation() -> None:
    """An unbound device returns a code and keeps test credentials."""
    result = XiaozhiOTAClient._parse_response(
        {
            "websocket": {
                "url": "wss://api.tenclass.net/xiaozhi/v1/",
                "token": "test-token",
            },
            "activation": {
                "code": "123456",
                "message": "xiaozhi.me\n123456",
                "challenge": "challenge",
                "timeout_ms": 300000,
            },
        }
    )
    assert result.state is OTAState.PENDING
    assert result.code == "123456"
    assert result.config is not None
    assert result.config.access_token == "test-token"


def test_parse_activated() -> None:
    """A bound device returns usable credentials."""
    result = XiaozhiOTAClient._parse_response(
        {
            "websocket": {
                "url": "wss://api.tenclass.net/xiaozhi/v1/",
                "token": "real-token",
            }
        }
    )
    assert result.state is OTAState.ACTIVATED
    assert result.is_activated is True
    assert result.config is not None
    assert result.config.access_token == "real-token"


def test_empty_token_raises() -> None:
    """An empty token means the device is not authorised."""
    with pytest.raises(OTAError, match="empty WebSocket token"):
        XiaozhiOTAClient._parse_response(
            {
                "websocket": {
                    "url": "wss://api.tenclass.net/xiaozhi/v1/",
                    "token": "",
                }
            }
        )


def test_unexpected_response_raises() -> None:
    """Unknown payloads are rejected clearly."""
    with pytest.raises(OTAError, match="Unexpected OTA response keys"):
        XiaozhiOTAClient._parse_response({"foo": "bar"})
    with pytest.raises(OTAError, match="Invalid OTA response type"):
        XiaozhiOTAClient._parse_response([])


def test_invalid_timeout_uses_default() -> None:
    """A bad timeout field falls back to the default."""
    result = XiaozhiOTAClient._parse_response(
        {
            "websocket": {"url": "wss://example", "token": "t"},
            "activation": {"code": "123456", "timeout_ms": -1},
        }
    )
    assert result.timeout_ms == 300000


def test_short_code_is_logged_but_accepted() -> None:
    """Non-standard code shapes do not crash the flow."""
    result = XiaozhiOTAClient._parse_response(
        {
            "websocket": {"url": "wss://example", "token": "t"},
            "activation": {"code": "ABC"},
        }
    )
    assert result.code == "ABC"
