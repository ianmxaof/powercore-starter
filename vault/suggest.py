"""Suggest key names and classify capture values ."""

from __future__ import annotations

import json
import re
from pathlib import Path

_KEY_ALIASES = {
    "GEMINI_KEY": "GEMINI_API_KEY",
    "GEMINI_API_KEY": "GEMINI_API_KEY",
    "OPENROUTER_KEY": "OPENROUTER_API_KEY",
    "CLOUDFLARE_TOKEN": "CF_API_TOKEN",
    "ACCOUNT_ID": "R2_ACCOUNT_ID",
    # Operator / Hub ingest spellings → canonical (Threat Monitor + skills expect this).
    "VIRUS_TOTAL_API": "VIRUSTOTAL_API_KEY",
    "VIRUS_TOTAL_API_KEY": "VIRUSTOTAL_API_KEY",
    "VIRUSTOTAL_API": "VIRUSTOTAL_API_KEY",
    "VT_API_KEY": "VIRUSTOTAL_API_KEY",
    "POWERCORE_WHOISFREAKS_API": "WHOISFREAKS_API_KEY",
    "WHOIS_FREAKS_API_KEY": "WHOISFREAKS_API_KEY",
    "WHOISFREAKS_API": "WHOISFREAKS_API_KEY",
    "WHOIS_FREAKS_API": "WHOISFREAKS_API_KEY",
}

_BUILTIN_HINTS: list[dict[str, str]] = [
    {"suggest_key": "OPENROUTER_API_KEY", "pattern": "^sk-or-", "match_url": "openrouter.ai"},
    {"suggest_key": "POWERCORE_EXPERIENTIAL_API", "pattern": "", "match_url": "experientiallabs.ai"},
    {"suggest_key": "POWERCORE_EXPERIENTIAL_API", "pattern": "", "match_url": "platform.experientiallabs.ai"},
    {"suggest_key": "REPLICATE_API_TOKEN", "pattern": "^r8_", "match_url": "replicate.com"},
    {"suggest_key": "ANTHROPIC_API_KEY", "pattern": "^sk-ant-", "match_url": "anthropic.com"},
    {"suggest_key": "OPENAI_API_KEY", "pattern": "^sk-", "match_url": "platform.openai.com"},
    {"suggest_key": "GROQ_API_KEY", "pattern": "^gsk_", "match_url": "groq.com"},
    {"suggest_key": "FREEMODEL_API_KEY", "pattern": "^fe_oa_", "match_url": "freemodel.dev"},
    {"suggest_key": "DIGITALOCEAN_API_KEY", "pattern": "^doo_v1_", "match_url": "digitalocean.com"},
    {"suggest_key": "DIGITALOCEAN_API_KEY", "pattern": "^do_oa_", "match_url": "digitalocean.com"},
    {"suggest_key": "DIGITALOCEAN_API_KEY", "pattern": "", "match_url": "do-ai.run"},
    {"suggest_key": "AI_GATEWAY_API_KEY", "pattern": "^vck_", "match_url": "vercel.com"},
    {"suggest_key": "AI_GATEWAY_API_KEY", "pattern": "^vck_", "match_url": "ai-gateway.vercel.sh"},
    {"suggest_key": "VERCEL_API_KEY", "pattern": "", "match_url": "vercel.com"},
    {"suggest_key": "GEMINI_API_KEY", "pattern": "^AIza", "match_url": "aistudio.google.com"},
    {"suggest_key": "GEMINI_API_KEY", "pattern": r"^AQ\.", "match_url": "aistudio.google.com"},
    {"suggest_key": "GEMINI_API_KEY", "pattern": r"^AQ\.", "match_url": "ai.google.dev"},
    {"suggest_key": "GEMINI_API_KEY", "pattern": r"^AQ\.", "match_url": "agentplatform.googleapis.com"},
    {"suggest_key": "GEMINI_API_KEY", "pattern": r"^AQ\.", "match_url": "console.cloud.google.com"},
    {"suggest_key": "GEMINI_API_KEY", "pattern": "", "match_url": "generativelanguage.googleapis.com"},
    {"suggest_key": "GITHUB_TOKEN", "pattern": "^(ghp_|gho_|github_pat_)"},
    {"suggest_key": "TAILSCALE_AUTHKEY", "pattern": "^tskey-"},
    # fal.ai keys are key_id:key_secret (colon required). Prefer match_url when known;
    # pattern catches bare paste of the id:secret body.
    {"suggest_key": "FAL_KEY", "pattern": "^[A-Za-z0-9_-]{6,}:[A-Za-z0-9_-]{16,}$", "match_url": "fal.ai"},
    {"suggest_key": "PARALLEL_API_KEY", "pattern": "", "match_url": "parallel.ai"},
    # Non-LLM / security APIs (Vault only — not Rotator chat hops).
    {"suggest_key": "VIRUSTOTAL_API_KEY", "pattern": "", "match_url": "virustotal.com"},
    {"suggest_key": "FIRECRAWL_API_KEY", "pattern": "^fc-", "match_url": "firecrawl.dev"},
    {"suggest_key": "FIRECRAWL_API_KEY", "pattern": "", "match_url": "www.firecrawl.dev"},
    {"suggest_key": "WHOISFREAKS_API_KEY", "pattern": "", "match_url": "whoisfreaks.com"},
    {"suggest_key": "WHOISFREAKS_API_KEY", "pattern": "", "match_url": "billing.whoisfreaks.com"},
    {"suggest_key": "ABUSEIPDB_API_KEY", "pattern": "", "match_url": "abuseipdb.com"},
    {"suggest_key": "SHODAN_API_KEY", "pattern": "", "match_url": "shodan.io"},
    {"suggest_key": "SENDGRID_API_KEY", "pattern": r"^SG\.", "match_url": "sendgrid.com"},
    {"suggest_key": "SENDGRID_API_KEY", "pattern": "", "match_url": "app.sendgrid.com"},
    {"suggest_key": "RESEND_API_KEY", "pattern": "^re_", "match_url": "resend.com"},
]


