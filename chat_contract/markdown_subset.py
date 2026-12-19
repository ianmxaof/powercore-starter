"""Line-oriented markdown subset → tagged plain-text segments for Tk Text styling.

Preview markdown (lite): paragraphs, bullet/numbered lists, sparse bold/code,
fenced blocks, quotes, pipe tables, sparse headings, and http(s) links.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

# Segments are ``(tag, text)`` or ``(tag, text, href)`` when tag is ``link``.
_TAG_NAMES = frozenset(
    {
        "text",
        "h1",
        "h2",
        "h3",
        "bold",
        "italic",
        "code",
        "code_block",
        "quote",
        "list",
        "olist",
        "table",
        "link",
    }
)

_FENCE_OPEN = re.compile(r"^```(\S*)\s*$")
_HEADING = re.compile(r"^(#{1,3})\s+(.*)$")
_QUOTE = re.compile(r"^>\s?(.*)$")
_ULIST = re.compile(r"^[-*]\s+(.*)$")
_OLIST = re.compile(r"^(\d+)\.\s+(.*)$")
_TABLE_SEP = re.compile(r"^\|?(\s*:?-+:?\s*\|)+\s*:?-+:?\s*\|?\s*$")

# Markdown links and bare http(s) URLs before emphasis so labels stay intact.
_INLINE_RE = re.compile(
    r"\[([^\]]+)\]\((https?://[^)\s]+)\)"
    r"|(https?://[^\s<>\"')\]]+)"
    r"|\*\*(.+?)\*\*"
    r"|`([^`]+)`"
    r"|\*(.+?)\*"
    r"|_(.+?)_",
    re.DOTALL,
)

_URL_TRAIL = ".,;:!?)]'\""


def safe_http_url(url: str | None) -> str | None:
    """Return a normalized http(s) URL, or None if unsafe / unparseable."""
    raw = (url or "").strip()
    if not raw:
        return None
    try:
        parsed = urlparse(raw)
    except Exception:  # noqa: BLE001
        return None
    if parsed.scheme not in ("http", "https"):
        return None
    if not parsed.netloc:
        return None
    return raw


def _split_bare_url(url: str) -> tuple[str, str]:
    """Peel trailing sentence punctuation off a bare URL match."""
    trail = ""
    body = url
    while body and body[-1] in _URL_TRAIL:
        trail = body[-1] + trail
        body = body[:-1]
    return body, trail


def _looks_like_table_row(line: str) -> bool:
    s = line.strip()
    if "|" not in s:
        return False
    if _TABLE_SEP.match(s):
        return False
    cells = _split_table_cells(s)
    return len(cells) >= 2


def _split_table_cells(line: str) -> list[str]:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return [c.strip() for c in s.split("|")]


def _format_table_plain(rows: list[list[str]]) -> str:
    if not rows:
        return ""
    widths = [0] * max(len(r) for r in rows)
    for row in rows:
        for i, cell in enumerate(row):
            if i < len(widths):
                widths[i] = max(widths[i], len(cell))

    def fmt(row: list[str]) -> str:
        parts = []
        for i, w in enumerate(widths):
            cell = row[i] if i < len(row) else ""
            parts.append(cell.ljust(w))
        return " | ".join(parts)

    out = [fmt(rows[0])]
    out.append("-+-".join("-" * w for w in widths))
    for row in rows[1:]:
        out.append(fmt(row))
    return "\n".join(out)


def parse_markdown_subset(text: str) -> list[tuple[Any, ...]]:
    """Return ``(tag_name, plain_text[, href])`` segments; fence markers omitted."""
    if not text:
        return []

    segments: list[tuple[Any, ...]] = []
    lines = text.split("\n")
    i = 0
    n = len(lines)

    def _append(tag: str, chunk: str, href: str | None = None) -> None:
        if tag not in _TAG_NAMES:
            tag = "text"
        if not chunk and tag != "link":
            return
        if tag == "link":
            safe = safe_http_url(href)
            if not safe:
                segments.append(("text", chunk or (href or "")))
                return
            segments.append(("link", chunk or safe, safe))
            return
        segments.append((tag, chunk))

    def _append_inline_as(tag: str, body: str) -> None:
        body_segs = _parse_inline_line(body)
        if len(body_segs) == 1 and body_segs[0][0] == "text":
            _append(tag, body_segs[0][1])
            return
        for seg in body_segs:
            if seg[0] == "link":
                _append("link", seg[1], seg[2] if len(seg) > 2 else None)
            elif seg[0] == "text":
                _append(tag, seg[1])
            else:
                segments.append(seg)

    while i < n:
        line = lines[i]
        stripped = line.strip()

        if _FENCE_OPEN.match(stripped):
            i += 1
            block: list[str] = []
            while i < n:
                if lines[i].strip() == "```":
                    i += 1
                    break
                block.append(lines[i])
                i += 1
            body = "\n".join(block)
            if i < n or block:
                _append("code_block", body)
            continue

        # Pipe table: header + separator + zero-or-more rows.
        if (
            i + 1 < n
            and _looks_like_table_row(line)
            and _TABLE_SEP.match(lines[i + 1].strip())
        ):
            rows = [_split_table_cells(line)]
            i += 2  # skip header + sep
            while i < n and _looks_like_table_row(lines[i]):
                rows.append(_split_table_cells(lines[i]))
                i += 1
            plain = _format_table_plain(rows)
            if plain:
                _append("table", plain)
            if i < n:
                _append("text", "\n")
            continue

        heading = _HEADING.match(line)
        if heading:
            level = len(heading.group(1))
            tag = f"h{level}" if level <= 3 else "text"
            _append_inline_as(tag, heading.group(2))
            if i + 1 < n:
                _append("text", "\n")
            i += 1
            continue

        quote = _QUOTE.match(line)
        if quote:
            q_lines: list[str] = []
            while i < n:
                qm = _QUOTE.match(lines[i])
                if not qm:
                    break
                q_lines.append(qm.group(1))
                i += 1
            for qi, qbody in enumerate(q_lines):
                _append_inline_as("quote", qbody)
                if qi + 1 < len(q_lines):
                    _append("quote", "\n")
            if i < n:
                _append("text", "\n")
            continue

        ulist = _ULIST.match(line)
        if ulist:
            _append_inline_as("list", f"• {ulist.group(1)}")
            if i + 1 < n:
                _append("text", "\n")
            i += 1
            continue

        olist = _OLIST.match(line)
        if olist:
            _append_inline_as("olist", f"{olist.group(1)}. {olist.group(2)}")
            if i + 1 < n:
                _append("text", "\n")
            i += 1
            continue

        if stripped == "":
            if i + 1 < n:
                _append("text", "\n")
            i += 1
            continue

        segments.extend(_parse_inline_line(line))
        if i + 1 < n:
            _append("text", "\n")
        i += 1

    return segments


def _parse_inline_line(line: str) -> list[tuple[Any, ...]]:
    out: list[tuple[Any, ...]] = []
    pos = 0
    for m in _INLINE_RE.finditer(line):
        if m.start() > pos:
            out.append(("text", line[pos : m.start()]))
        if m.group(1) is not None:
            href = safe_http_url(m.group(2))
            if href:
                out.append(("link", m.group(1), href))
            else:
                out.append(("text", m.group(0)))
        elif m.group(3) is not None:
            body, trail = _split_bare_url(m.group(3))
            href = safe_http_url(body)
            if href:
                out.append(("link", href, href))
                if trail:
                    out.append(("text", trail))
            else:
                out.append(("text", m.group(3)))
        elif m.group(4) is not None:
            out.append(("bold", m.group(4)))
        elif m.group(5) is not None:
            out.append(("code", m.group(5)))
        elif m.group(6) is not None:
            out.append(("italic", m.group(6)))
        elif m.group(7) is not None:
            out.append(("italic", m.group(7)))
        pos = m.end()
    if pos < len(line):
        out.append(("text", line[pos:]))
    return out
