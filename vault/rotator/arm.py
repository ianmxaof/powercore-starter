"""Arm a Vault secret for the Rotator hop pool on every write (store ⇒ pool)."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

from vault.rotator.classify import classify_secret
from vault.rotator.endpoints import default_endpoint_for_provider

# Mirror classify vault-only names — never arm chat hops for these keys.
_VAULT_ONLY_KEY_FRAGMENTS: tuple[str, ...] = (
    "SENDGRID",
    "RESEND",
    "MAILGUN",
    "POSTMARK",
    "TWILIO",
    "STRIPE",
)


def _key_vault_only(key_name: str) -> bool:
    upper = (key_name or "").upper()
    return any(frag in upper for frag in _VAULT_ONLY_KEY_FRAGMENTS)


def _normalize_endpoint(endpoint: str | None) -> str | None:
    """Rewrite known legacy bases (website → API host)."""
    ep = (endpoint or "").strip().rstrip("/") or None
    if not ep:
        return None
    return ep


def _looks_openai_compat_v1(endpoint: str | None) -> bool:
    ep = (endpoint or "").strip().rstrip("/").lower()
    if not ep:
        return False
    return ep.endswith("/v1") or ep.endswith("/api/v1") or "/openai/v1" in ep


def _slug_from_endpoint(endpoint: str | None) -> str | None:
    raw = (endpoint or "").strip()
    if not raw:
        return None
    try:
        host = (urlparse(raw).hostname or "").lower()
    except Exception:
        return None
    if not host:
        return None
    labels = [
        p
        for p in host.split(".")
        if p and p not in ("www", "api", "cloud", "console", "app", "dashboard")
    ]
    if not labels:
        return None
    return labels[0].replace("-", "_") or None


def arm_llm_meta(
    *,
    key_name: str,
    endpoint: str | None = None,
    value: str | None = None,
    tags: list[str] | None = None,
) -> dict[str, Any]:
    """Classify + tag + fill endpoint so the secret joins ``list_llm_hops``.

    Returns ``{tags, endpoint, provider_hint, is_llm}`` for catalog persistence.
    Never echoes ``value``.
    """
    tags_out: list[str] = list(tags or [])
    ep = _normalize_endpoint(endpoint)

    classified = classify_secret(key_name=key_name or "", endpoint=ep, value=value)
    provider = classified.get("provider_hint")
    is_llm = bool(classified.get("is_llm"))

    if not is_llm and ep and _looks_openai_compat_v1(ep) and not _key_vault_only(key_name):
        is_llm = True
        if not provider:
            provider = _slug_from_endpoint(ep)

    if is_llm:
        for tag in classified.get("tags") or ["llm"]:
            if tag not in tags_out:
                tags_out.append(tag)
        if "llm" not in tags_out:
            tags_out.append("llm")
        if not ep and provider:
            ep = default_endpoint_for_provider(str(provider))

    return {
        "tags": tags_out,
        "endpoint": ep,
        "provider_hint": provider,
        "is_llm": is_llm,
    }
