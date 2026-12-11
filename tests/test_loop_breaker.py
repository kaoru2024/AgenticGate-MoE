"""Unit tests for the streaming loop breaker and incremental think splitter."""

from __future__ import annotations

import pytest

from gateway.config import LoopBreakerConfig
from gateway.guards.loop_breaker import LoopBreaker
from gateway.guards.think_split import ThinkStreamSplitter, split_think, strip_think


def make_breaker(**overrides) -> LoopBreaker:
    values = {
        "ngram_size": 12,
        "repeat_threshold": 6,
        "window_chars": 4000,
        "thinking_budget_chars": 0,
        "max_chars": 0,
    }
    values.update(overrides)
    return LoopBreaker(LoopBreakerConfig(**values))


def first_trip(text: str, chunk_size: int, **overrides):
    breaker = make_breaker(**overrides)
    for start in range(0, len(text), chunk_size):
        trip = breaker.feed(text[start : start + chunk_size], "answer")
        if trip is not None:
            return trip
    return None


def test_ngram_repeat_is_chunk_boundary_independent():
    text = "start-" + "ABCDEFGHIJKL" * 6 + "-end"
    expected = first_trip(text, 1)
    assert expected is not None
    assert expected.reason == "ngram-repeat"
    assert expected.channel == "answer"
    assert expected.ngram == "ABCDEFGHIJKL"
    assert expected.count == 6
    assert expected.offset_chars == 6 + 72
    for chunk_size in (2, 5, 7, 13, 100, 500):
        assert first_trip(text, chunk_size) == expected, chunk_size


def test_repeat_threshold_boundary():
    breaker = make_breaker(ngram_size=3, repeat_threshold=3, window_chars=100)
    assert breaker.feed("abcabc") is None
    trip = breaker.feed("abc")
    assert trip is not None
    assert trip.count == 3
    assert trip.offset_chars == 9
    assert trip.ngram == "abc"


def test_channels_are_counted_independently():
    breaker = make_breaker(ngram_size=3, repeat_threshold=3, window_chars=100)
    assert breaker.feed("xyz", "answer") is None
    trip = breaker.feed("abcabcabc", "think")
    assert trip is not None
    assert trip.channel == "think"
    assert trip.ngram == "abc"


def test_thinking_budget_trips_at_exact_offset():
    breaker = make_breaker(window_chars=100, thinking_budget_chars=10)
    assert breaker.feed("x" * 9, "think") is None
    trip = breaker.feed("xxx", "think")
    assert trip is not None
    assert trip.reason == "thinking-budget"
    assert trip.channel == "think"
    assert trip.offset_chars == 10


def test_max_chars_trips_at_exact_offset():
    breaker = make_breaker(window_chars=100, max_chars=5)
    trip = breaker.feed("abcdefgh")
    assert trip is not None
    assert trip.reason == "max-chars"
    assert trip.offset_chars == 5


def test_sliding_window_forgets_old_occurrences():
    breaker = make_breaker(ngram_size=6, repeat_threshold=2, window_chars=12)
    assert breaker.feed("ABCDEF") is None
    assert breaker.feed("0123456789ab") is None  # evicts the first occurrence from the window
    assert breaker.feed("ABCDE") is None
    assert breaker.feed("F") is None  # only one occurrence remains inside the 12-char window
    trip = breaker.feed("ABCDEF")
    assert trip is not None
    assert trip.count == 2


def test_trip_fires_once_and_reset_rearms():
    breaker = make_breaker(ngram_size=3, repeat_threshold=2, window_chars=50)
    assert breaker.feed("abcabc") is not None
    assert breaker.tripped is True
    assert breaker.feed("abcabc") is None
    breaker.reset()
    assert breaker.tripped is False
    assert breaker.feed("abcabc") is not None


def test_invalid_channel_rejected():
    with pytest.raises(ValueError):
        make_breaker().feed("x", "tool")


def test_splitter_chunk_boundaries_match_split_think():
    text = 'lead <think attr="x">hidden </think > tail <thinking>more</thinking> end'
    expected = split_think(text)
    assert "hidden" in expected[1] and "more" in expected[1]
    assert expected[0].startswith("lead") and "tail" in expected[0] and expected[0].endswith("end")
    for size in (1, 2, 3, 7, 100):
        splitter = ThinkStreamSplitter()
        segments: list[tuple[str, str]] = []
        for start in range(0, len(text), size):
            segments.extend(splitter.feed(text[start : start + size]))
        segments.extend(splitter.flush())
        answer = "".join(part for channel, part in segments if channel == "answer")
        think = "".join(part for channel, part in segments if channel == "think")
        assert (answer, think) == expected, size


def test_splitter_handles_partial_tag_across_chunks():
    splitter = ThinkStreamSplitter()
    segments: list[tuple[str, str]] = []
    segments.extend(splitter.feed("hello <thi"))
    segments.extend(splitter.feed("nk>world</think"))
    segments.extend(splitter.feed(">again"))
    segments.extend(splitter.flush())
    answer = "".join(part for channel, part in segments if channel == "answer")
    think = "".join(part for channel, part in segments if channel == "think")
    assert answer == "hello again"
    assert think == "world"


def test_bare_close_token_is_dropped():
    splitter = ThinkStreamSplitter()
    segments: list[tuple[str, str]] = []
    segments.extend(splitter.feed("plain answer"))
    segments.extend(splitter.feed(" more</thi"))
    segments.extend(splitter.feed("nk> after"))
    segments.extend(splitter.flush())
    answer = "".join(part for channel, part in segments if channel == "answer")
    think = "".join(part for channel, part in segments if channel == "think")
    assert answer == "plain answer more after"
    assert think == ""
    assert "</think" not in answer


def test_unclosed_think_flushes_as_think_and_strip_think():
    answer, think = split_think("done <think still going")
    assert answer == "done "
    assert think.strip() == "still going"
    assert strip_think("done <think still going") == "done "


def test_non_think_tags_are_literal():
    assert split_think("a <div>b</div> c") == ("a <div>b</div> c", "")
