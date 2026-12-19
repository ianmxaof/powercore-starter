"""Additive secret-card field rows + key-in-URL segment helpers."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import parse_qs, urlparse

FIELD_KINDS = frozenset({"api", "secret", "endpoint"})


def fields_to_legacy(fields: list[dict[str, Any]]) -> dict[str, str | None]:
    """First api / secret / endpoint values for CredMan + legacy columns."""
    api = secret = endpoint = None
    for row in fields:
        kind = row.get("kind")
        val = str(row.get("value") or "").strip() or None
        if kind == "api" and api is None:
            api = val
        elif kind == "secret" and secret is None:
            secret = val
        elif kind == "endpoint" and endpoint is None:
            endpoint = val
    return {"api": api, "secret": secret, "endpoint": endpoint}


def extract_query_secret(url: str) -> str | None:
    """Return the first query value that looks like a key segment (after '=' / before '&').

    Prefers common key param names; otherwise returns the first non-empty query value.
    Also recognizes ``Authorization: Bearer …`` and bare ``Bearer …`` in pasted code.
    """
    raw = (url or "").strip()
    if not raw:
        return None
    # Header / Bearer forms (curl -H, fetch headers) — before URL parse.
    m = re.search(
        r"(?i)(?:authorization\s*[:=]\s*)?(?:Bearer)\s+([A-Za-z0-9._\-+=/]{12,})",
        raw,
    )
    if m:
        return m.group(1).strip()
    m = re.search(
        r"(?i)(?:x-api-key|api[_-]?key|access[_-]?token)\s*[:=]\s*['\"]?([A-Za-z0-9._\-+=/]{12,})",
        raw,
    )
    if m:
        return m.group(1).strip()
    if "=" not in raw:
        return None
    try:
        parsed = urlparse(raw)
        query = parsed.query or ""
        if not query and raw.startswith("?") is False and "://" not in raw:
            # Bare query fragment: api_key=SECRET&foo=1
            query = raw.lstrip("?")
        qs = parse_qs(query, keep_blank_values=False)
    except ValueError:
        return None
    if not qs:
        # Fallback: first =…& slice without full URL parse
        try:
            after = raw.split("=", 1)[1]
            return after.split("&", 1)[0] or None
        except IndexError:
            return None
    preferred = (
        "api_key",
        "apikey",
        "key",
        "token",
        "access_token",
        "secret",
        "client_secret",
    )
    for name in preferred:
        vals = qs.get(name)
        if vals and str(vals[0]).strip():
            return str(vals[0]).strip()
    for vals in qs.values():
        if vals and str(vals[0]).strip():
            return str(vals[0]).strip()
    return None


def normalize_fields(raw: Any) -> list[dict[str, Any]]:
    """Coerce stored fields_json / list into [{kind, label, value}, ...]."""
    if raw is None:
        return []
    if isinstance(raw, str):
        import json

        try:
            raw = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            return []
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for row in raw:
        if not isinstance(row, dict):
            continue
        kind = str(row.get("kind") or "").strip().lower()
        if kind not in FIELD_KINDS:
            continue
        # Secret bodies belong in CredMan — never keep them in fields_json.
        value = "" if kind == "secret" else str(row.get("value") or "").strip()
        out.append(
            {
                "kind": kind,
                "label": str(row.get("label") or "").strip(),
                "value": value,
            }
        )
    return out


def legacy_to_fields(
    *,
    endpoint: str | None,
    has_secret: bool,
    api_value: str | None = None,
) -> list[dict[str, Any]]:
    """Migrate single endpoint + secret body into additive rows."""
    rows: list[dict[str, Any]] = []
    ep = (endpoint or "").strip()
    if ep:
        rows.append({"kind": "endpoint", "label": "", "value": ep})
    if api_value and str(api_value).strip():
        rows.append({"kind": "api", "label": "", "value": str(api_value).strip()})
    if has_secret:
        rows.append({"kind": "secret", "label": "", "value": ""})
    return rows
