"""Shared PowerCore chat history load/save and in-memory mutations."""

from __future__ import annotations

import copy
import io
import json
import os
import re
import time
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from vault.paths import chat_history_path, ensure_dirs

_FORK_PREFIX_RE = re.compile(r"^fork\s*[·•\-–—]", re.IGNORECASE)
_SAVE_RETRIES = 3
_SAVE_RETRY_SLEEP_S = 0.05


def empty_state() -> dict[str, Any]:
    return {"version": 1, "activeChatId": None, "chats": []}


_CHATTY_PREFIX_RE = re.compile(
    r"^(hey|hi|hello|please|can you|could you|would you|i need|i want)\b[\s,:—\-]*",
    re.IGNORECASE,
)
_SLASH_CMD_RE = re.compile(r"^/([a-z][\w-]*)\s*([\s\S]*)$", re.IGNORECASE)
# Bare /run <skill-id> (no ask) must not become the lasting title — prefer body.
_RUN_SKILL_ONLY_RE = re.compile(
    r"^/run\s+([a-z][\w.-]*)\s*$",
    re.IGNORECASE,
)
# One-line Hub skill blurbs (not useful as titles). Real H1s like "Article → tool" stay.
_SKILL_BANNER_RE = re.compile(
    r"^(turns an article|##?\s*turns an article|"
    r"two-lane adopt|ranks saved and/or pasted)\b",
    re.IGNORECASE,
)
_MD_HEADING_RE = re.compile(r"^#{1,6}\s+(.+)$")
_EXPORT_BRIEF_RE = re.compile(r"[^a-z0-9]+")


def _clip_title(line: str) -> str:
    line = " ".join((line or "").split()).strip()
    if not line:
        return "New chat"
    return f"{line[:45]}…" if len(line) > 48 else line


def _first_line(text: str) -> str:
    for part in (text or "").splitlines():
        candidate = " ".join(part.split())
        if candidate:
            return candidate
    return ""


def _assistant_semantic_title(messages: list[dict]) -> str | None:
    """First coherent assistant heading/paragraph — skip skill banners and fences."""
    for msg in messages:
        if str(msg.get("role") or "").lower() != "assistant":
            continue
        content = str(msg.get("content") or "")
        if not content.strip():
            continue
        # Prefer a real markdown heading over the Hub one-liner description.
        for part in content.splitlines():
            raw = part.strip()
            if not raw or raw.startswith("<!--") or raw.startswith("```"):
                continue
            heading = _MD_HEADING_RE.match(raw)
            if heading:
                candidate = " ".join(heading.group(1).split()).strip()
                if len(candidate) < 3:
                    continue
                if _SKILL_BANNER_RE.match(candidate):
                    continue
                if _SLASH_CMD_RE.match(candidate) or _RUN_SKILL_ONLY_RE.match(candidate):
                    continue
                return _clip_title(candidate)
        for part in content.splitlines():
            candidate = " ".join(part.split()).strip()
            if len(candidate) < 12:
                continue
            if candidate.startswith("<!--") or candidate.startswith("```"):
                continue
            if _MD_HEADING_RE.match(candidate):
                continue
            if _SKILL_BANNER_RE.match(candidate):
                continue
            if _SLASH_CMD_RE.match(candidate):
                continue
            return _clip_title(candidate)
    return None


def title_looks_like_skill_invoke(title: str) -> bool:
    """True when a stored title is still a slash/run skill echo (refresh when body lands)."""
    t = (title or "").strip()
    if not t or t == "New chat":
        return True
    if _RUN_SKILL_ONLY_RE.match(t):
        return True
    # ``Run: powercore-article-to-tool`` / ``Run: powercore-article-to-tool…``
    m = re.match(r"^Run:\s*([^\s]+)\s*$", t, re.IGNORECASE)
    if m:
        token = m.group(1).rstrip("…").strip()
        if re.match(r"^[a-z][\w.-]*$", token, re.I):
            return True
    return False


