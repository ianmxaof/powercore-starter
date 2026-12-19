"""Chat history rail helpers — recency buckets shared with Notes assistant."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

DAY = timedelta(days=1)

BUCKET_IDS = ("today", "yesterday", "last7", "last30", "older")


def _parse_updated_at(raw: Any) -> datetime | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _start_of_day(now: datetime) -> datetime:
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


def group_chats_by_recency(
    chats: list[dict[str, Any]],
    *,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Group chat summaries into Cursor-style time buckets (newest first).

    Each returned item is ``{"id": bucket_id, "chats": [...]}``.
    Empty buckets are omitted. Bucket ids: today / yesterday / last7 / last30 / older.
    """
    clock = now if now is not None else datetime.now(timezone.utc)
    if clock.tzinfo is None:
        clock = clock.replace(tzinfo=timezone.utc)

    today_start = _start_of_day(clock)
    yesterday_start = today_start - DAY
    last7_start = today_start - 7 * DAY
    last30_start = today_start - 30 * DAY

    buckets: dict[str, list[dict[str, Any]]] = {bid: [] for bid in BUCKET_IDS}

    def _sort_key(chat: dict[str, Any]) -> str:
        return str(chat.get("updatedAt") or "")

    sorted_chats = sorted(chats, key=_sort_key, reverse=True)
    for chat in sorted_chats:
        t = _parse_updated_at(chat.get("updatedAt"))
        if t is None:
            buckets["older"].append(chat)
            continue
        t = t.astimezone(clock.tzinfo)
        if t >= today_start:
            buckets["today"].append(chat)
        elif t >= yesterday_start:
            buckets["yesterday"].append(chat)
        elif t >= last7_start:
            buckets["last7"].append(chat)
        elif t >= last30_start:
            buckets["last30"].append(chat)
        else:
            buckets["older"].append(chat)

    return [{"id": bid, "chats": buckets[bid]} for bid in BUCKET_IDS if buckets[bid]]


def chat_summaries_from_state(state: dict[str, Any]) -> list[dict[str, Any]]:
    """Flatten history state chats into rail summary rows."""
    out: list[dict[str, Any]] = []
    for chat in state.get("chats") or []:
        if not isinstance(chat, dict) or not isinstance(chat.get("id"), str):
            continue
        msgs = chat.get("messages") or []
        count = chat.get("messageCount")
        if not isinstance(count, int):
            count = len(msgs) if isinstance(msgs, list) else 0
        row: dict[str, Any] = {
            "id": chat["id"],
            "title": str(chat.get("title") or "New chat"),
            "updatedAt": str(chat.get("updatedAt") or ""),
            "messageCount": count,
        }
        if chat.get("archived"):
            row["archived"] = True
        out.append(row)
    return out


def split_active_and_archived(
    summaries: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Split rail summaries into main-rail vs archived lists (newest first)."""
    active: list[dict[str, Any]] = []
    archived: list[dict[str, Any]] = []
    for row in summaries:
        if row.get("archived"):
            archived.append(row)
        else:
            active.append(row)
    archived.sort(key=lambda c: str(c.get("updatedAt") or ""), reverse=True)
    return active, archived
