"""Tests for pipeline correlation and text matching."""

from __future__ import annotations

from custom_components.xiaozhi_cloud.models import (
    PipelineCache,
    PipelineResult,
    normalize_text,
    texts_equivalent,
)


def test_normalize_text() -> None:
    """Whitespace, case and edge punctuation are normalized."""
    assert normalize_text("  Hello,   WORLD!  ") == "hello, world"
    assert normalize_text("“Xin chào…”") == "xin chào"
    assert normalize_text(None) == ""
    assert normalize_text("") == ""


def test_texts_equivalent() -> None:
    """Exact, normalized and conservative containment matches work."""
    assert texts_equivalent("Xin chào.", "xin chào")
    assert texts_equivalent("Đã bật đèn phòng khách.", "Đã bật đèn phòng khách")
    assert texts_equivalent(
        "Câu trả lời dài hơn một chút.",
        "Câu trả lời dài hơn một chút. Và thêm phần sau.",
    )
    assert not texts_equivalent("yes", "no")
    assert not texts_equivalent("", "no")
    assert not texts_equivalent(None, "no")


def test_voice_pipeline_flow() -> None:
    """A single pipeline serves conversation and TTS in order."""
    cache = PipelineCache(ttl=60)
    result = cache.register("req1", "bật đèn phòng khách")
    assert cache.pending_count == 1

    assert cache.find_for_conversation("bật đèn phòng khách") is result
    cache.mark_conversation_used(result)
    cache.complete(result, "Đã bật đèn phòng khách.", [b"opus"])

    assert result.ready.is_set()
    assert cache.pending_count == 0
    assert cache.completed_count == 1

    taken = cache.take_for_tts("Đã bật đèn phòng khách.")
    assert taken is result
    assert cache.take_for_tts("Đã bật đèn phòng khách.") is None


def test_completed_before_conversation() -> None:
    """A fast pipeline is still usable after it leaves the pending queue."""
    cache = PipelineCache(ttl=60)
    result = cache.register("req1", "hello")
    cache.complete(result, "Xin chào", [b"opus"])

    assert cache.find_for_conversation("hello") is result
    cache.mark_conversation_used(result)
    assert cache.take_for_tts("Xin chào") is result


def test_tts_does_not_replay_unrelated_audio() -> None:
    """TTS never replays audio for a different message."""
    cache = PipelineCache(ttl=60)
    result = cache.register("req1", "hello")
    cache.complete(result, "Xin chào", [b"opus"])

    assert cache.take_for_tts("Thông báo khác") is None

    cache.mark_conversation_used(result)
    assert cache.take_for_tts("Thông báo khác") is None


def test_single_pending_fallback() -> None:
    """One in-flight voice pipeline wins even when HA trims the text."""
    cache = PipelineCache(ttl=60)
    result = cache.register("req1", "bật đèn phòng khách!")
    assert cache.find_for_conversation("bật đèn phòng khách") is result


def test_multiple_pending_requires_match() -> None:
    """With several in-flight pipelines, text must match."""
    cache = PipelineCache(ttl=60)
    first = cache.register("req1", "một")
    second = cache.register("req2", "hai")
    assert cache.find_for_conversation("hai") is second
    assert cache.find_for_conversation("ba") is None
    assert first is not second


def test_expired_pending_is_failed() -> None:
    """Expired pending results wake their waiters instead of hanging."""
    cache = PipelineCache(ttl=0)
    result = cache.register("req1", "hello")
    cache.find_for_conversation("hello")
    assert result.failed is True
    assert result.error == "Pipeline result expired"
    assert result.ready.is_set()


def test_completed_results_are_capped() -> None:
    """The completed queue never grows without bound."""
    cache = PipelineCache(ttl=60, max_results=2)
    results: list[PipelineResult] = []
    for index in range(4):
        result = cache.register(f"req{index}", f"text {index}")
        cache.complete(result, f"answer {index}", [b"opus"])
        results.append(result)

    assert cache.completed_count == 2
    assert cache.take_for_tts("answer 0") is None
    assert cache.take_for_tts("answer 3") is results[-1]
