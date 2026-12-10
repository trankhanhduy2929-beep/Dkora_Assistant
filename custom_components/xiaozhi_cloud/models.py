"""Data models and pipeline cache for the Xiaozhi Cloud integration."""

from __future__ import annotations

import asyncio
import contextlib
import re
import time
import unicodedata
import uuid
from collections import deque
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Final

from .const import (
    DEFAULT_FFMPEG_PATH,
    DEFAULT_OTA_URL,
    DEFAULT_PIPELINE_TIMEOUT,
    DEFAULT_RESPONSE_TIMEOUT,
    MAX_CACHED_RESULTS,
    OTA_TIMEOUT,
    PIPELINE_CACHE_TTL,
)

_PUNCTUATION: Final = " \t\r\n.,!?;:…\"'“”‘’()[]{}<>«»"


class RequestMode(StrEnum):
    """How a Xiaozhi request was started."""

    VOICE = "voice"
    TEXT = "text"


class OTAState(StrEnum):
    """Result state of an OTA request."""

    ACTIVATED = "activated"
    PENDING = "pending"


@dataclass(slots=True)
class XiaozhiConfig:
    """Runtime configuration for one Xiaozhi cloud device."""

    server_url: str
    access_token: str
    device_id: str
    client_id: str
    ota_url: str = DEFAULT_OTA_URL
    response_timeout: float = DEFAULT_RESPONSE_TIMEOUT
    pipeline_timeout: float = DEFAULT_PIPELINE_TIMEOUT
    ffmpeg_path: str = DEFAULT_FFMPEG_PATH
    language: str | None = None

    def __repr__(self) -> str:
        """Return a safe representation (never include the token)."""
        return (
            f"XiaozhiConfig(server_url={self.server_url!r}, "
            f"device_id={self.device_id!r}, client_id={self.client_id!r})"
        )


@dataclass(slots=True)
class OTAConfig:
    """WebSocket credentials returned by the OTA endpoint."""

    websocket_url: str
    access_token: str


@dataclass(slots=True)
class ActivationResult:
    """Parsed OTA response."""

    state: OTAState
    code: str | None = None
    message: str | None = None
    challenge: str | None = None
    timeout_ms: int = int(OTA_TIMEOUT * 1000)
    config: OTAConfig | None = None

    @property
    def is_activated(self) -> bool:
        """Return True when the device is bound and credentials are usable."""
        return self.state is OTAState.ACTIVATED


@dataclass(slots=True)
class XiaozhiRequest:
    """A single in-flight request on the WebSocket."""

    mode: RequestMode
    language: str | None = None
    request_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    stt_text: str | None = None
    stt_event: asyncio.Event = field(default_factory=asyncio.Event)
    response_chunks: list[str] = field(default_factory=list)
    llm_chunks: list[str] = field(default_factory=list)
    audio_frames: list[bytes] = field(default_factory=list)
    tts_started: bool = False
    tts_done: asyncio.Event = field(default_factory=asyncio.Event)
    failed: bool = False
    error: str | None = None
    created_at: float = field(default_factory=time.monotonic)
    pipeline: PipelineResult | None = None

    def set_stt(self, text: str) -> None:
        """Record the STT result and wake waiters."""
        if text:
            self.stt_text = text
        self.stt_event.set()

    def add_sentence(self, text: str) -> None:
        """Add a TTS sentence to the response text."""
        text = text.strip()
        if not text or text.startswith("%"):
            return
        if self.response_chunks and self.response_chunks[-1] == text:
            return
        self.response_chunks.append(text)

    def add_llm_text(self, text: str) -> None:
        """Add LLM text as a fallback when the server sends no sentences."""
        text = text.strip()
        if not text or not any(char.isalnum() for char in text):
            return
        if self.llm_chunks and self.llm_chunks[-1] == text:
            return
        self.llm_chunks.append(text)

    @property
    def response_text(self) -> str:
        """Return the best available response text."""
        if self.response_chunks:
            return " ".join(self.response_chunks).strip()
        return " ".join(self.llm_chunks).strip()

    def finish(self) -> None:
        """Mark TTS playback as finished."""
        self.tts_done.set()

    def fail(self, error: str) -> None:
        """Fail the request and wake all waiters."""
        self.failed = True
        self.error = error
        self.stt_event.set()
        self.tts_done.set()


@dataclass(slots=True)
class PipelineResult:
    """Result of one Xiaozhi STT + LLM + TTS pipeline run."""

    request_id: str
    stt_text: str
    created_at: float = field(default_factory=time.monotonic)
    ready: asyncio.Event = field(default_factory=asyncio.Event)
    response_text: str | None = None
    audio_frames: list[bytes] = field(default_factory=list)
    failed: bool = False
    error: str | None = None
    conversation_used: bool = False
    audio_used: bool = False


def normalize_text(text: str | None) -> str:
    """Normalize text for fuzzy matching between pipeline stages."""
    if not text:
        return ""
    text = unicodedata.normalize("NFKC", text)
    text = re.sub(r"\s+", " ", text).strip().casefold()
    return text.strip(_PUNCTUATION)


