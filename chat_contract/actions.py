"""Pure helpers for copy/fork/redo on assistant chat turns."""

from __future__ import annotations

import copy
from typing import Any


def clone_messages_through_index(
    messages: list[dict[str, Any]],
    index: int,
) -> list[dict[str, Any]]:
    """Deep-clone messages from the start through ``index`` (inclusive)."""
    if index < 0 or index >= len(messages):
        return []
    return copy.deepcopy(messages[: index + 1])


def redo_truncate(
    messages: list[dict[str, Any]],
    assistant_index: int,
) -> tuple[list[dict[str, Any]], str | None]:
    """Drop the assistant turn and later messages; return prior user content.

    When no prior user message exists, return ``(messages, None)`` unchanged
    (no-op). Otherwise return ``(truncated_through_prior_user, prior_content)``.
    """
    if assistant_index < 0 or assistant_index >= len(messages):
        return copy.deepcopy(messages), None

    truncated = copy.deepcopy(messages[:assistant_index])
    prior: str | None = None
    for i in range(len(truncated) - 1, -1, -1):
        if truncated[i].get("role") == "user":
            prior = str(truncated[i].get("content") or "")
            break

    if prior is None:
        return copy.deepcopy(messages), None
    return truncated, prior
