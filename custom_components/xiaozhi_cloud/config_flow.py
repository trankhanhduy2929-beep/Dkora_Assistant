"""Config flow for the Xiaozhi Cloud integration."""

from __future__ import annotations

import inspect
import logging
import re
import secrets
import uuid
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    EntitySelector,
    EntitySelectorConfig,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .audio import resolve_ffmpeg
from .client import XiaozhiClient
from .const import (
    ACTIVATION_PORTAL,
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
    DEFAULT_SERVER_URL,
    DOMAIN,
    MAX_PIPELINE_TIMEOUT,
    MAX_RESPONSE_TIMEOUT,
    MIN_PIPELINE_TIMEOUT,
    MIN_RESPONSE_TIMEOUT,
    NAME,
    OTA_TIMEOUT,
)
from .exceptions import XiaozhiError
from .models import XiaozhiConfig
from .ota import OTAError, XiaozhiOTAClient

_LOGGER = logging.getLogger(__name__)

_MAC_PATTERN = re.compile(r"^([0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}$")


def _generate_device_id() -> str:
    """Generate a locally administered, MAC-shaped device id."""
    raw = bytes([0x02]) + secrets.token_bytes(5)
    return ":".join(f"{byte:02x}" for byte in raw)


async def _async_set_unique_id(flow: ConfigFlow, unique_id: str) -> None:
    """Set a config flow unique id across HA versions.

    Home Assistant 2026.11 made this method a coroutine while older releases
    exposed it as a callback.
    """
    result = flow.async_set_unique_id(unique_id)
    if inspect.isawaitable(result):
        await result


def _regional_language(language: str | None) -> str:
    """Return a BCP-47 language tag for the cloud."""
    if not language:
        return "vi-VN"
    base = language.split("-")[0].lower()
    mapping = {
        "ar": "ar-SA",
        "de": "de-DE",
        "en": "en-US",
        "es": "es-ES",
        "fr": "fr-FR",
        "id": "id-ID",
        "it": "it-IT",
        "ja": "ja-JP",
        "ko": "ko-KR",
        "ms": "ms-MY",
        "nl": "nl-NL",
        "pl": "pl-PL",
        "pt": "pt-BR",
        "ru": "ru-RU",
        "th": "th-TH",
        "tr": "tr-TR",
        "uk": "uk-UA",
        "vi": "vi-VN",
        "zh": "zh-CN",
    }
    return language if "-" in language else mapping.get(base, language)


def _normalize_ws_url(value: str) -> str:
    """Accept https/http URLs and convert them to WebSocket URLs."""
    value = value.strip()
    if value.startswith("https://"):
        return "wss://" + value[len("https://") :]
    if value.startswith("http://"):
        return "ws://" + value[len("http://") :]
    return value


class XiaozhiCloudConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle the Xiaozhi Cloud config flow."""

    VERSION = 1

    def __init__(self) -> None:
        self._device_id: str | None = None
        self._client_id: str | None = None
        self._activation_code: str | None = None
        self._activation_error: str | None = None
        self._ota_url = DEFAULT_OTA_URL
        self._ws_url: str | None = None
        self._ws_token: str | None = None
        self._activation_task = None

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Offer cloud activation or a manual token."""
        return self.async_show_menu(
            step_id="user",
            menu_options=["activate", "manual"],
        )

    # ------------------------------------------------------------------
    # Cloud activation
    # ------------------------------------------------------------------
    async def async_step_activate(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Request an activation code and start polling for the binding."""
        if self._device_id is None:
            self._device_id = _generate_device_id()
        if self._client_id is None:
            self._client_id = str(uuid.uuid4())

        await _async_set_unique_id(self, self._device_id)
        self._abort_if_unique_id_configured()

        session = async_get_clientsession(self.hass)
        ota_client = XiaozhiOTAClient(session, self._ota_url)
        language = _regional_language(self.hass.config.language)

        try:
            result = await ota_client.async_request(
                self._device_id,
                self._client_id,
                language,
            )
        except OTAError as err:
            _LOGGER.warning("OTA activation request failed: %s", err)
            return self.async_show_form(
                step_id="activate",
                data_schema=vol.Schema({}),
                errors={"base": "cannot_connect"},
                description_placeholders={
                    "error": str(err),
                    "portal": ACTIVATION_PORTAL,
                },
            )

        if result.is_activated:
            assert result.config is not None
            self._ws_url = result.config.websocket_url
            self._ws_token = result.config.access_token
            return await self.async_step_create_entry()

        self._activation_code = result.code
        self._activation_error = None
        self._activation_task = self.hass.async_create_task(
            self._async_poll_activation(language),
            "xiaozhi_cloud activation poll",
        )
        return self.async_show_progress(
            step_id="activate_wait",
            progress_action="waiting_for_activation",
            description_placeholders={
                "code": self._activation_code or "",
                "portal": ACTIVATION_PORTAL,
            },
            progress_task=self._activation_task,
        )

    async def _async_poll_activation(self, language: str):
        """Poll OTA until the user binds the device on xiaozhi.me."""
        assert self._device_id is not None
        assert self._client_id is not None
        ota_client = XiaozhiOTAClient(async_get_clientsession(self.hass), self._ota_url)
        return await ota_client.async_poll(
            self._device_id,
            self._client_id,
            language=language,
            timeout=OTA_TIMEOUT,
            progress=self.async_update_progress,
        )

    async def async_step_activate_wait(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Wait for the background activation poll to finish."""
        task = self._activation_task
        if task is None:
            self._activation_error = "Activation task was lost"
            return self.async_show_progress_done(next_step_id="activation_failed")

        if not task.done():
            return self.async_show_progress(
                step_id="activate_wait",
                progress_action="waiting_for_activation",
                description_placeholders={
                    "code": self._activation_code or "",
                    "portal": ACTIVATION_PORTAL,
                },
                progress_task=task,
            )

        if task.cancelled():
            self._activation_error = "Activation was cancelled"
            return self.async_show_progress_done(next_step_id="activation_failed")

        if (error := task.exception()) is not None:
            self._activation_error = str(error)
            return self.async_show_progress_done(next_step_id="activation_failed")

        config = task.result()
        self._ws_url = config.websocket_url
        self._ws_token = config.access_token
        return self.async_show_progress_done(next_step_id="create_entry")

    async def async_step_activation_failed(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the activation error and offer a retry."""
        if user_input is not None:
            self._activation_task = None
            return await self.async_step_activate()

        return self.async_show_form(
            step_id="activation_failed",
            data_schema=vol.Schema({}),
            description_placeholders={
                "code": self._activation_code or "",
                "portal": ACTIVATION_PORTAL,
                "error": self._activation_error or "Unknown error",
            },
        )

    async def async_step_create_entry(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Validate the WebSocket and create the config entry."""
        assert self._device_id is not None
        assert self._client_id is not None
        assert self._ws_url is not None
        assert self._ws_token is not None

        error = await self._async_validate_connection(
            self._ws_url,
            self._ws_token,
            self._device_id,
            self._client_id,
        )
        if error is not None:
            self._activation_error = error
            return self.async_show_form(
                step_id="activation_failed",
                data_schema=vol.Schema({}),
                description_placeholders={
                    "code": self._activation_code or "",
                    "portal": ACTIVATION_PORTAL,
                    "error": error,
                },
            )

        return self.async_create_entry(
            title=NAME,
            data={
                CONF_SERVER_URL: self._ws_url,
                CONF_ACCESS_TOKEN: self._ws_token,
                CONF_DEVICE_ID: self._device_id,
                CONF_CLIENT_ID: self._client_id,
                CONF_OTA_URL: self._ota_url,
            },
        )

    # ------------------------------------------------------------------
    # Manual setup (existing token / advanced)
    # ------------------------------------------------------------------
    async def async_step_manual(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Configure a WebSocket URL and token manually."""
        errors: dict[str, str] = {}
        default_device_id = _generate_device_id()

        if user_input is not None:
            server_url = _normalize_ws_url(
                str(user_input.get(CONF_SERVER_URL) or DEFAULT_SERVER_URL)
            )
            token = str(user_input.get(CONF_ACCESS_TOKEN) or "").strip()
            device_id = str(user_input.get(CONF_DEVICE_ID) or default_device_id).strip()
            client_id = str(user_input.get(CONF_CLIENT_ID) or uuid.uuid4()).strip()

            if not server_url.startswith(("ws://", "wss://")):
                errors[CONF_SERVER_URL] = "invalid_url"
            if not token:
                errors[CONF_ACCESS_TOKEN] = "required"
            if not _MAC_PATTERN.match(device_id):
                errors[CONF_DEVICE_ID] = "invalid_device_id"

            if not errors:
                await _async_set_unique_id(self, device_id)
                self._abort_if_unique_id_configured()
                error = await self._async_validate_connection(
                    server_url,
                    token,
                    device_id,
                    client_id,
                )
                if error is not None:
                    errors["base"] = "cannot_connect"
                    _LOGGER.warning("Manual Xiaozhi connection failed: %s", error)
                else:
                    return self.async_create_entry(
                        title=NAME,
                        data={
                            CONF_SERVER_URL: server_url,
                            CONF_ACCESS_TOKEN: token,
                            CONF_DEVICE_ID: device_id,
                            CONF_CLIENT_ID: client_id,
                            CONF_OTA_URL: self._ota_url,
                        },
                    )

        return self.async_show_form(
            step_id="manual",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_SERVER_URL,
                        default=_normalize_ws_url(
                            str(
                                (user_input or {}).get(CONF_SERVER_URL)
                                or DEFAULT_SERVER_URL
                            )
                        ),
                    ): str,
                    vol.Required(CONF_ACCESS_TOKEN): TextSelector(
                        TextSelectorConfig(type=TextSelectorType.PASSWORD)
                    ),
                    vol.Optional(
                        CONF_DEVICE_ID,
                        default=str(
                            (user_input or {}).get(CONF_DEVICE_ID) or default_device_id
                        ),
                    ): str,
                    vol.Optional(
                        CONF_CLIENT_ID,
                        default=str(
                            (user_input or {}).get(CONF_CLIENT_ID) or uuid.uuid4()
                        ),
                    ): str,
                }
            ),
            errors=errors,
            description_placeholders={"portal": ACTIVATION_PORTAL},
        )

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    async def _async_validate_connection(
        self,
        server_url: str,
        access_token: str,
        device_id: str,
        client_id: str,
    ) -> str | None:
        """Open a WebSocket once to validate the credentials."""
        config = XiaozhiConfig(
            server_url=server_url,
            access_token=access_token,
            device_id=device_id,
            client_id=client_id,
            ota_url=self._ota_url,
            language=_regional_language(self.hass.config.language),
        )
        client = XiaozhiClient(
            self.hass,
            config,
            on_connection_change=lambda: None,
        )
        try:
            await client.async_connect()
        except XiaozhiError as err:
            return str(err)
        except Exception as err:
            _LOGGER.exception("Unexpected error validating Xiaozhi connection")
            return str(err)
        finally:
            await client.async_disconnect()
        return None

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Return the options flow."""
        return XiaozhiCloudOptionsFlow()


class XiaozhiCloudOptionsFlow(OptionsFlow):
    """Options for Xiaozhi Cloud."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show and save integration options."""
        errors: dict[str, str] = {}
        current = self.config_entry.options

        if user_input is not None:
            ffmpeg_path = str(
                user_input.get(CONF_FFMPEG_PATH) or DEFAULT_FFMPEG_PATH
            ).strip()
            if resolve_ffmpeg(ffmpeg_path) is None:
                errors[CONF_FFMPEG_PATH] = "ffmpeg_not_found"
            else:
                return self.async_create_entry(
                    title="",
                    data={
                        CONF_RESPONSE_TIMEOUT: int(
                            user_input.get(
                                CONF_RESPONSE_TIMEOUT,
                                DEFAULT_RESPONSE_TIMEOUT,
                            )
                        ),
                        CONF_PIPELINE_TIMEOUT: int(
                            user_input.get(
                                CONF_PIPELINE_TIMEOUT,
                                DEFAULT_PIPELINE_TIMEOUT,
                            )
                        ),
                        CONF_FFMPEG_PATH: ffmpeg_path,
                        CONF_LANGUAGE: str(user_input.get(CONF_LANGUAGE) or "").strip(),
                        CONF_TEXT_TTS_ENGINE: str(
                            user_input.get(CONF_TEXT_TTS_ENGINE) or ""
                        ).strip(),
                    },
                )

        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_RESPONSE_TIMEOUT,
                        default=current.get(
                            CONF_RESPONSE_TIMEOUT, DEFAULT_RESPONSE_TIMEOUT
                        ),
                    ): vol.All(
                        vol.Coerce(int),
                        vol.Range(
                            min=MIN_RESPONSE_TIMEOUT,
                            max=MAX_RESPONSE_TIMEOUT,
                        ),
                    ),
                    vol.Required(
                        CONF_PIPELINE_TIMEOUT,
                        default=current.get(
                            CONF_PIPELINE_TIMEOUT, DEFAULT_PIPELINE_TIMEOUT
                        ),
                    ): vol.All(
                        vol.Coerce(int),
                        vol.Range(
                            min=MIN_PIPELINE_TIMEOUT,
                            max=MAX_PIPELINE_TIMEOUT,
                        ),
                    ),
                    vol.Required(
                        CONF_FFMPEG_PATH,
                        default=current.get(CONF_FFMPEG_PATH, DEFAULT_FFMPEG_PATH),
                    ): str,
                    vol.Optional(
                        CONF_LANGUAGE,
                        default=current.get(CONF_LANGUAGE, ""),
                    ): str,
                    vol.Optional(
                        CONF_TEXT_TTS_ENGINE,
                        default=current.get(CONF_TEXT_TTS_ENGINE, ""),
                    ): EntitySelector(EntitySelectorConfig(domain="tts")),
                }
            ),
            errors=errors,
        )
