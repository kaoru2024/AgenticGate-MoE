"""Streaming loop breaker: incremental n-gram repeats plus character budgets (CONTRACT 4.4)."""

from __future__ import annotations

from dataclasses import dataclass

from ..config import LoopBreakerConfig

_CHANNELS = ("think", "answer")


@dataclass(frozen=True, slots=True)
class Trip:
    """A fired guard; offset_chars is channel-relative (characters consumed on that channel)."""

    reason: str
    channel: str
    offset_chars: int
    ngram: str = ""
    count: int = 0


class _ChannelState:
    __slots__ = ("buf", "head", "counts", "total")

    def __init__(self) -> None:
        self.buf: list[str] = []
        self.head = 0
        self.counts: dict[str, int] = {}
        self.total = 0


class LoopBreaker:
    """Incremental n-gram repeat detector over a sliding character window.

    Detection is chunk-boundary independent: a Trip fires on the character that completes the
    repeat_threshold-th occurrence of an n-gram. One Trip per instance lifetime; reset() re-arms.
    Channels are counted independently (a loop in visible answer differs from one while thinking).

    Limit order when one character hits several limits: ngram-repeat, thinking-budget, max-chars.
    """

    def __init__(self, cfg: LoopBreakerConfig) -> None:
        self.cfg = cfg
        self._states = {name: _ChannelState() for name in _CHANNELS}
        self._trip: Trip | None = None

    @property
    def tripped(self) -> bool:
        return self._trip is not None

    @property
    def trip(self) -> Trip | None:
        return self._trip

    def reset(self) -> None:
        self._states = {name: _ChannelState() for name in _CHANNELS}
        self._trip = None

    def feed(self, text: str, channel: str = "answer") -> Trip | None:
        if channel not in _CHANNELS:
            raise ValueError(f"channel must be one of {_CHANNELS}, got {channel!r}")
        if not text or self._trip is not None:
            return None
        cfg = self.cfg
        size = cfg.ngram_size
        window = cfg.window_chars
        state = self._states[channel]
        for char in text:
            state.buf.append(char)
            state.total += 1
            while len(state.buf) - state.head > window:
                if window >= size and len(state.buf) - state.head >= size:
                    oldest = "".join(state.buf[state.head : state.head + size])
                    remaining = state.counts.get(oldest, 0) - 1
                    if remaining > 0:
                        state.counts[oldest] = remaining
                    else:
                        state.counts.pop(oldest, None)
                state.head += 1
            if state.head > 8192:
                state.buf = state.buf[state.head :]
                state.head = 0
            if window >= size and len(state.buf) - state.head >= size:
                gram = "".join(state.buf[-size:])
                occurrences = state.counts.get(gram, 0) + 1
                state.counts[gram] = occurrences
                if occurrences >= cfg.repeat_threshold:
                    return self._fire("ngram-repeat", channel, state.total, gram, occurrences)
            if channel == "think" and cfg.thinking_budget_chars > 0 and state.total >= cfg.thinking_budget_chars:
                return self._fire("thinking-budget", channel, state.total)
            if cfg.max_chars > 0 and state.total >= cfg.max_chars:
                return self._fire("max-chars", channel, state.total)
        return None

    def _fire(self, reason: str, channel: str, offset: int, ngram: str = "", count: int = 0) -> Trip:
        self._trip = Trip(reason=reason, channel=channel, offset_chars=offset, ngram=ngram, count=count)
        return self._trip
