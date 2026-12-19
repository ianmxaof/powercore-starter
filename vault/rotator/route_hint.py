"""Auto-route hint: prompt-size ordering for the local (Free Roster) hop (pure; no I/O)."""

from __future__ import annotations

import re
from typing import Any

DEFAULT_SHORT_TOKENS = 2000
DEFAULT_LONG_TOKENS = 6000

# Explicit agent tags on the last user message (case-insensitive).
_SUBTASK_TAG_RE = re.compile(
    r"(?:\[subtask\]|#subtask|(?:^|\n)\s*subtask\s*:)",
    re.IGNORECASE,
)


def _chars(msg: Any) -> int:
    if not isinstance(msg, dict):
        return 0
    content = msg.get("content")
    return len(content) if isinstance(content, str) else len(str(content or ""))


def _last_user_content(messages: list[dict] | None) -> str:
    for m in reversed(messages or []):
        if not isinstance(m, dict):
            continue
        if str(m.get("role") or "").strip().lower() != "user":
            continue
        content = m.get("content")
        text = content if isinstance(content, str) else str(content or "")
        text = text.strip()
        if text:
            return text
    return ""


def is_subtask_tagged(
    messages: list[dict] | None,
    route_override: dict[str, Any] | None = None,
) -> bool:
    """True when the caller marked this turn as a cheap subtask.

    Markers (last user message, case-insensitive): ``[subtask]``, ``#subtask``,
    or a line/prefix ``subtask:``. Programmatic: ``route_override.subtask`` truthy.
    """
    if isinstance(route_override, dict) and route_override.get("subtask"):
        return True
    text = _last_user_content(messages)
    return bool(text and _SUBTASK_TAG_RE.search(text))


def estimate_tokens(messages: list[dict] | None, system: str | None = "") -> int:
    """Rough prompt size: total content chars / 4 (system prompt included)."""
    total = len(system or "") + sum(_chars(m) for m in (messages or []))
    return total // 4


def positive_int_or_default(val: Any, default: int) -> int:
    try:
        n = int(val)
    except (TypeError, ValueError):
        return default
    return n if n > 0 else default


def apply_route_hint(
    ordered: list[tuple[dict[str, Any], str | None]],
    *,
    sticky_provider: str | None,
    est_tokens: int,
    short_tokens: int = DEFAULT_SHORT_TOKENS,
    long_tokens: int = DEFAULT_LONG_TOKENS,
) -> tuple[list[tuple[dict[str, Any], str | None]], str | None]:
    """Reorder the non-sticky tail around ``local``; return (new_order, log_note|None).

    - Sticky (explicit pin) stays first and untouched.
    - est <= short: ``local`` to the front of the tail (cheap/free first).
    - est >= long: ``local`` to the end of the tail (small windows).
    - Between thresholds (or short >= est >= long overlap: short wins): unchanged.
    - Other providers keep their relative order; no other provider is tier-aware.
    """
    sp = (sticky_provider or "").strip().lower()
    head_n = 0
    if ordered and sp and str(ordered[0][0].get("provider") or "").strip().lower() == sp:
        head_n = 1
    head, tail = list(ordered[:head_n]), list(ordered[head_n:])

    def is_local(pair: tuple[dict[str, Any], str | None]) -> bool:
        return str(pair[0].get("provider") or "").strip().lower() == "local"

    locals_ = [p for p in tail if is_local(p)]
    others = [p for p in tail if not is_local(p)]
    if not locals_:
        return list(ordered), None

    if est_tokens <= short_tokens:
        new_tail, note = locals_ + others, "route_hint short: local first"
    elif est_tokens >= long_tokens:
        new_tail, note = others + locals_, "route_hint long: local last"
    else:
        return list(ordered), None

    if new_tail == tail:
        return list(ordered), None
    return head + new_tail, note
