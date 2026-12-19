"""Scrub API-key-shaped tokens from Vincent chat surfaces.

Never leave a full secret in model replies, failover logs, or page_context
echoed back to the UI. Prefers short previews (prefix…suffix).

Does **not** treat snake_case identifiers, file paths, or letter-only words as
secrets — those false positives were mangling Hub/Vault transcripts
(``undocumented_capability`` → ``undocu…lity``).
"""

from __future__ import annotations

import re

_SECRET_PREFIX = re.compile(
    r"^(?:sk-|pk_|r8_|ghp_|gho_|github_pat_|glft-|xox[baprs]-|AIza|AQ\.|tskey-|csk-|nvapi-|"
    r"gsk_|sk-ant-|sk-or-|fe_oa_|doo_v1_|do_oa_|vck_)",
    re.I,
)
_BASIC_AUTH = re.compile(r"^[A-Za-z0-9_-]{6,}:[A-Za-z0-9._\-+/=]{16,}$")
_SNAKE = re.compile(r"^[a-z][a-z0-9]*(?:_[a-z0-9]+)+$")
_KEBAB = re.compile(r"^[a-z][a-z0-9]*(?:-[a-z0-9]+)+$")
_IDENT = re.compile(r"^[A-Za-z][A-Za-z0-9]{0,63}$")
_OPAQUE = re.compile(r"^[A-Za-z0-9._\-+/=]+$")
_URLISH = re.compile(r"^https?://", re.I)
_TOKEN_SPLIT = re.compile(r"[^\s\"'`<>]+")
_STRIP_WRAP = re.compile(r"^[\'\"`(\[{<]+|[)\'\"`\]}>.,;:!?]+$")


def value_preview(value: str) -> str:
    v = str(value or "")
    if len(v) <= 12:
        return f"{v[:2]}…" if len(v) > 2 else "…"
    return f"{v[:6]}…{v[-4:]}"


def _looks_like_path_or_identifier(t: str) -> bool:
    # Paths use / or \ but not base64 padding (+/=).
    if ("/" in t or "\\" in t) and not any(c in t for c in "+="):
        return True
    if _SNAKE.fullmatch(t) or _KEBAB.fullmatch(t):
        return True
    if _IDENT.fullmatch(t) and not any(c.isdigit() for c in t):
        return True
    return False


def looks_like_secret_token(value: str) -> bool:
    t = str(value or "").strip()
    if len(t) < 12 or len(t) > 600:
        return False
    if any(c.isspace() for c in t):
        return False
    if "…" in t or "..." in t:
        return False
    if _URLISH.match(t):
        return False
    if _SECRET_PREFIX.match(t):
        return True
    if _BASIC_AUTH.fullmatch(t):
        return True
    if _looks_like_path_or_identifier(t):
        return False
    if len(t) >= 24 and _OPAQUE.fullmatch(t):
        has_digit = any(c.isdigit() for c in t)
        has_letter = any(c.isalpha() for c in t)
        if has_digit and has_letter:
            return True
    return False


def redact_secrets_in_text(text: str | None) -> str:
    raw = "" if text is None else str(text)
    if not raw:
        return raw

    def _sub(m: re.Match[str]) -> str:
        tok = m.group(0)
        cleaned = _STRIP_WRAP.sub("", tok)
        if looks_like_secret_token(cleaned):
            return tok.replace(cleaned, value_preview(cleaned), 1)
        return tok

    return _TOKEN_SPLIT.sub(_sub, raw)


def _sanitize_content(content: object) -> object:
    if isinstance(content, str):
        return redact_secrets_in_text(content)
    if isinstance(content, list):
        parts: list[object] = []
        for part in content:
            if not isinstance(part, dict):
                parts.append(part)
                continue
            p = dict(part)
            if p.get("type") == "text" and isinstance(p.get("text"), str):
                p["text"] = redact_secrets_in_text(p["text"])
            parts.append(p)
        return parts
    return content


def sanitize_messages(messages: list[dict] | None) -> list[dict]:
    out: list[dict] = []
    for m in messages or []:
        if not isinstance(m, dict):
            continue
        row = dict(m)
        if "content" in row:
            row["content"] = _sanitize_content(row.get("content"))
        out.append(row)
    return out