def normalize_key(key: str) -> str:
    k = re.sub(r"[^A-Za-z0-9]+", "_", (key or "").strip())
    k = re.sub(r"_+", "_", k).strip("_").upper()
    return _KEY_ALIASES.get(k, k)


def looks_like_secret(value: str, *, secret_type: str = "api_key") -> bool:
    t = (value or "").strip()
    if secret_type in ("endpoint", "public", "note"):
        return len(t) >= 4
    if len(t) < 12 or len(t) > 600:
        return False
    if re.search(r"\s", t):
        return False
    if re.search(
        r"^(sk-|pk_|r8_|ghp_|gho_|github_pat_|xox[baprs]-|AIza|AQ\.|tskey-|csk-|nvapi-|gsk_|sk-ant-|fe_oa_|doo_v1_|do_oa_|vck_)",
        t,
        re.I,
    ):
        return True
    if re.match(r"^https?://", t, re.I):
        return True
    # fal.ai (and similar) use key_id:key_secret — colon must be allowed.
    if re.match(r"^[A-Za-z0-9_-]{6,}:[A-Za-z0-9._\-+/=]{16,}$", t):
        return True
    if re.match(r"^[A-Za-z0-9._\-+/=]{16,}$", t):
        return True
    # IPinfo tokens are 14 hex characters. The 16-char rule above rejects them,
    # and a letter-only word of that length (e.g. "authentication") must stay out.
    if re.fullmatch(r"[0-9a-fA-F]{14}", t):
        return True
    return False


def _load_hints() -> list[dict[str, str]]:
    # Optional overlay next to package
    overlay = Path(__file__).resolve().parents[1] / "data" / "secret_hints.json"
    rows = list(_BUILTIN_HINTS)
    if overlay.is_file():
        try:
            data = json.loads(overlay.read_text(encoding="utf-8"))
            extra = data.get("hints") if isinstance(data, dict) else []
            rows = [r for r in extra if isinstance(r, dict)] + rows
        except Exception:
            pass
    return rows


_KIND_ALIASES = {
    "api_key": "api",
    "apikey": "api",
    "access_token": "token",
    "bearer": "token",
    "secret": "secret",
    "sponsor": "sponsor",
    "sponsor_link": "sponsor",
}


def site_slug_from_url(page_url: str) -> str | None:
    """Registrable-ish label from host: ``https://www.example.com/x`` → ``example``."""
    from urllib.parse import urlparse

    raw = (page_url or "").strip()
    if not raw:
        return None
    if "://" not in raw:
        raw = "https://" + raw
    try:
        host = (urlparse(raw).hostname or "").lower()
    except Exception:
        return None
    if not host or host in ("localhost", "127.0.0.1"):
        return None
    if host.startswith("www."):
        host = host[4:]
    parts = [p for p in host.split(".") if p]
    if not parts:
        return None
    # foo.co.uk → foo; api.example.com → example (drop leading api/www/app)
    if len(parts) >= 2 and parts[0] in ("api", "app", "www", "platform", "dashboard", "billing"):
        label = parts[1]
    else:
        label = parts[0]
    label = re.sub(r"[^a-z0-9]+", "", label)
    return label or None


