"""Multi-factor Auto hop scoring (Phase 1) — real feeds only; shadow-friendly.

Inspired by OmniRoute auto-combo weights (MIT); see docs/NOTICE_OMNIROUTE.md.
Missing factors are omitted from the weight sum (renormalize over active terms).
"""

from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any

# Active Phase-1 factors only (no weight-0 stubs).
FACTORS = ("health", "latencyInv", "reliability")

DEFAULT_WEIGHTS: dict[str, float] = {
    "health": 0.40,
    "latencyInv": 0.30,
    "reliability": 0.30,
}

# Mode packs renormalized over the same three factors.
MODE_PACKS: dict[str, dict[str, float]] = {
    "balanced": dict(DEFAULT_WEIGHTS),
    "ship-fast": {"health": 0.35, "latencyInv": 0.50, "reliability": 0.15},
    "cost-saver": {"health": 0.40, "latencyInv": 0.20, "reliability": 0.40},  # cost later; keep stable
    "quality-first": {"health": 0.30, "latencyInv": 0.20, "reliability": 0.50},
    "offline-friendly": {"health": 0.55, "latencyInv": 0.15, "reliability": 0.30},
    "reliability-first": {"health": 0.45, "latencyInv": 0.15, "reliability": 0.40},
}

VARIANT_TO_PACK: dict[str, str] = {
    "": "balanced",
    "balanced": "balanced",
    "fast": "ship-fast",
    "cheap": "cost-saver",
    "coding": "quality-first",
    "smart": "quality-first",
    "offline": "offline-friendly",
    "reliable": "reliability-first",
}

SPEED_BUDGET_MS = 3000.0


def normalize_weights(weights: dict[str, float], *, factors: tuple[str, ...] = FACTORS) -> dict[str, float]:
    cleaned = {f: float(weights.get(f) or 0.0) for f in factors}
    total = sum(max(0.0, v) for v in cleaned.values())
    if total <= 0:
        n = len(factors) or 1
        return {f: 1.0 / n for f in factors}
    return {f: max(0.0, cleaned[f]) / total for f in factors}


def weights_for_variant(variant: str | None) -> dict[str, float]:
    name = (variant or "").strip().lower()
    pack_id = VARIANT_TO_PACK.get(name, "balanced")
    return normalize_weights(MODE_PACKS.get(pack_id, DEFAULT_WEIGHTS))


def _health_term(bucket: int) -> float:
    # route_bucket: 0 healthy, 1 unknown, 2 failing, 3 cooling (usually skipped before score)
    if bucket == 0:
        return 1.0
    if bucket == 1:
        return 0.55
    if bucket == 2:
        return 0.25
    return 0.0


def _latency_term(ema_ms: float | None) -> float:
    if ema_ms is None or not math.isfinite(ema_ms) or ema_ms < 0:
        return 0.5
    return SPEED_BUDGET_MS / (SPEED_BUDGET_MS + float(ema_ms))


def _reliability_term(ok: int, fail: int) -> float:
    return (ok + 1) / (ok + fail + 2)


def score_candidate(
    *,
    snap_row: dict[str, Any] | None,
    provider_row: dict[str, Any] | None,
    bucket: int,
    weights: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Return {score, terms} for one hop. Pure — no I/O."""
    w = normalize_weights(weights or DEFAULT_WEIGHTS)
    row = snap_row or provider_row or {}
    ok = int(row.get("ok_count") or 0)
    fail = int(row.get("fail_count") or 0)
    ema = row.get("ema_latency_ms")
    if ema is not None:
        try:
            ema = float(ema)
        except (TypeError, ValueError):
            ema = None

    terms = {
        "health": {"value": _health_term(bucket), "weight": w["health"]},
        "latencyInv": {"value": _latency_term(ema), "weight": w["latencyInv"]},
        "reliability": {"value": _reliability_term(ok, fail), "weight": w["reliability"]},
    }
    for t in terms.values():
        t["contribution"] = t["value"] * t["weight"]
    total = sum(t["contribution"] for t in terms.values())
    return {"score": total, "terms": terms}


def order_pairs(
    rest: list[tuple[int, dict[str, Any], str | None]],
    *,
    snap: dict,
    now: datetime,
    variant: str | None = None,
    route_bucket_fn,
    prov_of,
) -> tuple[list[tuple[int, dict[str, Any], str | None]], list[dict[str, Any]]]:
    """Sort the non-sticky rest by combo score (desc). Returns (sorted_rest, score_rows)."""
    weights = weights_for_variant(variant)
    scored: list[tuple[float, float, int, dict[str, Any], str | None, dict[str, Any]]] = []
    score_rows: list[dict[str, Any]] = []
    for idx, hop, model in rest:
        prov = prov_of(hop)
        bucket = route_bucket_fn(snap, prov, model, now)
        mrow = snap.get((prov, (model or "").strip())) if model else None
        prow = snap.get((prov, ""))
        detail = score_candidate(snap_row=mrow, provider_row=prow, bucket=bucket, weights=weights)
        lat = (mrow or prow or {}).get("ema_latency_ms")
        try:
            lat_f = float(lat) if lat is not None else math.inf
        except (TypeError, ValueError):
            lat_f = math.inf
        scored.append((-detail["score"], lat_f, idx, hop, model, detail))
        score_rows.append(
            {
                "provider": prov,
                "model_id": model,
                "score": detail["score"],
                "bucket": bucket,
                "top_terms": sorted(
                    ((k, v["contribution"]) for k, v in detail["terms"].items()),
                    key=lambda p: -p[1],
                )[:3],
            }
        )
    scored.sort(key=lambda t: (t[0], t[1], t[2]))
    ordered = [(idx, hop, model) for _neg, _lat, idx, hop, model, _d in scored]
    return ordered, score_rows


def pack_sums_ok(tol: float = 1e-6) -> bool:
    for pack in MODE_PACKS.values():
        w = normalize_weights(pack)
        if abs(sum(w.values()) - 1.0) > tol:
            return False
    return True
