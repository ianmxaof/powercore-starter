"""Split model self-talk / chain-of-thought from the visible answer.

Ports Notes ``assistantThinking.ts`` for Vault Vincent (Featherless / Qwen-style
``<think>`` fences and OpenAI-compatible ``reasoning_content`` deltas).
"""

from __future__ import annotations

from dataclasses import dataclass

OPEN_TAGS = ("<think>", "<thinking>", "<thought>")
CLOSE_TAGS = ("</think>", "</thinking>", "</thought>")
_MAX_TAG_LEN = max(len(t) for t in (*OPEN_TAGS, *CLOSE_TAGS))


@dataclass(frozen=True)
class ParsedThinking:
    thinking: str
    answer: str
    had_thinking: bool


@dataclass(frozen=True)
class ThinkingStreamDeltas:
    thinking_delta: str
    answer_delta: str


def _lower_index(haystack: str, needle: str, start: int = 0) -> int:
    return haystack.lower().find(needle.lower(), start)


def _find_open(s: str, start: int = 0) -> tuple[int, int] | None:
    best: tuple[int, int] | None = None
    for tag in OPEN_TAGS:
        idx = _lower_index(s, tag, start)
        if idx < 0:
            continue
        if best is None or idx < best[0]:
            best = (idx, len(tag))
    return best


def _find_close(s: str, start: int = 0) -> tuple[int, int] | None:
    best: tuple[int, int] | None = None
    for tag in CLOSE_TAGS:
        idx = _lower_index(s, tag, start)
        if idx < 0:
            continue
        if best is None or idx < best[0]:
            best = (idx, len(tag))
    return best


def _ends_with_partial_tag(s: str) -> bool:
    tail = s[-_MAX_TAG_LEN:].lower()
    for tag in (*OPEN_TAGS, *CLOSE_TAGS):
        t = tag.lower()
        for n in range(1, len(t)):
            if tail.endswith(t[:n]):
                return True
    return False


def parse_assistant_thinking(raw: str) -> ParsedThinking:
    """Parse a finished (or partial) completion into thinking + answer.

    Coalesces *all* think fences. Providers that stream ``reasoning_content``
    (Featherless/Qwen, DeepSeek) wrap each delta as ``<think>…</think>``, so a
    single first-fence split leaves the rest as visible tag soup in the answer.
    """
    if not raw:
        return ParsedThinking("", "", False)

    thinking_parts: list[str] = []
    answer_parts: list[str] = []
    pos = 0
    had = False
    n = len(raw)

    while pos < n:
        open_hit = _find_open(raw, pos)
        if open_hit is None:
            remainder = raw[pos:]
            if not had:
                close_only = _find_close(remainder)
                if close_only is not None and close_only[0] > 0:
                    idx, length = close_only
                    return ParsedThinking(
                        remainder[:idx].strip(),
                        remainder[idx + length :].strip(),
                        True,
                    )
            answer_parts.append(remainder)
            break

        open_idx, open_len = open_hit
        if open_idx > pos:
            answer_parts.append(raw[pos:open_idx])
        had = True
        after = open_idx + open_len
        close_hit = _find_close(raw, after)
        if close_hit is None:
            thinking_parts.append(raw[after:])
            break
        close_idx, close_len = close_hit
        thinking_parts.append(raw[after:close_idx])
        pos = close_idx + close_len

    thinking = "".join(thinking_parts).strip()
    answer = "".join(answer_parts).strip()
    return ParsedThinking(thinking, answer, had)


class ThinkingStreamParser:
    """Incremental splitter for streamed completions; holds back partial tags."""

    def __init__(self) -> None:
        self._raw = ""
        self._buffer = ""
        self._phase = "answer"  # or "thinking"
        self._thinking = ""
        self._answer = ""
        self._emitted_thinking = 0
        self._emitted_answer = 0

    def push(self, delta: str) -> ThinkingStreamDeltas:
        if not delta:
            return ThinkingStreamDeltas("", "")
        self._raw += delta
        self._buffer += delta
        self._drain(False)
        return self._take_deltas()

    def finish(self) -> ParsedThinking:
        self._drain(True)
        parsed = parse_assistant_thinking(self._raw)
        # Prefer live accumulation; fall back to full parse only when both
        # buffers are empty (orphan-close / no incremental tags seen).
        live = bool(self._thinking or self._answer)
        thinking = (self._thinking if live else parsed.thinking).strip()
        answer = (self._answer if live else parsed.answer).strip()
        return ParsedThinking(
            thinking,
            answer,
            bool(thinking) or parsed.had_thinking,
        )

    def _take_deltas(self) -> ThinkingStreamDeltas:
        thinking_delta = self._thinking[self._emitted_thinking :]
        answer_delta = self._answer[self._emitted_answer :]
        self._emitted_thinking = len(self._thinking)
        self._emitted_answer = len(self._answer)
        return ThinkingStreamDeltas(thinking_delta, answer_delta)

    def _drain(self, flush_all: bool) -> None:
        guard = 0
        while self._buffer and guard < 10_000:
            guard += 1
            if self._phase == "answer":
                open_hit = _find_open(self._buffer)
                if open_hit is not None:
                    idx, length = open_hit
                    self._answer += self._buffer[:idx]
                    self._buffer = self._buffer[idx + length :]
                    self._phase = "thinking"
                    continue
                if not flush_all and _ends_with_partial_tag(self._buffer):
                    keep = min(_MAX_TAG_LEN - 1, len(self._buffer))
                    emit = self._buffer[: len(self._buffer) - keep]
                    if not emit:
                        break
                    self._answer += emit
                    self._buffer = self._buffer[len(emit) :]
                    break
                self._answer += self._buffer
                self._buffer = ""
                break

            close_hit = _find_close(self._buffer)
            if close_hit is not None:
                idx, length = close_hit
                self._thinking += self._buffer[:idx]
                self._buffer = self._buffer[idx + length :]
                self._phase = "answer"
                continue
            if not flush_all and _ends_with_partial_tag(self._buffer):
                keep = min(_MAX_TAG_LEN - 1, len(self._buffer))
                emit = self._buffer[: len(self._buffer) - keep]
                if not emit:
                    break
                self._thinking += emit
                self._buffer = self._buffer[len(emit) :]
                break
            self._thinking += self._buffer
            self._buffer = ""
            break
