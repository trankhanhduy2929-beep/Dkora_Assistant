"""Set up the Xiaozhi Cloud integration."""

from __future__ import annotations

import logging

from awesomeversion import AwesomeVersion
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED, Platform
from homeassistant.const import __version__ as HA_VERSION
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryNotReady, HomeAssistantError
from homeassistant.helpers.dispatcher import async_dispatcher_send

from .audio import resolve_ffmpeg
from .client import XiaozhiClient
from .const import (
    CONF_ACCESS_TOKEN,
    CONF_CLIENT_ID,
    CONF_DEVICE_ID,
    CONF_FFMPEG_PATH,
    CONF_LANGUAGE,
    CONF_OTA_URL,
    CONF_PIPELINE_TIMEOUT,
    CONF_RESPONSE_TIMEOUT,
    CONF_SERVER_URL,
    CONF_TEXT_TTS_ENGINE,
    DEFAULT_FFMPEG_PATH,
    DEFAULT_OTA_URL,
    DEFAULT_PIPELINE_TIMEOUT,
    DEFAULT_RESPONSE_TIMEOUT,
    MAX_PIPELINE_TIMEOUT,
    MAX_RESPONSE_TIMEOUT,
    MIN_PIPELINE_TIMEOUT,
    MIN_RESPONSE_TIMEOUT,
)
from .dashboard import async_ensure_dashboard
from .entity import connection_signal
from .exceptions import XiaozhiError
from .mcp_handler import MCPHandler
from .models import PipelineCache, XiaozhiConfig
from .runtime import XiaozhiCloudConfigEntry, XiaozhiRuntime
from .text_bridge import resolve_text_tts_engine

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [
    Platform.CONVERSATION,
    Platform.STT,
    Platform.TTS,
    Platform.SWITCH,
    Platform.BUTTON,
    Platform.SENSOR,
]

# Home Assistant 2026.11 changed config entry setup/unload to return None.
# Older releases require a boolean, so pick the right contract at runtime.
_NONE_ENTRY_RESULTS = AwesomeVersion(HA_VERSION) >= AwesomeVersion("2026.11.0")


async def async_setup_entry(
    hass: HomeAssistant,
    entry: XiaozhiCloudConfigEntry,
) -> bool | None:
    """Set up Xiaozhi Cloud from a config entry."""
    options = entry.options
    response_timeout = _int_option(
        options.get(CONF_RESPONSE_TIMEOUT),
        DEFAULT_RESPONSE_TIMEOUT,
        MIN_RESPONSE_TIMEOUT,
        MAX_RESPONSE_TIMEOUT,
    )
    pipeline_timeout = _int_option(
        options.get(CONF_PIPELINE_TIMEOUT),
        DEFAULT_PIPELINE_TIMEOUT,
        MIN_PIPELINE_TIMEOUT,
        MAX_PIPELINE_TIMEOUT,
    )
    ffmpeg_path = str(options.get(CONF_FFMPEG_PATH) or DEFAULT_FFMPEG_PATH)
    language = str(options.get(CONF_LANGUAGE) or hass.config.language or "en")

    config = XiaozhiConfig(
        server_url=entry.data[CONF_SERVER_URL],
        access_token=entry.data.get(CONF_ACCESS_TOKEN, ""),
        device_id=entry.data[CONF_DEVICE_ID],
        client_id=entry.data[CONF_CLIENT_ID],
        ota_url=entry.data.get(CONF_OTA_URL, DEFAULT_OTA_URL),
        response_timeout=response_timeout,
        pipeline_timeout=pipeline_timeout,
        ffmpeg_path=ffmpeg_path,
        language=language,
    )

    cache = PipelineCache()
    ffmpeg_available = resolve_ffmpeg(ffmpeg_path) is not None
    if not ffmpeg_available:
        _LOGGER.error(
            "FFmpeg was not found at %r. Voice input and TTS need FFmpeg; "
            "text chat will still work. Set the path in the integration options.",
            ffmpeg_path,
        )

    text_tts_engine = resolve_text_tts_engine(hass, options.get(CONF_TEXT_TTS_ENGINE))
    if text_tts_engine:
        _LOGGER.info(
            "Typed text will be spoken with %s before reaching Xiaozhi",
            text_tts_engine,
        )
    else:
        _LOGGER.debug(
            "No secondary TTS engine found yet; it will be auto-detected "
            "when the first typed message arrives"
        )

    def _connection_changed() -> None:
        async_dispatcher_send(hass, connection_signal(entry.entry_id))

    def _credentials_updated(server_url: str, access_token: str) -> None:
        hass.config_entries.async_update_entry(
            entry,
            data={
                **entry.data,
                CONF_SERVER_URL: server_url,
                CONF_ACCESS_TOKEN: access_token,
            },
        )

    client = XiaozhiClient(
        hass,
        config,
        on_connection_change=_connection_changed,
        on_credentials_update=_credentials_updated,
    )
    mcp_handler = MCPHandler(hass)
    client.set_mcp_handler(mcp_handler)

    try:
        await client.async_connect()
    except XiaozhiError as err:
        raise ConfigEntryNotReady(
            f"Could not connect to the Xiaozhi cloud: {err}"
        ) from err
    except Exception as err:
        _LOGGER.exception("Unexpected error connecting to Xiaozhi cloud")
        raise ConfigEntryNotReady(
            f"Could not connect to the Xiaozhi cloud: {err}"
        ) from err

    runtime = XiaozhiRuntime(
        entry=entry,
        config=config,
        client=client,
        cache=cache,
        ffmpeg_available=ffmpeg_available,
        text_tts_engine=text_tts_engine,
        options_snapshot=dict(entry.options),
    )
    entry.runtime_data = runtime
    mcp_handler.set_runtime(runtime)
    entry.async_on_unload(entry.add_update_listener(_async_entry_updated))

    try:
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    except Exception:
        await client.async_disconnect()
        raise

    # Older installs created Assist pipelines pointing at the previous
    # xiaozhi_cloud entity IDs. Move them to the current entity IDs when the
    # old entities no longer exist.
    await _async_migrate_pipelines(hass, entry.entry_id)

    # Create the sidebar dashboard once Lovelace is available. If Lovelace
    # loads after this entry (early startup), retry once HA has started.
    if not await async_ensure_dashboard(hass, entry.entry_id):

        @callback
        def _create_dashboard_on_start(_event: object) -> None:
            hass.async_create_background_task(
                async_ensure_dashboard(hass, entry.entry_id),
                "dkora_assistant dashboard create",
            )

        entry.async_on_unload(
            hass.bus.async_listen_once(
                EVENT_HOMEASSISTANT_STARTED, _create_dashboard_on_start
            )
        )

    return None if _NONE_ENTRY_RESULTS else True


