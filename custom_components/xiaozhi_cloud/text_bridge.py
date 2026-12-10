"""Resolve a secondary TTS engine used for typed-text chat.

The official Xiaozhi cloud rejects long text via listen/detect, so typed
messages are spoken by a local/HA TTS engine and sent as a voice turn. TTS
entities from other integrations may load after this integration during
startup, so resolution is lazy: call this again when the first typed message
arrives.
"""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)


def resolve_text_tts_engine(
    hass: HomeAssistant,
    configured: object,
) -> str | None:
    """Pick the TTS engine used to turn typed text into voice input.

    Prefers the user's configured engine, then Google Vietnamese, then any
    Google engine, then the HA default, then any available TTS entity. The
    Dkora/Xiaozhi TTS entity is excluded to avoid a feedback loop.
    """
    configured_id = str(configured or "").strip()
    if configured_id and not configured_id.startswith("tts."):
        configured_id = f"tts.{configured_id}"

    from homeassistant.helpers import entity_registry as er

    registry = er.async_get(hass)
    candidates: list[str] = []
    for state in hass.states.async_all():
        if not state.entity_id.startswith("tts."):
            continue
        if state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            continue
        entry = registry.async_get(state.entity_id)
        if entry is not None and entry.platform == DOMAIN:
            # Never use our own TTS entity as the input bridge (feedback loop).
            continue
        candidates.append(state.entity_id)

    if configured_id and configured_id in candidates:
        return configured_id

    for entity_id in candidates:
        if entity_id == "tts.google_vi_com":
            return entity_id
    for entity_id in candidates:
        if "google" in entity_id and "vi" in entity_id:
            return entity_id
    for entity_id in candidates:
        if "google" in entity_id:
            return entity_id

    default_engine = None
    try:
        from homeassistant.components import tts as tts_component

        default_engine = tts_component.async_default_engine(hass)
    except Exception:
        default_engine = None
    if default_engine in candidates:
        return default_engine

    return candidates[0] if candidates else None


def as_dict(value: Any) -> Any:
    """Small helper kept for callers that want a plain value."""
    return value