def title_from_messages(messages: list[dict]) -> str:
    """Heuristic sidebar title — prefer log body over bare ``/run <skill-id>``.

    Conventions (Hub + Vincent tabs/rail):
    - Bare ``/run skill-id`` → use first coherent assistant heading/paragraph when present;
      otherwise ``New chat`` (never leave the skill id as the lasting title).
    - Other slash commands become ``Verb: rest`` when rest is non-empty.
    - Chatty openers stripped when enough substance remains.
    - Truncate to 48 chars (45 + ellipsis).
    """
    semantic = _assistant_semantic_title(messages or [])
    first_user = next(
        (m for m in messages if m.get("role") == "user" and str(m.get("content", "")).strip()),
        None,
    )
    if not first_user:
        return semantic or "New chat"

    raw = str(first_user.get("content", "")).strip()
    run_only = _RUN_SKILL_ONLY_RE.match(_first_line(raw))
    if run_only:
        return semantic or "New chat"

    slash = _SLASH_CMD_RE.match(raw)
    if slash:
        verb = slash.group(1).capitalize()
        rest = " ".join((slash.group(2) or "").split()).strip()
        # ``/run skill ask…`` — prefer body; fall back to the ask fragment, not the skill id.
        if verb.lower() == "run":
            if semantic:
                return semantic
            # rest may be ``skill-id some ask`` — drop leading skill token when an ask follows
            bits = rest.split(None, 1)
            if len(bits) == 2:
                raw = bits[1]
            elif not bits:
                return "New chat"
            else:
                # ``/run skill-id`` already handled; lone token → New chat
                return "New chat"
        else:
            raw = f"{verb}: {rest}" if rest else verb

    line = _first_line(raw)
    if not line:
        return semantic or "New chat"
    stripped = _CHATTY_PREFIX_RE.sub("", line).strip()
    if len(stripped) >= 8:
        line = stripped[0].upper() + stripped[1:] if stripped else line
    return _clip_title(line)


def _message_text(msg: dict[str, Any]) -> str:
    """Flatten one history message to searchable plain text."""
    raw = msg.get("content")
    if isinstance(raw, list):
        chunks: list[str] = []
        for part in raw:
            if isinstance(part, str):
                chunks.append(part)
            elif isinstance(part, dict):
                chunks.append(str(part.get("text") or part.get("content") or ""))
        body = "\n".join(chunks)
    else:
        body = str(raw or "")
    thinking = str(msg.get("thinking") or "")
    return f"{body}\n{thinking}".strip()


def _match_snippet(blob: str, needle: str, *, radius: int = 42) -> str:
    """Short excerpt around the first hit so Hub can show why it matched."""
    if not blob or not needle:
        return ""
    idx = blob.find(needle)
    if idx < 0:
        return ""
    start = max(0, idx - radius)
    end = min(len(blob), idx + len(needle) + radius)
    snippet = blob[start:end].replace("\n", " ").strip()
    if start > 0:
        snippet = "…" + snippet
    if end < len(blob):
        snippet = snippet + "…"
    return snippet[:160]


def search_chats(state: dict[str, Any], query: str, *, limit: int = 40) -> list[dict[str, Any]]:
    """Rank chats by title + full message body overlap (token + substring).

    Not an embedding index — local, fast, good enough for Hub/Vincent find-previous.
    Multi-word queries require every token (≥2 chars) to appear in title or body.
    Returns summary dicts compatible with history_ui chat rows (id, title, updatedAt, …).
    """
    q = " ".join(str(query or "").split()).strip().lower()
    if not q:
        return []
    tokens = [t for t in re.split(r"[^\w]+", q) if len(t) >= 2]
    # Dedupe while preserving order (repeated words shouldn't relax AND).
    seen: set[str] = set()
    uniq_tokens: list[str] = []
    for t in tokens:
        if t not in seen:
            seen.add(t)
            uniq_tokens.append(t)
    scored: list[tuple[float, dict[str, Any]]] = []
    for chat in state.get("chats") or []:
        if not isinstance(chat, dict):
            continue
        cid = chat.get("id")
        if not isinstance(cid, str) or not cid:
            continue
        title = str(chat.get("title") or "").lower()
        msgs = chat.get("messages") or []
        # Full bodies — prior 4k/msg cap missed keywords deep in long replies.
        body_parts: list[str] = []
        if isinstance(msgs, list):
            for m in msgs:
                if isinstance(m, dict):
                    body_parts.append(_message_text(m).lower())
        body = "\n".join(body_parts)
        blob = f"{title}\n{body}"
        # AND: every token must hit title or body (fine-grained keyword find).
        if uniq_tokens and any(t not in blob for t in uniq_tokens):
            continue
        if not uniq_tokens and q not in blob:
            continue
        score = 0.0
        if q in title:
            score += 80.0
        elif q in body:
            score += 40.0
        for t in uniq_tokens:
            if t in title:
                score += 12.0
            if t in body:
                score += 6.0
        if score <= 0:
            continue
        snippet = _match_snippet(title, q) or _match_snippet(body, q)
        if not snippet and uniq_tokens:
            snippet = _match_snippet(title, uniq_tokens[0]) or _match_snippet(
                body, uniq_tokens[0]
            )
        row: dict[str, Any] = {
            "id": cid,
            "title": str(chat.get("title") or "New chat"),
            "updatedAt": str(chat.get("updatedAt") or ""),
            "messageCount": len(msgs) if isinstance(msgs, list) else 0,
            "score": round(score, 2),
        }
        if snippet:
            row["snippet"] = snippet
        if chat.get("archived"):
            row["archived"] = True
        scored.append((score, row))
    scored.sort(key=lambda pair: (-pair[0], str(pair[1].get("updatedAt") or "")))
    return [row for _, row in scored[: max(1, int(limit))]]