async def async_unload_entry(
    hass: HomeAssistant,
    entry: XiaozhiCloudConfigEntry,
) -> bool | None:
    """Unload a config entry."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if not unloaded:
        if _NONE_ENTRY_RESULTS:
            raise HomeAssistantError("Failed to unload Xiaozhi Cloud platforms")
        return False

    runtime: XiaozhiRuntime | None = getattr(entry, "runtime_data", None)
    if runtime is not None:
        await runtime.client.async_disconnect()
    return None if _NONE_ENTRY_RESULTS else True


def _int_option(
    value: object,
    default: int,
    minimum: int,
    maximum: int,
) -> int:
    """Coerce an option value to a sane, bounded int."""
    try:
        parsed = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    if parsed <= 0:
        return default
    return max(minimum, min(maximum, parsed))


async def _async_migrate_pipelines(hass: HomeAssistant, entry_id: str) -> None:
    """Repoint Assist pipelines that still use the pre-rename entity IDs."""
    if "assist_pipeline" not in hass.config.components:
        return

    try:
        from homeassistant.components import assist_pipeline

        from .dashboard import _resolve_entity_ids
    except Exception:
        return

    try:
        pipelines = assist_pipeline.async_get_pipelines(hass)
    except Exception:
        return

    new_ids = _resolve_entity_ids(hass, entry_id)
    candidates = {
        "conversation_engine": (
            "conversation.xiaozhi_cloud",
            new_ids.get("conversation"),
        ),
        "stt_engine": (
            "stt.xiaozhi_cloud_speech_to_text",
            new_ids.get("stt"),
        ),
        "tts_engine": (
            "tts.xiaozhi_cloud_text_to_speech",
            new_ids.get("tts"),
        ),
    }

    for pipeline in pipelines:
        updates: dict[str, str] = {}
        for field, (old_id, new_id) in candidates.items():
            if not new_id:
                continue
            if getattr(pipeline, field, None) != old_id:
                continue
            if hass.states.get(old_id) is not None:
                continue
            updates[field] = new_id
        if not updates:
            continue
        try:
            await assist_pipeline.async_update_pipeline(hass, pipeline, **updates)
            _LOGGER.info(
                "Migrated Assist pipeline %r to Dkora Assistant entities: %s",
                pipeline.name,
                updates,
            )
        except Exception:
            _LOGGER.warning(
                "Could not migrate Assist pipeline %r", pipeline.name, exc_info=True
            )


async def _async_entry_updated(
    hass: HomeAssistant,
    entry: XiaozhiCloudConfigEntry,
) -> None:
    """Reload when options change, but not when tokens are refreshed."""
    runtime: XiaozhiRuntime | None = getattr(entry, "runtime_data", None)
    if runtime is None:
        return
    if dict(entry.options) != runtime.options_snapshot:
        await hass.config_entries.async_reload(entry.entry_id)
