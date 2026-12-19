"""Machine-readable model-lane catalog for task-aware Auto picks.

Shipped JSON: ``data/model_lane_catalog.json`` (schema ``model-lane-catalog/1``).
Front-matter fields (lanes + per-model jev_rubric / cost_tier / specialization)
feed a deterministic shortlist; optional JEV decide promotes one hop when
confidence clears ``task_lane_min_confidence``.

Sticky behaviour is gated by prefs ``sticky_mode``:
``force`` (default legacy) vs ``prefer`` (high-conf lane pick may lead).
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

SCHEMA = "model-lane-catalog/1"
SHIPPED = Path(__file__).resolve().parent / "model_lane_catalog.json"

COST_RANK = {"free": 0, "cheap": 1, "mid": 2, "expensive": 3}
SPEED_RANK = {"fast": 0, "medium": 1, "slow": 2}
DEFAULT_MIN_CONF = 0.7
DEFAULT_CAP = 6
DEFAULT_PICK = "catalog+decide"  # catalog | decide | catalog+decide
# When route_override.phase is set, force this lane (phase wins over keyword score).
PHASE_FORCED_LANE: dict[str, str] = {
    "verify": "verify_cheap",
    "grind": "cyber_coding",
}
_TOKEN_RE = re.compile(r"[a-z0-9]+")


def _tokens(s: str) -> set[str]:
    return set(_TOKEN_RE.findall((s or "").lower()))


def normalize_sticky_mode(raw: Any) -> str:
    name = raw.strip().lower() if isinstance(raw, str) else ""
    return name if name in ("force", "prefer") else "force"


def normalize_task_lane_pick(raw: Any) -> str:
    name = raw.strip().lower() if isinstance(raw, str) else ""
    return name if name in ("catalog", "decide", "catalog+decide") else DEFAULT_PICK


def _clamp_conf(val: Any, default: float = DEFAULT_MIN_CONF) -> float:
    try:
        f = float(val)
    except (TypeError, ValueError):
        return default
    if f != f:
        return default
    return max(0.0, min(1.0, f))


def load_catalog(path: Path | None = None) -> dict[str, Any]:
    """Load and lightly validate the shipped (or override) catalog."""
    p = path or SHIPPED
    raw = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or raw.get("schema") != SCHEMA:
        raise ValueError(f"unsupported catalog schema at {p}")
    lanes = raw.get("lanes")
    models = raw.get("models")
    if not isinstance(lanes, dict) or not isinstance(models, list):
        raise ValueError("catalog requires lanes object and models list")
    return raw


@lru_cache(maxsize=1)
def _cached_shipped() -> dict[str, Any]:
    return load_catalog(SHIPPED)


def shipped_catalog() -> dict[str, Any]:
    """Shipped catalog (process-cached)."""
    return _cached_shipped()


def clear_catalog_cache() -> None:
    _cached_shipped.cache_clear()


def last_user_text(messages: list[dict] | None, *, limit: int = 800) -> str:
    for m in reversed(messages or []):
        if not isinstance(m, dict):
            continue
        if str(m.get("role") or "").strip().lower() != "user":
            continue
        content = m.get("content")
        text = content if isinstance(content, str) else str(content or "")
        text = text.strip()
        if text:
            return text[:limit]
    return ""


def score_lane(text: str, lane: dict[str, Any]) -> int:
    """Keyword overlap between user text and lane keywords (deterministic)."""
    toks = _tokens(text)
    keys = lane.get("keywords") if isinstance(lane, dict) else None
    if not toks or not isinstance(keys, list):
        return 0
    score = 0
    for kw in keys:
        if not isinstance(kw, str) or not kw.strip():
            continue
        kt = _tokens(kw)
        if kt and kt <= toks:
            score += max(1, len(kt))
        elif any(t in toks for t in kt):
            score += 1
    return score


def infer_lane_id(
    text: str,
    catalog: dict[str, Any] | None = None,
    *,
    phase: str | None = None,
) -> tuple[str | None, int, str | None]:
    """Return (lane_id|None, score, note).

    When ``phase`` is ``verify`` or ``grind``, that phase forces its lane (wins over
    keyword score). ``plan`` does not hard-force — keyword + phase_hint boost only.
    Ties → None (ambiguous).
    """
    cat = catalog or shipped_catalog()
    lanes = cat.get("lanes") or {}
    if not isinstance(lanes, dict):
        return None, 0, "task_lane: empty text"

    ph = (phase or "").strip().lower()
    forced = PHASE_FORCED_LANE.get(ph)
    if forced and forced in lanes:
        return forced, 99, f"task_lane: {forced} (phase={ph})"

    if not text.strip():
        return None, 0, "task_lane: empty text"

    scored: list[tuple[int, str]] = []
    for lid, lane in lanes.items():
        if not isinstance(lane, dict):
            continue
        s = score_lane(text, lane)
        if ph and isinstance(lane.get("phase_hint"), list):
            hints = {str(h).strip().lower() for h in lane["phase_hint"]}
            if ph in hints:
                s += 2
        if s > 0:
            scored.append((s, str(lid)))
    if not scored:
        return None, 0, "task_lane: no keyword hit"
    scored.sort(key=lambda x: (-x[0], x[1]))
    best_s, best_id = scored[0]
    if len(scored) > 1 and scored[1][0] == best_s:
        return None, best_s, f"task_lane: ambiguous tie score={best_s}"
    return best_id, best_s, f"task_lane: {best_id} (score={best_s})"


def _provider_of(pair: tuple[dict[str, Any], str | None]) -> str:
    return str(pair[0].get("provider") or "").strip()


def _norm_id(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (s or "").lower())


def match_model_to_pool(
    model: dict[str, Any],
    ordered: list[tuple[dict[str, Any], str | None]],
) -> tuple[dict[str, Any], str] | None:
    """If a catalog model is reachable via a live hop, return (hop, model_id)."""
    if not isinstance(model, dict):
        return None
    mid = str(model.get("id") or "").strip()
    if not mid:
        return None
    providers = {
        str(p).strip().lower()
        for p in (model.get("providers") or [])
        if isinstance(p, str) and p.strip()
    }
    aliases = [mid]
    for a in model.get("aliases") or []:
        if isinstance(a, str) and a.strip():
            aliases.append(a.strip())
    alias_norms = {_norm_id(a) for a in aliases}

    for hop, existing_mid in ordered:
        prov = _provider_of((hop, existing_mid)).lower()
        if providers and prov not in providers:
            continue
        # Prefer exact catalog id when provider matches.
        if existing_mid and _norm_id(str(existing_mid)) in alias_norms:
            return hop, str(existing_mid).strip()
        if prov in providers or not providers:
            return hop, mid
    return None


def shortlist_for_lane(
    lane_id: str,
    ordered: list[tuple[dict[str, Any], str | None]],
    catalog: dict[str, Any] | None = None,
    *,
    cap: int = DEFAULT_CAP,
    sticky_provider: str | None = None,
    sticky_mode: str | None = None,
) -> list[dict[str, Any]]:
    """Catalog models in ``lane_id`` that match the live pool, cheapest/fastest first.

    ``sticky_mode=prefer`` (default for Auto): sort **cost → speed → sticky_miss →
    priority** so free hosts can beat a paid sticky pin. ``sticky_mode=force``:
    sticky provider first, then cost/speed (legacy soft-coherence pin).
    """
    cat = catalog or shipped_catalog()
    models = cat.get("models") if isinstance(cat.get("models"), list) else []
    sticky = (sticky_provider or "").strip().lower()
    mode = normalize_sticky_mode(sticky_mode if sticky_mode is not None else "prefer")
    hits: list[tuple[int, int, int, int, dict[str, Any], dict[str, Any], str]] = []
    for model in models:
        if not isinstance(model, dict):
            continue
        lanes = model.get("lanes") or []
        if lane_id not in lanes:
            continue
        matched = match_model_to_pool(model, ordered)
        if matched is None:
            continue
        hop, mid = matched
        prov = _provider_of((hop, mid)).lower()
        cost = COST_RANK.get(str(model.get("cost_tier") or "mid").lower(), 2)
        speed = SPEED_RANK.get(str(model.get("speed_tier") or "medium").lower(), 1)
        sticky_miss = 0 if sticky and prov == sticky else (1 if sticky else 0)
        try:
            prio = int(model.get("priority", 100))
        except (TypeError, ValueError):
            prio = 100
        hits.append((sticky_miss, cost, speed, prio, model, hop, mid))
    if mode == "force":
        # Sticky host first (even vs free other hosts), then cost/speed.
        hits.sort(
            key=lambda row: (row[0], row[1], row[2], row[3], str(row[4].get("id") or ""))
        )
    else:
        # prefer: free/cheap first; sticky only breaks ties at equal cost/speed.
        hits.sort(
            key=lambda row: (row[1], row[2], row[0], row[3], str(row[4].get("id") or ""))
        )
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for _sm, _c, _s, _p, model, hop, mid in hits:
        key = f"{_provider_of((hop, mid)).lower()}::{mid.lower()}"
        if key in seen:
            continue
        seen.add(key)
        out.append({"model": model, "hop": hop, "model_id": mid})
        if len(out) >= max(1, cap):
            break
    return out


def _option_label(entry: dict[str, Any]) -> str:
    model = entry["model"]
    mid = entry["model_id"]
    prov = _provider_of((entry["hop"], mid))
    rubric = str(model.get("jev_rubric") or model.get("specialization") or mid).strip()
    cost = model.get("cost_tier") or "?"
    speed = model.get("speed_tier") or "?"
    return f"{prov}/{mid} [{cost}/{speed}] — {rubric}"


def promote_model(
    ordered: list[tuple[dict[str, Any], str | None]],
    *,
    provider: str,
    model_id: str,
    sticky_provider: str | None,
    sticky_mode: str,
) -> list[tuple[dict[str, Any], str | None]]:
    """Pin provider/model at front of tail, or absolute front when sticky_mode=prefer."""
    want_p = (provider or "").strip().lower()
    want_m = (model_id or "").strip()
    if not want_p or not want_m or not ordered:
        return list(ordered)

    sticky_mode = normalize_sticky_mode(sticky_mode)
    sp = (sticky_provider or "").strip().lower()

    # Update / lead with the matching hop wherever it sits.
    match_i = next(
        (i for i, p in enumerate(ordered) if _provider_of(p).lower() == want_p),
        None,
    )
    if match_i is None:
        return list(ordered)
    hop = ordered[match_i][0]
    rest = [p for i, p in enumerate(ordered) if i != match_i]

    if sticky_mode == "prefer":
        return [(hop, want_m)] + rest

    # force: sticky provider stays first; if the pick is that provider, pin its model id.
    if sp and rest and _provider_of(rest[0]).lower() == sp and want_p != sp:
        # Sticky head was not the removed hop — rebuild with sticky first.
        sticky_pair = rest[0]
        others = rest[1:]
        return [sticky_pair, (hop, want_m)] + [
            p for p in others if _provider_of(p).lower() != want_p
        ]
    if sp and want_p == sp:
        return [(hop, want_m)] + rest
    if sp and ordered and _provider_of(ordered[0]).lower() == sp and match_i != 0:
        return [ordered[0], (hop, want_m)] + [
            p for i, p in enumerate(ordered) if i not in (0, match_i)
        ]
    return [(hop, want_m)] + rest


def apply_task_lane_routing(
    ordered: list[tuple[dict[str, Any], str | None]],
    *,
    prefs: dict[str, Any],
    messages: list[dict] | None,
    sticky_provider: str | None,
    failover_log: list[str],
    phase: str | None = None,
    decide_fn: Any = None,
    catalog: dict[str, Any] | None = None,
) -> list[tuple[dict[str, Any], str | None]]:
    """Reorder Auto hops using the lane catalog (+ optional high-conf JEV)."""
    if not prefs.get("task_lane_routing"):
        return ordered
    if not ordered:
        return ordered

    cat = catalog or shipped_catalog()
    text = last_user_text(messages)
    lane_id, score, note = infer_lane_id(text, cat, phase=phase)
    if note:
        failover_log.append(note)

    pick_mode = normalize_task_lane_pick(prefs.get("task_lane_pick"))
    min_conf = _clamp_conf(prefs.get("task_lane_min_confidence"), DEFAULT_MIN_CONF)
    try:
        cap = int(prefs.get("task_lane_cap") or DEFAULT_CAP)
    except (TypeError, ValueError):
        cap = DEFAULT_CAP
    if cap < 2:
        cap = DEFAULT_CAP
    sticky_mode = normalize_sticky_mode(prefs.get("sticky_mode"))

    # Ambiguous lane → optional JEV among lane ids (decide modes only).
    if lane_id is None and pick_mode in ("decide", "catalog+decide") and text:
        lanes = cat.get("lanes") or {}
        lane_opts = [str(k) for k in lanes.keys() if isinstance(lanes.get(k), dict)]
        if len(lane_opts) >= 2:
            from vault.rotator.decide import decide as _decide

            fn = decide_fn if decide_fn is not None else _decide
            # Pass rich labels so JEV criteria carry front-matter rubrics.
            label_to_id = {
                f"{lid}: {lanes[lid].get('jev_rubric') or lanes[lid].get('title') or lid}": lid
                for lid in lane_opts
            }
            try:
                result = fn(text, list(label_to_id.keys()), prefs=prefs)
            except TypeError:
                result = fn(text, list(label_to_id.keys()))
            except Exception as exc:  # noqa: BLE001
                failover_log.append(f"task_lane lane-decide failed: {type(exc).__name__}")
                result = None
            if isinstance(result, dict):
                choice = result.get("choice")
                conf = _clamp_conf(result.get("confidence"), 0.0)
                prov = result.get("provider") or "?"
                if choice in label_to_id and conf >= min_conf and prov != "stub":
                    lane_id = label_to_id[choice]
                    failover_log.append(
                        f"task_lane lane-decide: {lane_id} (provider={prov}, conf={conf:.2f})"
                    )
                elif choice in label_to_id and (conf < min_conf or prov == "stub"):
                    failover_log.append(
                        f"task_lane lane-decide ignored (conf={conf:.2f}, provider={prov})"
                    )

    if not lane_id:
        return ordered

    shortlist = shortlist_for_lane(
        lane_id,
        ordered,
        cat,
        cap=cap,
        sticky_provider=sticky_provider,
        sticky_mode=sticky_mode,
    )
    if not shortlist:
        failover_log.append(f"task_lane: {lane_id} has no pool matches")
        return ordered

    chosen = shortlist[0]
    conf_used = float((cat.get("lanes") or {}).get(lane_id, {}).get("confidence") or 0.0)

    if pick_mode in ("decide", "catalog+decide") and len(shortlist) >= 2:
        from vault.rotator.decide import decide as _decide

        fn = decide_fn if decide_fn is not None else _decide
        labels = [_option_label(e) for e in shortlist]
        label_map = {labels[i]: shortlist[i] for i in range(len(labels))}
        blob = f"lane={lane_id}\n{(cat.get('lanes') or {}).get(lane_id, {}).get('jev_rubric', '')}\n\n{text}"
        try:
            result = fn(blob, labels, prefs=prefs)
        except TypeError:
            result = fn(blob, labels)
        except Exception as exc:  # noqa: BLE001
            failover_log.append(f"task_lane model-decide failed: {type(exc).__name__}")
            result = None
        if isinstance(result, dict):
            choice = result.get("choice")
            conf = _clamp_conf(result.get("confidence"), 0.0)
            dprov = result.get("provider") or "?"
            if choice in label_map and conf >= min_conf and dprov != "stub":
                chosen = label_map[choice]
                conf_used = conf
                failover_log.append(
                    f"task_lane model-decide: {chosen['model_id']} "
                    f"(provider={dprov}, conf={conf:.2f})"
                )
            else:
                failover_log.append(
                    f"task_lane model-decide kept catalog#1 "
                    f"(conf={conf:.2f}, provider={dprov})"
                )
                # catalog+decide: keep cheapest shortlist[0]
                conf_used = max(conf_used, score / 10.0 if score else 0.0)
    else:
        failover_log.append(
            f"task_lane catalog: {chosen['model_id']} on "
            f"{_provider_of((chosen['hop'], chosen['model_id']))} "
            f"(lane={lane_id}, cost={chosen['model'].get('cost_tier')})"
        )

    # Prefer mode only leads when we have a real pick (always true here).
    # Low catalog-only confidence still promotes on the non-sticky tail (force sticky).
    out = promote_model(
        ordered,
        provider=_provider_of((chosen["hop"], chosen["model_id"])),
        model_id=chosen["model_id"],
        sticky_provider=sticky_provider,
        sticky_mode=sticky_mode if conf_used >= min_conf else "force",
    )
    if sticky_mode == "prefer" and conf_used >= min_conf:
        failover_log.append(
            f"task_lane sticky_mode=prefer: leading with {chosen['model_id']} "
            f"(conf={conf_used:.2f})"
        )
    return out