def fork_chat_title(base: str) -> str:
    raw = (base or "").strip() or "New chat"
    line = raw.splitlines()[0] or "New chat"
    short = f"{line[:37]}…" if len(line) > 40 else line
    if _FORK_PREFIX_RE.match(short):
        return short
    return f"Fork · {short}"


def _normalize_state(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return empty_state()
    version = raw.get("version")
    if version != 1:
        return empty_state()
    chats_raw = raw.get("chats")
    if not isinstance(chats_raw, list):
        return empty_state()
    chats: list[dict[str, Any]] = []
    for item in chats_raw:
        if isinstance(item, dict) and isinstance(item.get("id"), str):
            chats.append(copy.deepcopy(item))
    active = raw.get("activeChatId")
    active_id = active if isinstance(active, str) else None
    if active_id and not any(c.get("id") == active_id for c in chats):
        active_id = chats[0]["id"] if chats else None
    return {"version": 1, "activeChatId": active_id, "chats": chats}


def load_history(path: Path | None = None) -> dict[str, Any]:
    target = path or chat_history_path()
    try:
        if not target.is_file():
            return empty_state()
        text = target.read_text(encoding="utf-8")
        return _normalize_state(json.loads(text))
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return empty_state()


def _atomic_write_json(target: Path, payload: dict[str, Any]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".tmp")
    data = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    last_err: OSError | None = None
    for attempt in range(_SAVE_RETRIES):
        try:
            with open(tmp, "w", encoding="utf-8") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, target)
            return
        except OSError as exc:
            last_err = exc
            if tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass
            if attempt + 1 < _SAVE_RETRIES:
                time.sleep(_SAVE_RETRY_SLEEP_S)
    if last_err is not None:
        raise last_err


def save_history(state: dict[str, Any], path: Path | None = None) -> None:
    target = path or chat_history_path()
    ensure_dirs()
    normalized = _normalize_state(state)
    _atomic_write_json(target, normalized)


def upsert_chat(state: dict[str, Any], chat: dict[str, Any]) -> dict[str, Any]:
    base = _normalize_state(state)
    chat_id = chat.get("id")
    if not isinstance(chat_id, str) or not chat_id:
        raise ValueError("chat.id is required")
    others = [c for c in base["chats"] if c.get("id") != chat_id]
    merged = copy.deepcopy(chat)
    messages = merged.get("messages") or []
    computed = title_from_messages(messages)
    existing = str(merged.get("title") or "").strip()
    # Refresh when empty, still "New chat", or stuck on a bare /run skill echo.
    if not existing or title_looks_like_skill_invoke(existing):
        merged["title"] = computed
    else:
        merged["title"] = existing
    merged["updatedAt"] = merged.get("updatedAt") or _iso_now()
    if not merged.get("createdAt"):
        merged["createdAt"] = merged["updatedAt"]
    chats = sorted([merged, *others], key=lambda c: str(c.get("updatedAt") or ""), reverse=True)
    return {"version": 1, "activeChatId": chat_id, "chats": chats}


