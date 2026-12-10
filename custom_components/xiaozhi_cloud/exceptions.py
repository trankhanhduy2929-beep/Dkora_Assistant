"""Exceptions for the Xiaozhi Cloud integration."""

from __future__ import annotations


class XiaozhiError(Exception):
    """Base error for the integration."""


class XiaozhiConnectionError(XiaozhiError):
    """The WebSocket connection is unavailable."""


class XiaozhiAuthError(XiaozhiError):
    """The cloud rejected the device credentials."""


class XiaozhiRequestError(XiaozhiError):
    """A request failed or timed out."""
