"""Parse vendor curl / SDK snippets → extract API key for Vault capture.

The snippet itself is never persisted. Only the extracted token goes through
``capture_secret`` → CredMan / file mirror (same recall path as rotator + reveal).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

# Host / path fragments → suggested Vault key name
_HOST_KEY_HINTS: list[tuple[str, str]] = [
    ("api.parallel.ai", "PARALLEL_API_KEY"),
    ("parallel.ai", "PARALLEL_API_KEY"),
    ("openrouter.ai", "OPENROUTER_API_KEY"),
    ("api.openai.com", "OPENAI_API_KEY"),
    ("platform.openai.com", "OPENAI_API_KEY"),
    ("api.anthropic.com", "ANTHROPIC_API_KEY"),
    ("generativelanguage.googleapis.com", "GEMINI_API_KEY"),
    ("aistudio.google.com", "GEMINI_API_KEY"),
    ("api.groq.com", "GROQ_API_KEY"),
    ("api.replicate.com", "REPLICATE_API_TOKEN"),
    ("api.github.com", "GITHUB_TOKEN"),
    ("buffer.com", "BUFFER_API_KEY"),
    ("api.buffer.com", "BUFFER_API_KEY"),
]

_HEADER_NAMES = (
    r"x-api-key|api-key|api_key|apikey|authorization|"
    r"x-auth-token|x-access-token|access-token|x-goog-api-key"
)

_ENV_KEY_NAME = re.compile(
    r"(?i)^\s*(?:export\s+)?([A-Z][A-Z0-9_]{2,}(?:API[_-]?KEY|TOKEN|SECRET|AUTHKEY)?)"
    r"\s*=\s*['\"]?([^\s'\"]{12,})['\"]?\s*$",
    re.M,
)

_BARE_SECRET = re.compile(r"^[A-Za-z0-9._\-+/=]{16,600}$")
# IPinfo (and the same 14-hex shape) is shorter than a normal API key.
_SHORT_HEX_TOKEN = re.compile(r"^[0-9a-fA-F]{14}$")

# Template / placeholder junk — never treat as a real key
_PLACEHOLDER = re.compile(
    r"(?i)(\$\{|process\.env|os\.environ|YOUR_|<.*>|xxx+|placeholder|api[_-]?key_here)"
)


@dataclass
class Candidate:
    value: str
    source: str  # header | bearer | assignment | env | json | raw
    confidence: float


@dataclass
class ParsedSnippet:
    ok: bool
    format: str = "unknown"  # curl | python | typescript | env | json | raw | unknown
    value: str | None = None
    endpoint: str | None = None
    suggested_key: str | None = None
    candidates: list[Candidate] = field(default_factory=list)
    error: str | None = None

    def to_public_dict(self) -> dict[str, Any]:
        """JSON-safe view; values masked except chosen ``value`` for capture clients."""
        return {
            "ok": self.ok,
            "format": self.format,
            "value": self.value,
            "endpoint": self.endpoint,
            "suggested_key": self.suggested_key,
            "preview": mask_secret(self.value) if self.value else None,
            "candidates": [
                {
                    "preview": mask_secret(c.value),
                    "source": c.source,
                    "confidence": c.confidence,
                    "chars": len(c.value),
                }
                for c in self.candidates
            ],
            "error": self.error,
        }


def mask_secret(value: str | None) -> str:
    v = (value or "").strip()
    if not v:
        return ""
    if len(v) <= 8:
        return f"{v[:1]}…({len(v)})"
    return f"{v[:4]}…{v[-4:]} ({len(v)} chars)"


# Masked ttk.Entry + show="•" chokes / paints black on Windows when the value
# is huge or multiline (Capture clipboard used to dump the whole clipboard in).
MAX_TOKEN_ENTRY_CHARS = 600
# Text widget can hold more, but cap paste so extract stays responsive.
MAX_SNIPPET_PASTE_CHARS = 64_000


@dataclass(frozen=True)
class ClipboardCapturePlan:
    """How Vault should open Add API key from a clipboard string."""

    mode: str  # token | snippet | reject
    token: str | None = None
    snippet: str | None = None
    reason: str | None = None


def looks_like_snippet(text: str) -> bool:
    t = (text or "").strip()
    if not t or len(t) < 24:
        return False
    if _BARE_SECRET.fullmatch(t):
        return False
    needles = (
        r"\bcurl\b",
        r"x-api-key",
        r"authorization\s*:",
        r"api[_-]?key\s*[:=]",
        r"apiKey\s*[:=]",
        r"Bearer\s+",
        r"https?://",
        r"headers\s*=",
        r"headers\s*:",
        r"fetch\s*\(",
        r"httpx\.|requests\.",
        r"OpenAI\s*\(",
        r"^\s*(?:export\s+)?[A-Z][A-Z0-9_]+=",
    )
    return any(re.search(p, t, re.I | re.M) for p in needles)


def plan_clipboard_capture(text: str) -> ClipboardCapturePlan:
    """Route clipboard into token field vs snippet extract — never blow up Entry."""
    raw = text or ""
    t = raw.strip()
    if not t:
        return ClipboardCapturePlan(mode="reject", reason="empty")

    multiline = ("\n" in t) or ("\r" in t)
    too_long_for_entry = len(t) > MAX_TOKEN_ENTRY_CHARS
    if multiline or too_long_for_entry or looks_like_snippet(t):
        snippet = t if len(t) <= MAX_SNIPPET_PASTE_CHARS else t[:MAX_SNIPPET_PASTE_CHARS]
        return ClipboardCapturePlan(mode="snippet", snippet=snippet)

    # Single-line bare token (or short opaque string) → masked field.
    return ClipboardCapturePlan(mode="token", token=t)


def parse_secret_snippet(text: str) -> ParsedSnippet:
    raw = (text or "").strip()
    if not raw:
        return ParsedSnippet(ok=False, error="empty_snippet")

    fmt = _detect_format(raw)
    candidates: list[Candidate] = []
    endpoint = _extract_endpoint(raw)

    if fmt == "raw" or (
        (_BARE_SECRET.fullmatch(raw) or _SHORT_HEX_TOKEN.fullmatch(raw))
        and not looks_like_snippet(raw)
    ):
        if _usable(raw):
            return ParsedSnippet(
                ok=True,
                format="raw",
                value=raw,
                endpoint=endpoint,
                suggested_key=_suggest_key_from_host(endpoint),
                candidates=[Candidate(raw, "raw", 0.99)],
            )

    candidates.extend(_from_curl_headers(raw))
    candidates.extend(_from_bearer(raw))
    candidates.extend(_from_assignments(raw))
    candidates.extend(_from_env_lines(raw))
    candidates.extend(_from_json_blobs(raw))

    # Dedupe by value, keep best confidence
    best: dict[str, Candidate] = {}
    for c in candidates:
        if not _usable(c.value):
            continue
        prev = best.get(c.value)
        if prev is None or c.confidence > prev.confidence:
            best[c.value] = c
    ranked = sorted(best.values(), key=lambda c: (-c.confidence, -len(c.value)))

    if not ranked:
        return ParsedSnippet(
            ok=False,
            format=fmt,
            endpoint=endpoint,
            suggested_key=_suggest_key_from_host(endpoint),
            error="no_key_found",
        )

    top = ranked[0]
    suggested = (
        _suggest_key_from_host(endpoint)
        or _suggest_key_from_env_name(raw, top.value)
        or _suggest_key_from_value(top.value)
    )
    return ParsedSnippet(
        ok=True,
        format=fmt,
        value=top.value,
        endpoint=endpoint,
        suggested_key=suggested,
        candidates=ranked[:8],
    )


def resolve_capture_value(
    *,
    value: str | None = None,
    snippet: str | None = None,
) -> tuple[str | None, ParsedSnippet | None]:
    """Pick the token to store. Prefer explicit ``snippet``; else unwrap ``value`` if snippet-shaped."""
    snip = (snippet or "").strip()
    val = (value or "").strip()
    if snip:
        parsed = parse_secret_snippet(snip)
        return (parsed.value if parsed.ok else None), parsed
    if val and looks_like_snippet(val):
        parsed = parse_secret_snippet(val)
        return (parsed.value if parsed.ok else None), parsed
    return (val or None), None


def _detect_format(text: str) -> str:
    t = text.strip()
    if re.match(r"(?is)^\s*curl\b", t) or re.search(r"(?i)\s-H\s+['\"]|--header\b", t):
        return "curl"
    # Avoid matching hostnames like api.openai.com — require code-ish forms.
    if re.search(
        r"(?i)(?:^|\n)\s*(?:import\s+requests|import\s+httpx|from\s+openai\s+import)"
        r"|OpenAI\s*\(|httpx\.|requests\.(?:get|post|put|patch|delete)\s*\(",
        t,
    ):
        return "python"
    if re.search(
        r"(?i)\bfetch\s*\(|\baxios\.|apiKey\s*:|headers\s*:\s*\{|process\.env",
        t,
    ):
        return "typescript"
    if t.lstrip().startswith("{") and _try_json(t) is not None:
        return "json"
    if re.search(r"(?m)^\s*(?:export\s+)?[A-Z][A-Z0-9_]{2,}=", t):
        return "env"
    if _BARE_SECRET.fullmatch(t) or _SHORT_HEX_TOKEN.fullmatch(t):
        return "raw"
    return "unknown"


def _usable(value: str) -> bool:
    v = (value or "").strip().strip("'\"")
    if len(v) < 12 or len(v) > 600:
        return False
    if re.search(r"\s", v):
        return False
    if _PLACEHOLDER.search(v):
        return False
    if v.lower() in ("bearer", "true", "false", "null", "undefined"):
        return False
    return True


def _clean_token(raw: str) -> str:
    v = (raw or "").strip().strip("`'\"")
    if re.match(r"(?i)^bearer\s+", v):
        v = re.sub(r"(?i)^bearer\s+", "", v).strip()
    return v.strip().rstrip("\\").strip("'\"")


def _from_curl_headers(text: str) -> list[Candidate]:
    out: list[Candidate] = []
    # -H 'x-api-key: VALUE' / --header "Authorization: Bearer VALUE"
    pat = re.compile(
        rf"(?is)(?:-H|--header)\s+['\"]?\s*({_HEADER_NAMES})\s*:\s*"
        rf"(?:Bearer\s+)?([^'\"\\\n]+)['\"]?",
    )
    for m in pat.finditer(text):
        name = m.group(1).lower()
        tok = _clean_token(m.group(2))
        if not _usable(tok):
            continue
        conf = 0.95 if "api" in name or name == "authorization" else 0.85
        src = "bearer" if name == "authorization" else "header"
        out.append(Candidate(tok, src, conf))
    # -H "x-api-key:VALUE" without space after colon (already covered)
    return out


def _from_bearer(text: str) -> list[Candidate]:
    out: list[Candidate] = []
    for m in re.finditer(r"(?i)Bearer\s+([A-Za-z0-9._\-+=/]{12,})", text):
        tok = _clean_token(m.group(1))
        if _usable(tok):
            out.append(Candidate(tok, "bearer", 0.9))
    return out


def _from_assignments(text: str) -> list[Candidate]:
    out: list[Candidate] = []
    pats = [
        (
            r"(?i)(?:api[_-]?key|apikey|access[_-]?token|auth[_-]?token|token)\s*[:=]\s*"
            r"['\"]([A-Za-z0-9._\-+=/]{12,})['\"]",
            "assignment",
            0.88,
        ),
        (
            r"(?i)['\"](?:x-api-key|api-key|authorization)['\"]\s*:\s*"
            r"['\"](?:Bearer\s+)?([A-Za-z0-9._\-+=/]{12,})['\"]",
            "header",
            0.92,
        ),
        (
            r"(?i)(?:apiKey|api_key)\s*[:=]\s*['\"]([A-Za-z0-9._\-+=/]{12,})['\"]",
            "assignment",
            0.88,
        ),
        (
            r"(?i)OpenAI\s*\(\s*api_key\s*=\s*['\"]([A-Za-z0-9._\-+=/]{12,})['\"]",
            "assignment",
            0.93,
        ),
    ]
    for pat, src, conf in pats:
        for m in re.finditer(pat, text):
            tok = _clean_token(m.group(1))
            if _usable(tok):
                out.append(Candidate(tok, src, conf))
    return out


def _from_env_lines(text: str) -> list[Candidate]:
    out: list[Candidate] = []
    for m in _ENV_KEY_NAME.finditer(text):
        name, tok = m.group(1), _clean_token(m.group(2))
        if not _usable(tok):
            continue
        conf = 0.9 if re.search(r"(?i)(API_?KEY|TOKEN|SECRET)$", name) else 0.7
        out.append(Candidate(tok, "env", conf))
    return out


def _from_json_blobs(text: str) -> list[Candidate]:
    out: list[Candidate] = []
    blob = _try_json(text)
    if blob is None:
        # Try to find embedded JSON object
        for m in re.finditer(r"\{[^{}]{20,4000}\}", text):
            blob = _try_json(m.group(0))
            if blob is not None:
                break
    if not isinstance(blob, dict):
        return out
    keys = (
        "api_key",
        "apiKey",
        "apikey",
        "key",
        "token",
        "access_token",
        "accessToken",
        "secret",
        "x-api-key",
    )
    for k in keys:
        if k in blob and isinstance(blob[k], str):
            tok = _clean_token(blob[k])
            if _usable(tok):
                out.append(Candidate(tok, "json", 0.86))
    headers = blob.get("headers")
    if isinstance(headers, dict):
        for hk, hv in headers.items():
            if not isinstance(hv, str):
                continue
            if re.search(_HEADER_NAMES, str(hk), re.I):
                tok = _clean_token(hv)
                if _usable(tok):
                    out.append(Candidate(tok, "header", 0.9))
    return out


def _try_json(text: str) -> Any | None:
    try:
        return json.loads(text)
    except Exception:
        return None


def _extract_endpoint(text: str) -> str | None:
    # curl URL positional / -X POST URL
    m = re.search(
        r"(?i)(?:curl\b[^\n]*?\s|-(?:X|request)\s+\w+\s+)['\"]?(https?://[^\s'\"\\]+)",
        text,
    )
    if not m:
        m = re.search(r"(?i)['\"](https?://[^'\"]+)['\"]", text)
    if not m:
        m = re.search(r"(?i)(?:url|base_url|baseURL)\s*[:=]\s*['\"](https?://[^'\"]+)['\"]", text)
    if not m:
        return None
    url = m.group(1).rstrip("\\").rstrip("',\"")
    # Prefer origin + path without query for storage
    try:
        p = urlparse(url)
        if p.scheme and p.netloc:
            path = p.path or ""
            return f"{p.scheme}://{p.netloc}{path}"
    except Exception:
        pass
    return url


def _suggest_key_from_host(endpoint: str | None) -> str | None:
    if not endpoint:
        return None
    host = (urlparse(endpoint).netloc or endpoint).lower()
    for frag, key in _HOST_KEY_HINTS:
        if frag in host or frag in endpoint.lower():
            return key
    return None


def _suggest_key_from_value(value: str) -> str | None:
    try:
        from vault.suggest import suggest_key

        return suggest_key(value=value) or None
    except Exception:
        return None


def _suggest_key_from_env_name(text: str, value: str) -> str | None:
    for m in _ENV_KEY_NAME.finditer(text):
        if _clean_token(m.group(2)) == value:
            name = m.group(1).upper()
            if re.search(r"(API_?KEY|TOKEN|SECRET)$", name):
                return name
    return None