def delete_chat(state: dict[str, Any], chat_id: str) -> dict[str, Any]:
    base = _normalize_state(state)
    chats = [c for c in base["chats"] if c.get("id") != chat_id]
    active = base["activeChatId"]
    if active == chat_id:
        # Prefer next non-archived chat when clearing active.
        next_active = next(
            (c["id"] for c in chats if not c.get("archived")),
            chats[0]["id"] if chats else None,
        )
        active = next_active
    return {"version": 1, "activeChatId": active, "chats": chats}


def archive_chat(state: dict[str, Any], chat_id: str) -> dict[str, Any]:
    """Soft-hide a chat from the main rail (``archived: true``)."""
    return _set_chat_archived(state, chat_id, archived=True)


def unarchive_chat(state: dict[str, Any], chat_id: str) -> dict[str, Any]:
    """Restore a chat to the main rail."""
    return _set_chat_archived(state, chat_id, archived=False)


def _set_chat_archived(
    state: dict[str, Any],
    chat_id: str,
    *,
    archived: bool,
) -> dict[str, Any]:
    base = _normalize_state(state)
    chats: list[dict[str, Any]] = []
    found = False
    for chat in base["chats"]:
        item = copy.deepcopy(chat)
        if item.get("id") == chat_id:
            found = True
            if archived:
                item["archived"] = True
            else:
                item.pop("archived", None)
            item["updatedAt"] = _iso_now()
        chats.append(item)
    if not found:
        return base
    active = base["activeChatId"]
    if archived and active == chat_id:
        active = next(
            (c["id"] for c in chats if c.get("id") != chat_id and not c.get("archived")),
            None,
        )
    chats = sorted(chats, key=lambda c: str(c.get("updatedAt") or ""), reverse=True)
    return {"version": 1, "activeChatId": active, "chats": chats}


def _export_date_stamp(chat: dict[str, Any]) -> str:
    """UTC YYYY-MM-DD from chat updatedAt/createdAt, else now."""
    for key in ("updatedAt", "createdAt"):
        raw = str(chat.get(key) or "").strip()
        if not raw:
            continue
        # Accept ``2026-11-03T…`` or date-only.
        try:
            if raw.endswith("Z"):
                raw = raw[:-1] + "+00:00"
            dt = datetime.fromisoformat(raw)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc).strftime("%Y-%m-%d")
        except ValueError:
            m = re.match(r"^(\d{4}-\d{2}-\d{2})", raw)
            if m:
                return m.group(1)
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _export_uid8(chat: dict[str, Any]) -> str:
    raw = re.sub(r"[^A-Za-z0-9]", "", str(chat.get("id") or ""))
    return (raw[:8] or "chat").lower()


def export_display_title(chat: dict[str, Any]) -> str:
    """Human title for export H1 / brief — body wins over bare ``/run`` skill echoes."""
    messages = chat.get("messages") or []
    if not isinstance(messages, list):
        messages = []
    title = title_from_messages(messages) if messages else ""
    if not title or title_looks_like_skill_invoke(title):
        title = str(chat.get("title") or "").strip()
    if not title or title_looks_like_skill_invoke(title):
        return "chat"
    return title


def _export_brief_slug(chat: dict[str, Any]) -> str:
    """Semantic brief from body title, never a bare /run skill id."""
    title = export_display_title(chat)
    slug = _EXPORT_BRIEF_RE.sub("-", title.lower()).strip("-")
    slug = re.sub(r"-{2,}", "-", slug).strip("-") or "chat"
    return slug[:48].rstrip("-") or "chat"


def _export_ts_compact(chat: dict[str, Any]) -> str:
    """UTC ``YYYYMMDD-HHMMSS`` from chat updated/created, else now."""
    for key in ("updatedAt", "updated_at", "createdAt", "created_at"):
        raw = str(chat.get(key) or "").strip()
        if not raw:
            continue
        try:
            if raw.endswith("Z"):
                raw = raw[:-1] + "+00:00"
            dt = datetime.fromisoformat(raw)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            dt = dt.astimezone(timezone.utc)
            return dt.strftime("%Y%m%d-%H%M%S")
        except ValueError:
            continue
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")


