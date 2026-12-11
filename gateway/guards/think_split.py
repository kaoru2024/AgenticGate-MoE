"""Incremental think/answer splitting, tolerant of chunk boundaries (CONTRACT section 4.4)."""

from __future__ import annotations

_THINK_NAMES = ("think", "thinking")
_OPEN_TAGS = ("<think", "<thinking")
_CLOSE_TAGS = ("</think", "</thinking")
_ANY_TAGS = _OPEN_TAGS + _CLOSE_TAGS


def _find_tag_start(text: str) -> int:
    """Index of the earliest think open/close tag start in text, or -1."""
    lower = text.lower()
    candidates = [index for index in (lower.find("<think"), lower.find("</think")) if index >= 0]
    return min(candidates) if candidates else -1


def _parse_tag(text: str, pos: int) -> tuple[str | None, int] | None:
    """Parse a candidate tag at text[pos] (must be '<').

    Returns (kind, end_index) where kind is "open", "close" or None for a non-think tag.
    Returns None when the tag is not complete yet (no closing angle bracket buffered).
    """
    if pos >= len(text) or text[pos] != "<":
        return None
    end = text.find(">", pos + 1)
    if end < 0:
        return None
    inner = text[pos + 1 : end].strip()
    if not inner:
        return (None, end + 1)
    closing = inner.startswith("/")
    body = inner[1:].strip() if closing else inner
    name = body.split(None, 1)[0].lower() if body else ""
    if name not in _THINK_NAMES:
        return (None, end + 1)
    return ("close" if closing else "open", end + 1)


def _partial_prefix_len(text: str, tags: tuple[str, ...]) -> int:
    lower = text.lower()
    limit = min(len(lower), max(len(tag) for tag in tags))
    for size in range(limit, 0, -1):
        suffix = lower[-size:]
        if any(tag.startswith(suffix) for tag in tags):
            return size
    return 0


def _emit(out: list[tuple[str, str]], channel: str, text: str) -> None:
    if not text:
        return
    if out and out[-1][0] == channel:
        out[-1] = (channel, out[-1][1] + text)
    else:
        out.append((channel, text))


class ThinkStreamSplitter:
    """Stateful splitter: feed arbitrary chunks, get (channel, text) segments.

    Channels are "think" and "answer". Tag text itself is never emitted. Text before the first
    opening tag and after the closing tag is answer; unterminated think text flushes as think.
    """

    def __init__(self) -> None:
        self._mode = "answer"
        self._pending = ""

    @property
    def mode(self) -> str:
        return self._mode

    def feed(self, chunk: str) -> list[tuple[str, str]]:
        if not chunk:
            return []
        self._pending += chunk
        return self._drain(final=False)

    def flush(self) -> list[tuple[str, str]]:
        return self._drain(final=True)

    def reset(self) -> None:
        self._mode = "answer"
        self._pending = ""

    def _drain(self, *, final: bool) -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        while self._pending:
            if self._mode == "answer":
                idx = _find_tag_start(self._pending)
                if idx < 0:
                    if final:
                        _emit(out, "answer", self._pending)
                        self._pending = ""
                    else:
                        keep = _partial_prefix_len(self._pending, _ANY_TAGS)
                        if keep:
                            if len(self._pending) > keep:
                                _emit(out, "answer", self._pending[:-keep])
                            self._pending = self._pending[-keep:]
                        else:
                            _emit(out, "answer", self._pending)
                            self._pending = ""
                    break
                parsed = _parse_tag(self._pending, idx)
                if parsed is None:
                    if final:
                        # Truncated stream in the middle of an opening tag: keep the text before
                        # the tag as answer and treat the rest as (best-effort) think content.
                        _emit(out, "answer", self._pending[:idx])
                        remainder = self._pending[idx:]
                        lowered = remainder.lower()
                        for tag in sorted(_OPEN_TAGS, key=len, reverse=True):
                            if lowered.startswith(tag):
                                remainder = remainder[len(tag):]
                                break
                        _emit(out, "think", remainder)
                        self._pending = ""
                    elif idx > 0:
                        _emit(out, "answer", self._pending[:idx])
                        self._pending = self._pending[idx:]
                    break
                kind, endpos = parsed
                if idx > 0:
                    _emit(out, "answer", self._pending[:idx])
                if kind == "open":
                    self._mode = "think"
                elif kind == "close":
                    # Bare end-of-thinking token (no opening tag seen): drop it, stay in answer.
                    pass
                else:
                    _emit(out, "answer", self._pending[idx:endpos])
                self._pending = self._pending[endpos:]
                continue
            idx = self._pending.lower().find("</think")
            if idx < 0:
                if final:
                    _emit(out, "think", self._pending)
                    self._pending = ""
                else:
                    keep = _partial_prefix_len(self._pending, _CLOSE_TAGS)
                    if keep:
                        if len(self._pending) > keep:
                            _emit(out, "think", self._pending[:-keep])
                        self._pending = self._pending[-keep:]
                    else:
                        _emit(out, "think", self._pending)
                        self._pending = ""
                break
            parsed = _parse_tag(self._pending, idx)
            if parsed is None:
                if idx > 0:
                    _emit(out, "think", self._pending[:idx])
                    self._pending = self._pending[idx:]
                break
            kind, endpos = parsed
            if idx > 0:
                _emit(out, "think", self._pending[:idx])
            if kind == "close":
                self._mode = "answer"
            else:
                _emit(out, "think", self._pending[idx:endpos])
            self._pending = self._pending[endpos:]
        return out


def split_think(text: str) -> tuple[str, str]:
    """Return (answer, think) for a full completion string."""
    splitter = ThinkStreamSplitter()
    segments = splitter.feed(text) if text else []
    segments.extend(splitter.flush())
    answer = "".join(chunk for channel, chunk in segments if channel == "answer")
    think = "".join(chunk for channel, chunk in segments if channel == "think")
    return answer, think


def strip_think(text: str) -> str:
    return split_think(text)[0]