def texts_equivalent(left: str | None, right: str | None) -> bool:
    """Return True when two pipeline texts refer to the same utterance.

    Exact and normalized matches are accepted. A conservative containment
    check handles HA truncating or re-chunking a response before TTS.
    """
    if left is None or right is None:
        return False
    if left == right:
        return True

    norm_left = normalize_text(left)
    norm_right = normalize_text(right)
    if not norm_left or not norm_right:
        return False
    if norm_left == norm_right:
        return True

    shorter, longer = sorted((norm_left, norm_right), key=len)
    return len(shorter) >= 12 and shorter in longer


class PipelineCache:
    """Correlate STT, conversation and TTS stages of an Assist pipeline.

    Home Assistant calls STT, conversation and TTS as three separate stages
    without a shared request id. Xiaozhi, however, produces the transcript,
    the answer and the audio in one WebSocket exchange. This cache bridges
    the stages by matching their text.

    All methods are synchronous and must be called from the event loop.
    """

    def __init__(
        self,
        ttl: float = PIPELINE_CACHE_TTL,
        max_results: int = MAX_CACHED_RESULTS,
    ) -> None:
        self._ttl = ttl
        self._max_results = max_results
        self._pending: deque[PipelineResult] = deque()
        self._completed: deque[PipelineResult] = deque()

    # ------------------------------------------------------------------
    # Producers
    # ------------------------------------------------------------------
    def register(self, request_id: str, stt_text: str) -> PipelineResult:
        """Register a pipeline that is waiting for LLM and TTS output."""
        result = PipelineResult(request_id=request_id, stt_text=stt_text)
        self._pending.append(result)
        self._cleanup()
        return result

    def complete(
        self,
        result: PipelineResult,
        response_text: str,
        audio_frames: list[bytes],
    ) -> None:
        """Complete a pipeline with the LLM text and TTS audio."""
        result.response_text = response_text or None
        result.audio_frames = list(audio_frames)
        result.ready.set()
        self._discard(self._pending, result)
        self._completed.append(result)
        self._trim_completed()
        self._cleanup()

    def fail(self, result: PipelineResult, error: str) -> None:
        """Fail a pipeline and make the error visible to later stages."""
        result.failed = True
        result.error = error
        result.ready.set()
        self._discard(self._pending, result)
        self._completed.append(result)
        self._trim_completed()
        self._cleanup()

    # ------------------------------------------------------------------
    # Consumers
    # ------------------------------------------------------------------
    def find_for_conversation(self, user_text: str) -> PipelineResult | None:
        """Find the pipeline result belonging to a conversation turn."""
        self._cleanup()

        for result in self._pending:
            if texts_equivalent(result.stt_text, user_text):
                return result

        for result in self._completed:
            if result.conversation_used or not result.ready.is_set():
                continue
            if texts_equivalent(result.stt_text, user_text):
                return result

        # If exactly one voice pipeline is in flight, it is almost certainly
        # the current turn even when the text changed slightly (punctuation).
        if len(self._pending) == 1:
            return self._pending[0]

        return None

    def take_for_tts(self, message: str) -> PipelineResult | None:
        """Take the completed result whose audio matches a TTS message."""
        self._cleanup()

        exact: PipelineResult | None = None
        fuzzy: PipelineResult | None = None
        for result in reversed(self._completed):
            if result.audio_used or not result.ready.is_set() or result.failed:
                continue
            if not result.audio_frames or not result.response_text:
                continue
            if result.response_text == message:
                exact = result
                break
            if fuzzy is None and texts_equivalent(result.response_text, message):
                fuzzy = result

        selected = exact or fuzzy
        if selected is None:
            return None

        selected.audio_used = True
        self._discard(self._completed, selected)
        return selected

    def mark_conversation_used(self, result: PipelineResult) -> None:
        """Mark a pipeline result as consumed by the conversation stage."""
        result.conversation_used = True

    # ------------------------------------------------------------------
    # Introspection / maintenance
    # ------------------------------------------------------------------
    @property
    def pending_count(self) -> int:
        """Return the number of pipelines still collecting results."""
        return len(self._pending)

    @property
    def completed_count(self) -> int:
        """Return the number of completed, not yet expired results."""
        return len(self._completed)

    def _trim_completed(self) -> None:
        while len(self._completed) > self._max_results:
            self._completed.popleft()

    def _cleanup(self) -> None:
        now = time.monotonic()
        for result in list(self._pending):
            if now - result.created_at <= self._ttl:
                continue
            result.failed = True
            result.error = "Pipeline result expired"
            result.ready.set()
            self._discard(self._pending, result)

        for result in list(self._completed):
            if now - result.created_at > self._ttl:
                self._discard(self._completed, result)

    @staticmethod
    def _discard(queue: deque[PipelineResult], item: PipelineResult) -> None:
        with contextlib.suppress(ValueError):
            queue.remove(item)
