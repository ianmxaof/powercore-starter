"""Build Rotator LLM hop list from Vault catalog (metadata only)."""

from __future__ import annotations

from typing import Any

from vault import catalog, credman
from vault.rotator.classify import classify_secret
from vault.rotator.endpoints import resolve_hop_endpoint


def _is_llm_hop(meta: dict[str, Any], *, value: str | None = None) -> tuple[bool, str | None]:
    tags = meta.get("tags") or []
    key_name = meta.get("key_name") or ""
    endpoint = meta.get("endpoint")

    classified = classify_secret(key_name=key_name, endpoint=endpoint, value=value)
    provider = classified.get("provider_hint")
    if "llm" in tags:
        # Tagged llm but classifier missed the vendor — still include the hop;
        # endpoint resolution may still succeed from an explicit secret endpoint.
        return True, provider
    if classified.get("is_llm"):
        return True, provider
    return False, None


def list_llm_hops(project: str | None = None) -> list[dict[str, Any]]:
    """Return hop metadata for LLM-capable catalog secrets (never secret values).

    One hop per provider: prefer an entry that has a stored key body.
    """
    hops: list[dict[str, Any]] = []
    for meta in catalog.list_secrets(project=project):
        proj = meta.get("project") or "default"
        key_name = meta.get("key_name") or ""
        body = credman.get_secret(proj, key_name)
        is_llm, provider = _is_llm_hop(meta, value=body)
        if not is_llm:
            continue
        endpoint = resolve_hop_endpoint(provider=provider, endpoint=meta.get("endpoint"))
        hops.append(
            {
                "provider": provider,
                "key_name": key_name,
                "project": proj,
                "endpoint": endpoint,
                "secret_id": meta.get("id"),
                "has_key": body is not None,
            }
        )

    by_provider: dict[str, dict[str, Any]] = {}
    keyed_by_provider: dict[str, list[dict[str, Any]]] = {}
    for hop in hops:
        pid = str(hop.get("provider") or hop.get("key_name") or "unknown")
        if hop.get("has_key"):
            keyed_by_provider.setdefault(pid, []).append(
                {
                    "key_name": hop.get("key_name"),
                    "project": hop.get("project"),
                    "secret_id": hop.get("secret_id"),
                    "endpoint": hop.get("endpoint"),
                }
            )
        existing = by_provider.get(pid)
        if existing is None:
            by_provider[pid] = hop
            continue
        if hop.get("has_key") and not existing.get("has_key"):
            by_provider[pid] = hop
    for pid, hop in by_provider.items():
        refs = keyed_by_provider.get(pid) or []
        if len(refs) >= 2:
            hop["key_pool"] = refs
    out = list(by_provider.values())
    try:  # opt-in local CLIs (Claude Code / Codex): the CLI holds the sign-in, so no Secrets entry
        from vault.rotator import cli_agents
        from vault.rotator.prefs import get_prefs

        out += [h for h in cli_agents.hops(get_prefs()) if h["provider"] not in by_provider]
    except Exception:  # noqa: BLE001 - a CLI probe must never break the key-based providers
        pass
    return out