def export_basename_for_chat(
    chat: dict[str, Any],
    *,
    surface: str = "vincent",
    scope: str = "chat",
) -> str:
    """Phase 3 LOCKED stem: ``pc-{surface}-{scope}-{slug}-{YYYYMMDD-HHMMSS}``.

    Slug from rail/body title (kebab). Skill slash names never win.
    """
    title = export_display_title(chat)
    if not title or title_looks_like_skill_invoke(title):
        slug = _export_brief_slug(chat)
    else:
        slug = _EXPORT_BRIEF_RE.sub("-", title.lower()).strip("-")
        slug = re.sub(r"-{2,}", "-", slug).strip("-") or "chat"
        slug = slug[:48].rstrip("-") or "chat"
    surf = re.sub(r"[^a-z0-9]+", "-", str(surface or "vincent").lower()).strip("-") or "vincent"
    sc = re.sub(r"[^a-z0-9]+", "-", str(scope or "chat").lower()).strip("-") or "chat"
    return f"pc-{surf}-{sc}-{slug}-{_export_ts_compact(chat)}"


def format_chat_markdown(chat: dict[str, Any]) -> str:
    """Plain markdown export of one chat (title + turns) for Save As.

    Includes assistant ``thinking`` when present (Hub/Vault store it as a
    separate message key — omitting it made exports look shorter than the UI).
    """
    title = export_display_title(chat)
    lines = [f"# {title}", ""]
    messages = chat.get("messages") or []
    if not isinstance(messages, list):
        messages = []
    for msg in messages:
        if not isinstance(msg, dict):
            continue
        role = str(msg.get("role") or "").strip().lower()
        content = str(msg.get("content") or "").rstrip()
        thinking = str(msg.get("thinking") or "").rstrip()
        if role == "user":
            heading = "You"
        elif role == "assistant":
            heading = "Assistant"
        elif role:
            heading = role.capitalize()
        else:
            heading = "Message"
        lines.append(f"## {heading}")
        if thinking:
            lines.append("### Thinking")
            lines.append(thinking)
            lines.append("")
            lines.append("### Answer")
        lines.append(content if content else "_(empty)_")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def build_chats_export_zip(state: dict[str, Any]) -> bytes:
    """Zip every chat in history as markdown (active at root, archived under ``archived/``).

    Duplicate titles get ``-2``, ``-3``, … suffixes. Empty history → empty zip bytes
    (caller decides 404 vs download).
    """
    base = _normalize_state(state)
    used: dict[str, int] = {}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for chat in base["chats"]:
            if not isinstance(chat, dict):
                continue
            stem = export_basename_for_chat(chat)
            prefix = "archived/" if chat.get("archived") else ""
            key = f"{prefix}{stem}"
            n = used.get(key, 0) + 1
            used[key] = n
            name = f"{prefix}{stem}.md" if n == 1 else f"{prefix}{stem}-{n}.md"
            zf.writestr(name, format_chat_markdown(chat))
    return buf.getvalue()


def set_active_chat(state: dict[str, Any], chat_id: str | None) -> dict[str, Any]:
    base = _normalize_state(state)
    if chat_id is not None and not any(c.get("id") == chat_id for c in base["chats"]):
        return base
    return {**base, "activeChatId": chat_id}


def fork_chat(state: dict[str, Any], chat_id: str, through_index: int) -> dict[str, Any]:
    base = _normalize_state(state)
    parent = next((c for c in base["chats"] if c.get("id") == chat_id), None)
    if parent is None:
        return base
    messages = parent.get("messages") or []
    if through_index < 0 or through_index >= len(messages):
        return base
    cloned = copy.deepcopy(messages[: through_index + 1])
    new_id = str(uuid.uuid4())
    now = _iso_now()
    parent_title = parent.get("title") or title_from_messages(messages)
    new_chat = {
        "id": new_id,
        "title": fork_chat_title(str(parent_title)),
        "messages": cloned,
        "createdAt": now,
        "updatedAt": now,
    }
    if parent.get("source"):
        new_chat["source"] = parent["source"]
    return upsert_chat(base, new_chat)


def enforce_cap(state: dict[str, Any], max_chats: int = 100) -> dict[str, Any]:
    base = _normalize_state(state)
    if max_chats < 1:
        return {**base, "chats": [], "activeChatId": None}
    chats = sorted(base["chats"], key=lambda c: str(c.get("updatedAt") or ""), reverse=True)
    if len(chats) <= max_chats:
        return base
    kept = chats[:max_chats]
    active = base["activeChatId"]
    if active not in {c.get("id") for c in kept}:
        active = kept[0]["id"] if kept else None
    return {"version": 1, "activeChatId": active, "chats": kept}


def _iso_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