def normalize_kind(kind: str | None) -> str:
    k = (kind or "api").strip().lower().replace("-", "_")
    return _KIND_ALIASES.get(k, k if k in ("api", "token", "key", "secret", "sponsor") else "api")


def suggest_org_site_slug(
    *,
    org: str = "powercore",
    page_url: str = "",
    kind: str | None = None,
) -> str | None:
    """Friendly slug: ``powercore-example-api`` (org + site + kind)."""
    org_slug = re.sub(r"[^a-z0-9]+", "", (org or "powercore").strip().lower()) or "powercore"
    site = site_slug_from_url(page_url)
    if not site:
        return None
    k = normalize_kind(kind)
    return f"{org_slug}-{site}-{k}"


def suggest_org_site_key(
    *,
    org: str = "powercore",
    page_url: str = "",
    kind: str | None = None,
) -> str | None:
    """Vault key form of org+site+kind: ``POWERCORE_EXAMPLE_API``."""
    slug = suggest_org_site_slug(org=org, page_url=page_url, kind=kind)
    if not slug:
        return None
    return normalize_key(slug)


def suggest_key(
    *,
    value: str,
    page_url: str = "",
    org: str = "powercore",
    kind: str | None = None,
) -> str | None:
    text = (value or "").strip()
    url = (page_url or "").strip().lower()
    for h in _load_hints():
        pat = str(h.get("pattern") or "").strip()
        if pat and re.search(pat, text, re.I):
            key = str(h.get("suggest_key") or "").strip()
            if key:
                return normalize_key(key)
    for h in _load_hints():
        mu = str(h.get("match_url") or "").strip().lower()
        if mu and mu in url:
            key = str(h.get("suggest_key") or "").strip()
            if key:
                return normalize_key(key)
    # Fallback: organizationName + website heuristic + kind (api|token|key|secret|sponsor)
    return suggest_org_site_key(org=org or "powercore", page_url=page_url, kind=kind)


def suggest_project(
    *,
    value: str = "",
    key_name: str = "",
    endpoint: str = "",
    page_url: str = "",
) -> str:
    """Heuristic project bucket for the Add-key dialog / CLI auto-project.

    Reuses rotator classify for LLM keys; falls back to key/value fragments.
    Returns ``default`` when nothing matches.
    """
    from vault.rotator.classify import classify_secret

    key = normalize_key(key_name) if (key_name or "").strip() else ""
    if not key:
        key = suggest_key(value=value, page_url=page_url or "") or ""

    llm = classify_secret(
        key_name=key,
        endpoint=(endpoint or "").strip() or None,
        value=(value or "").strip() or None,
    )
    if llm.get("is_llm"):
        return "LLM"

    upper = (key or key_name or "").upper()
    text = (value or "").strip()
    url = (page_url or "").lower()
    ep = (endpoint or "").lower()

    if (
        "GITHUB" in upper
        or re.match(r"^(ghp_|gho_|github_pat_)", text, re.I)
        or "github.com" in url
        or "github.com" in ep
    ):
        return "GitHub"
    if any(frag in upper for frag in ("R2_", "CF_", "CLOUDFLARE", "ACCOUNT_ID")) or "cloudflare" in url:
        return "Cloudflare"
    if "TAILSCALE" in upper or text.startswith("tskey-"):
        return "Tailscale"
    if any(frag in upper for frag in ("BOT_TOKEN",)):
        return "Bot token"
    if "REPLICATE" in upper or text.startswith("r8_"):
        return "Replicate"
    if (
        upper in ("FAL_KEY", "FAL_API_KEY")
        or "FAL_" in upper
        or "fal.ai" in url
        or "fal.ai" in ep
        or re.match(r"^[A-Za-z0-9_-]{6,}:[A-Za-z0-9_-]{16,}$", text)
    ):
        return "Fal"
    if "VIRUSTOTAL" in upper or "virustotal.com" in url:
        return "Security"
    if "ABUSEIPDB" in upper or "abuseipdb.com" in url:
        return "Security"
    if "SHODAN" in upper or "shodan.io" in url:
        return "Security"
    if (
        "SENDGRID" in upper
        or "sendgrid.com" in url
        or "RESEND" in upper
        or "resend.com" in url
        or text.startswith("SG.")
        or text.startswith("re_")
    ):
        return "Email"
    return "default"
