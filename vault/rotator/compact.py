"""Per-call history compaction for Vincent Ask (pure; no I/O)."""

from __future__ import annotations

from typing import Any

from vault.rotator.vision import content_char_len, strip_image_parts

# Conservative defaults: ~20 exchanges / ~12k tokens at ~4 chars per token.
# Local Free Roster models often have 4-8k windows, so this is a ceiling, not a target;
# tune per operator via prefs ``max_history_turns`` / ``max_history_chars``.
DEFAULT_MAX_TURNS = 40
DEFAULT_MAX_CHARS = 48000


def _chars(msg: dict[str, Any]) -> int:
    return content_char_len(msg.get("content"))


def _limit(value: Any) -> int | None:
    """Positive int -> limit; 0/None/invalid -> no limit."""
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


def compact_messages(
    messages: list[dict] | None,
    *,
    max_turns: int | None = DEFAULT_MAX_TURNS,
    max_chars: int | None = DEFAULT_MAX_CHARS,
) -> list[dict]:
    """Return a new list with the oldest non-system messages dropped to fit limits.

    - ``max_turns`` caps non-system messages (one turn = one message); ``max_chars``
      caps total content characters (system messages count, but are never dropped).
    - System messages are always kept. The latest user message (and anything after
      it) is always kept even if it alone exceeds the limits.
    - Drops oldest first, keeps a contiguous recent suffix, never splits or reorders.
    - ``0``/``None`` for a limit disables that limit; both disabled = pass-through copy.
    - Image parts are stripped from **retained** history (never keep data URLs).
    - Never mutates ``messages``.
    """
    msgs = list(messages or [])
    turns_cap = _limit(max_turns)
    chars_cap = _limit(max_chars)
    if turns_cap is None and chars_cap is None:
        last_user_passthrough = max(
            (i for i, m in enumerate(msgs) if isinstance(m, dict) and m.get("role") == "user"),
            default=None,
        )
        out_passthrough: list[Any] = []
        for i, m in enumerate(msgs):
            if not isinstance(m, dict):
                out_passthrough.append(m)
            elif last_user_passthrough is not None and i == last_user_passthrough:
                out_passthrough.append(dict(m))
            else:
                out_passthrough.append(strip_image_parts(m))
        return out_passthrough

    last_user = max(
        (i for i, m in enumerate(msgs) if isinstance(m, dict) and m.get("role") == "user"),
        default=None,
    )
    forced_from = last_user if last_user is not None else len(msgs)

    keep = [False] * len(msgs)
    turns = 0
    chars = 0
    for i, m in enumerate(msgs):
        if not isinstance(m, dict):
            continue
        if m.get("role") == "system":
            keep[i] = True
            chars += _chars(m)
        elif i >= forced_from:
            keep[i] = True
            turns += 1
            chars += _chars(m)

    for i in range(forced_from - 1, -1, -1):
        m = msgs[i]
        if not isinstance(m, dict) or m.get("role") == "system":
            continue
        c = _chars(m)
        if turns_cap is not None and turns + 1 > turns_cap:
            break
        if chars_cap is not None and chars + c > chars_cap:
            break
        keep[i] = True
        turns += 1
        chars += c

    # Keep image_url on the latest user turn (live ask); strip from older retained history.
    out: list[dict] = []
    for i, m in enumerate(msgs):
        if not keep[i]:
            continue
        if not isinstance(m, dict):
            out.append(m)
            continue
        if last_user is not None and i == last_user:
            out.append(dict(m))
        else:
            out.append(strip_image_parts(m))
    return out
