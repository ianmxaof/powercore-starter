"""Same-provider multi-key round-robin and 429 cooldown tracker (metadata only).

Harvested from 9router's multi-account round-robin pattern: when Vault holds
multiple keyed secrets for the same provider, distribute requests across them
and skip keys currently on rate-limit cooldown. Never stores secret values.
"""

from __future__ import annotations

import threading
import time
from typing import Any

DEFAULT_COOLDOWN_SEC = 60.0

_lock = threading.Lock()
_cursors: dict[str, int] = {}
_cooldown_until: dict[str, float] = {}
_monotonic = time.monotonic


def key_ref_id(ref: dict[str, Any]) -> str:
    """Stable identifier for a credential reference (no secret body)."""
    sid = str(ref.get("secret_id") or "").strip()
    if sid:
        return sid
    proj = str(ref.get("project") or "default").strip()
    kname = str(ref.get("key_name") or "").strip()
    return f"{proj}:{kname}"


def hop_key_refs(hop: dict[str, Any]) -> list[dict[str, Any]]:
    """Return ordered list of keyed credential refs attached to ``hop``."""
    pool = hop.get("key_pool")
    if isinstance(pool, list) and len(pool) >= 2:
        refs = [dict(r) for r in pool if isinstance(r, dict) and r.get("key_name")]
        if refs:
            return refs
    if hop.get("key_name"):
        return [
            {
                "key_name": hop.get("key_name"),
                "project": hop.get("project") or "default",
                "secret_id": hop.get("secret_id"),
                "endpoint": hop.get("endpoint"),
            }
        ]
    return []


def has_multiple_keys(hop: dict[str, Any]) -> bool:
    return len(hop_key_refs(hop)) >= 2


def select_hop_variant(
    hop: dict[str, Any],
    *,
    exclude_ids: set[str] | None = None,
) -> tuple[dict[str, Any], str | None]:
    """Return ``(effective_hop, selected_ref_id)`` via per-provider round-robin.

    - Single-key hops return ``(hop, key_ref_id)`` untouched (zero overhead).
    - Multi-key hops advance a thread-safe per-provider cursor across keys not
      in ``exclude_ids`` and not on 429 cooldown.
    - If all remaining keys are on cooldown, picks the one whose cooldown
      expires soonest so a provider is never permanently starved.
    """
    refs = hop_key_refs(hop)
    if not refs:
        return hop, None
    if len(refs) == 1:
        rid = key_ref_id(refs[0])
        if exclude_ids and rid in exclude_ids:
            return hop, None
        return hop, rid

    provider = str(hop.get("provider") or "unknown").strip().lower()
    excluded = exclude_ids or set()
    candidates = [r for r in refs if key_ref_id(r) not in excluded]
    if not candidates:
        return hop, None

    now = _monotonic()
    with _lock:
        healthy = [r for r in candidates if _cooldown_until.get(key_ref_id(r), 0.0) <= now]
        if healthy:
            idx = _cursors.get(provider, 0) % len(healthy)
            chosen = healthy[idx]
            _cursors[provider] = (idx + 1) % max(len(refs), 1)
        else:
            # All candidates cooling down: pick the one expiring soonest.
            chosen = min(candidates, key=lambda r: _cooldown_until.get(key_ref_id(r), 0.0))

    effective = dict(hop)
    effective["key_name"] = chosen.get("key_name")
    effective["project"] = chosen.get("project") or hop.get("project") or "default"
    effective["secret_id"] = chosen.get("secret_id")
    if chosen.get("endpoint"):
        effective["endpoint"] = chosen["endpoint"]
    return effective, key_ref_id(chosen)


def mark_rate_limited(ref_id: str | None, *, cooldown_s: float = DEFAULT_COOLDOWN_SEC) -> None:
    """Put ``ref_id`` on temporary 429 cooldown."""
    if not ref_id:
        return
    with _lock:
        _cooldown_until[ref_id] = _monotonic() + max(1.0, float(cooldown_s))


def clear_cooldown(ref_id: str | None) -> None:
    if not ref_id:
        return
    with _lock:
        _cooldown_until.pop(ref_id, None)


def reset_state() -> None:
    """Reset cursors and cooldowns (for unit tests)."""
    with _lock:
        _cursors.clear()
        _cooldown_until.clear()
