"""Announcement service that borrows the Xiaozhi TTS voice.

The official cloud has no standalone text-to-speech endpoint. This service
asks the configured agent to read the announcement verbatim, captures the
resulting TTS audio through the normal pipeline cache, then plays it on the
selected Home Assistant media player.

The agent may add a short preamble or slightly alter the wording. For exact
word-for-word announcements use a local TTS engine instead.
"""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv

from .const import DOMAIN
from .dashboard import _resolve_entity_ids

_LOGGER = logging.getLogger(__name__)

SERVICE_DOMAIN = "dkora_assistant"
SERVICE_ANNOUNCE = "announce"
ANNOUNCE_PROMPT = "Đọc to, rõ, nguyên văn câu sau và không thêm bớt từ nào: {message}"

ANNOUNCE_SCHEMA = vol.Schema(
    {
        vol.Required("message"): cv.string,
        vol.Required("media_player"): cv.entity_id,
        vol.Optional("volume"): vol.All(vol.Coerce(float), vol.Range(min=0, max=1)),
        vol.Optional("entry_id"): cv.string,
    }
)


def build_announce_prompt(message: str) -> str:
    """Build the instruction sent to the Xiaozhi agent."""
    return ANNOUNCE_PROMPT.format(message=message.strip())


def extract_speech(value: Any, depth: int = 0) -> str | None:
    """Extract the spoken response from a conversation service response."""
    if not isinstance(value, dict) or depth > 6:
        return None
    speech = value.get("speech")
    if isinstance(speech, dict):
        plain = speech.get("plain")
        if isinstance(plain, dict) and isinstance(plain.get("speech"), str):
            return plain["speech"]
    if isinstance(value.get("response"), str) and value["response"].strip():
        return value["response"]
    for child in value.values():
        found = extract_speech(child, depth + 1)
        if found:
            return found
    return None


def _get_runtime(hass: HomeAssistant, entry_id: str | None):
    """Return the runtime for the requested or only Dkora entry."""
    runtimes = hass.data.get(DOMAIN, {})
    if entry_id:
        runtime = runtimes.get(entry_id)
        if runtime is None:
            raise ServiceValidationError(f"Unknown Dkora entry_id: {entry_id}")
        return runtime
    if len(runtimes) == 1:
        return next(iter(runtimes.values()))
    if not runtimes:
        raise HomeAssistantError("Dkora Assistant is not configured")
    raise ServiceValidationError(
        "Multiple Dkora Assistant entries are configured; pass entry_id"
    )


async def async_announce(call: ServiceCall) -> None:
    """Read a message through Xiaozhi and play it on a media player."""
    hass = call.hass
    runtime = _get_runtime(hass, call.data.get("entry_id"))
    entity_ids = _resolve_entity_ids(hass, runtime.entry.entry_id)
    agent_id = entity_ids.get("conversation")
    tts_entity_id = entity_ids.get("tts")
    if not agent_id or not tts_entity_id:
        raise HomeAssistantError("Dkora Assistant entities are not ready")

    message = str(call.data["message"]).strip()
    media_player = str(call.data["media_player"])
    if not message:
        raise ServiceValidationError("message must not be empty")
    player_state = hass.states.get(media_player)
    if player_state is None or not media_player.startswith("media_player."):
        raise ServiceValidationError(f"Unknown media player: {media_player}")

    prompt = build_announce_prompt(message)
    _LOGGER.info(
        "Dkora announce via %s on %s: %s",
        agent_id,
        media_player,
        message[:120],
    )

    try:
        response = await hass.services.async_call(
            "conversation",
            "process",
            {
                "text": prompt,
                "agent_id": agent_id,
                "language": runtime.config.language or "vi",
            },
            blocking=True,
            return_response=True,
        )
    except Exception as err:
        raise HomeAssistantError(f"Xiaozhi announcement failed: {err}") from err

    speech = extract_speech(response) or message

    if (volume := call.data.get("volume")) is not None:
        await hass.services.async_call(
            "media_player",
            "volume_set",
            {"entity_id": media_player, "volume_level": float(volume)},
            blocking=True,
        )

    # The conversation entity cached the TTS audio under the spoken response.
    # tts.speak with the Xiaozhi TTS entity replays that cached audio.
    await hass.services.async_call(
        "tts",
        "speak",
        {
            "media_player_entity_id": media_player,
            "message": speech,
            "cache": True,
        },
        target={"entity_id": tts_entity_id},
        blocking=True,
    )


def async_setup_services(hass: HomeAssistant) -> None:
    """Register the announcement service under the brand and legacy domains."""
    for service_domain in (SERVICE_DOMAIN, DOMAIN):
        if hass.services.has_service(service_domain, SERVICE_ANNOUNCE):
            continue
        hass.services.async_register(
            service_domain,
            SERVICE_ANNOUNCE,
            async_announce,
            schema=ANNOUNCE_SCHEMA,
        )
        _LOGGER.debug("Registered %s.%s", service_domain, SERVICE_ANNOUNCE)


def async_remove_services(hass: HomeAssistant) -> None:
    """Remove the announcement service when the last entry unloads."""
    for service_domain in (SERVICE_DOMAIN, DOMAIN):
        if hass.services.has_service(service_domain, SERVICE_ANNOUNCE):
            hass.services.async_remove(service_domain, SERVICE_ANNOUNCE)
