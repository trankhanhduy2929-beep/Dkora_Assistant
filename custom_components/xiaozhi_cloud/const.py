"""Constants for the Xiaozhi Cloud integration."""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "xiaozhi_cloud"
NAME: Final = "Dkora Assistant"
VERSION: Final = "0.1.14"

# ---------------------------------------------------------------------------
# Config entry keys
# ---------------------------------------------------------------------------
CONF_DEVICE_ID: Final = "device_id"
CONF_CLIENT_ID: Final = "client_id"
CONF_SERVER_URL: Final = "server_url"
CONF_ACCESS_TOKEN: Final = "access_token"
CONF_OTA_URL: Final = "ota_url"

CONF_RESPONSE_TIMEOUT: Final = "response_timeout"
CONF_PIPELINE_TIMEOUT: Final = "pipeline_timeout"
CONF_FFMPEG_PATH: Final = "ffmpeg_path"
CONF_LANGUAGE: Final = "language"
CONF_TEXT_TTS_ENGINE: Final = "text_tts_engine"

# ---------------------------------------------------------------------------
# Cloud endpoints (official Xiaozhi cloud defaults)
# ---------------------------------------------------------------------------
DEFAULT_OTA_URL: Final = "https://api.tenclass.net/xiaozhi/ota/"
DEFAULT_SERVER_URL: Final = "wss://api.tenclass.net/xiaozhi/v1/"
ACTIVATION_PORTAL: Final = "https://xiaozhi.me"

# ---------------------------------------------------------------------------
# Options and timeouts
# ---------------------------------------------------------------------------
DEFAULT_RESPONSE_TIMEOUT: Final = 45
DEFAULT_PIPELINE_TIMEOUT: Final = 60
DEFAULT_FFMPEG_PATH: Final = "ffmpeg"

MIN_RESPONSE_TIMEOUT: Final = 5
MAX_RESPONSE_TIMEOUT: Final = 120
MIN_PIPELINE_TIMEOUT: Final = 10
MAX_PIPELINE_TIMEOUT: Final = 180

OTA_POLL_INTERVAL: Final = 3.0
OTA_TIMEOUT: Final = 300.0
HELLO_TIMEOUT: Final = 10.0
STT_TIMEOUT: Final = 30.0

# How long to keep collecting trailing binary frames after "tts stop".
TTS_DRAIN_GRACE: Final = 0.15

# Persistent cache of pipeline results (audio can be replayed by TTS later).
PIPELINE_CACHE_TTL: Final = 90.0
MAX_CACHED_RESULTS: Final = 6

# WebSocket reconnect backoff (seconds). A little jitter is added at runtime.
RECONNECT_DELAYS: Final[tuple[float, ...]] = (5, 10, 20, 30, 60, 120, 300)

# aiohttp heartbeat interval for WebSocket ping/pong.
WS_HEARTBEAT: Final = 25.0

# ---------------------------------------------------------------------------
# Wire protocol
# ---------------------------------------------------------------------------
PROTOCOL_VERSION: Final = 3
HELLO_VERSION: Final = 1

MSG_TYPE_HELLO: Final = "hello"
MSG_TYPE_STT: Final = "stt"
MSG_TYPE_TTS: Final = "tts"
MSG_TYPE_LLM: Final = "llm"
MSG_TYPE_LISTEN: Final = "listen"
MSG_TYPE_ABORT: Final = "abort"
MSG_TYPE_MCP: Final = "mcp"

LISTEN_STATE_START: Final = "start"
LISTEN_STATE_STOP: Final = "stop"
LISTEN_STATE_DETECT: Final = "detect"

TTS_STATE_START: Final = "start"
TTS_STATE_STOP: Final = "stop"
TTS_STATE_SENTENCE_START: Final = "sentence_start"

BINARY_FRAME_TYPE_AUDIO: Final = 0

# ---------------------------------------------------------------------------
# Audio
# ---------------------------------------------------------------------------
INPUT_SAMPLE_RATE: Final = 16000
INPUT_CHANNELS: Final = 1
INPUT_SAMPLE_WIDTH: Final = 2  # 16-bit
FRAME_DURATION_MS: Final = 60
OPUS_BITRATE: Final = "32k"

DEFAULT_OUTPUT_SAMPLE_RATE: Final = 24000
DEFAULT_OUTPUT_CHANNELS: Final = 1

# Languages accepted by the STT/TTS entities. The actual cloud agent voice is
# configured on xiaozhi.me; this list only controls what HA may route here.
# Region variants are included because HA pipelines often use BCP-47 tags.
SUPPORTED_LANGUAGES: Final[list[str]] = [
    "ar",
    "ar-SA",
    "de",
    "de-DE",
    "en",
    "en-AU",
    "en-CA",
    "en-GB",
    "en-IN",
    "en-US",
    "es",
    "es-ES",
    "es-MX",
    "fr",
    "fr-CA",
    "fr-FR",
    "id",
    "id-ID",
    "it",
    "it-IT",
    "ja",
    "ja-JP",
    "ko",
    "ko-KR",
    "ms",
    "ms-MY",
    "nl",
    "nl-NL",
    "pl",
    "pl-PL",
    "pt",
    "pt-BR",
    "pt-PT",
    "ru",
    "ru-RU",
    "th",
    "th-TH",
    "tr",
    "tr-TR",
    "uk",
    "uk-UA",
    "vi",
    "vi-VN",
    "zh",
    "zh-CN",
    "zh-HK",
    "zh-TW",
]

# Attribution / user agent sent to the cloud.
USER_AGENT: Final = "HomeAssistant-DkoraAssistant/0.1.14"

# Error marker used when the cloud rejects typed text as a wake-word payload.
VOICE_ONLY_ERROR: Final = "voice_only_text"
