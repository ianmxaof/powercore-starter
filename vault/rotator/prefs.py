"""Vincent prefs: route mode, fixed hop, prompts, fallback flag."""

from __future__ import annotations

import json
import re
import uuid
from pathlib import Path
from typing import Any

from vault.paths import ensure_dirs, rotator_prefs_path
from vault.rotator.compact import DEFAULT_MAX_CHARS, DEFAULT_MAX_TURNS
from vault.rotator.route_hint import DEFAULT_LONG_TOKENS, DEFAULT_SHORT_TOKENS, positive_int_or_default
from vault.rotator.phase_route import (
    DEFAULT_PHASE_DECIDE_CAP,
    DEFAULT_PHASE_PICK,
    DEFAULT_PHASE_PROVIDERS,
    normalize_phase_pick,
    normalize_phase_providers,
)
from vault.rotator.jev import DEFAULT_JEV_DECIDE_HOPS, normalize_jev_decide_hops
from vault.rotator.instruction_set_route import (
    DEFAULT_MIN_CONF as DEFAULT_INSTRUCTION_SET_MIN_CONF,
    DEFAULT_PICK as DEFAULT_INSTRUCTION_SET_PICK,
    enrich_instruction_set,
    normalize_instruction_set_pick,
)
from vault.rotator.model_catalog import (
    DEFAULT_CAP as DEFAULT_TASK_LANE_CAP,
    DEFAULT_MIN_CONF as DEFAULT_TASK_LANE_MIN_CONF,
    DEFAULT_PICK as DEFAULT_TASK_LANE_PICK,
    normalize_sticky_mode,
    normalize_task_lane_pick,
)

_VALID_ROUTE_MODES = frozenset({"auto", "fixed"})
_MAX_INSTRUCTION_SETS = 12


def _one_instruction_set(raw: Any, *, fallback_custom: str = "", fallback_override: Any = None) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raw = {}
    sid = str(raw.get("id") or "").strip() or f"set-{uuid.uuid4().hex[:8]}"
    label = str(raw.get("label") or "").strip()
    custom = raw.get("custom_instructions")
    if custom is None:
        custom = fallback_custom
    override = raw.get("system_prompt_override")
    if "system_prompt_override" not in raw:
        override = fallback_override
    if override is None:
        override_out = None
    else:
        text = str(override).strip()
        override_out = text or None
    base = {
        "id": sid[:64],
        "label": label[:48],
        "custom_instructions": "" if custom is None else str(custom)[:8000],
        "system_prompt_override": None if override_out is None else str(override_out)[:16000],
        "when_hints": raw.get("when_hints"),
        "domains": raw.get("domains"),
        "stats": raw.get("stats"),
    }
    return enrich_instruction_set(base)


def _normalize_instruction_sets(
    raw: dict[str, Any],
    out: dict[str, Any],
    *,
    patch_keys: set[str] | None = None,
) -> None:
    """Keep instruction_sets + index coherent with active custom_instructions fields.

    ``patch_keys`` is the set of keys in the *incoming* prefs patch (not the full
    merged document). That lets a field-only save update the active slot without
    the deck overwriting it, and an index-only flip load the selected slot.
    """
    cleaned: list[dict[str, Any]] = []
    src = raw.get("instruction_sets")
    if isinstance(src, list):
        for item in src[:_MAX_INSTRUCTION_SETS]:
            cleaned.append(_one_instruction_set(item))
    if not cleaned:
        cleaned = [
            _one_instruction_set(
                {},
                fallback_custom=str(out.get("custom_instructions") or ""),
                fallback_override=out.get("system_prompt_override"),
            )
        ]
        cleaned[0]["label"] = cleaned[0]["label"] or "Set 1"
        cleaned[0]["id"] = "set-1"

    try:
        idx = int(raw.get("instruction_set_index", out.get("instruction_set_index", 0)))
    except (TypeError, ValueError):
        idx = 0
    idx = max(0, min(idx, len(cleaned) - 1))

    keys = patch_keys if patch_keys is not None else set(raw.keys())
    had_sets = "instruction_sets" in keys and isinstance(src, list)
    had_idx = "instruction_set_index" in keys
    had_active = "custom_instructions" in keys or "system_prompt_override" in keys

    if had_active and not had_sets:
        # Legacy / field-only save — write into the visible slot.
        cleaned[idx]["custom_instructions"] = str(out.get("custom_instructions") or "")
        ov = out.get("system_prompt_override")
        cleaned[idx]["system_prompt_override"] = None if ov is None else str(ov)
    elif had_sets and not had_idx and not had_active:
        # Deck-only save (browse/autosave pages) — keep the live ruleset.
        # Do not replace custom_instructions with whatever slot is being edited.
        cleaned[idx]["custom_instructions"] = str(out.get("custom_instructions") or "")
        ov = out.get("system_prompt_override")
        cleaned[idx]["system_prompt_override"] = None if ov is None else str(ov)
    elif had_sets or had_idx:
        # Flip or replace the deck — active fields follow the selected slot.
        active = cleaned[idx]
        out["custom_instructions"] = str(active.get("custom_instructions") or "")
        out["system_prompt_override"] = active.get("system_prompt_override")
    else:
        # Fresh normalize from disk — keep active fields authoritative for the slot.
        cleaned[idx]["custom_instructions"] = str(out.get("custom_instructions") or "")
        ov = out.get("system_prompt_override")
        cleaned[idx]["system_prompt_override"] = None if ov is None else str(ov)

    out["instruction_sets"] = cleaned
    out["instruction_set_index"] = idx


DEFAULT_PREFS: dict[str, Any] = {
    # Reserved: Desk panel engine gate — do not confuse with Vincent phase_routing.
    "auto_task_aware": False,
    # Vincent phase routing (plan|grind|verify): opt-in reorder of the Auto tail.
    "phase_routing": False,
    "phase_providers": {k: list(v) for k, v in DEFAULT_PHASE_PROVIDERS.items()},
    "phase_pick": DEFAULT_PHASE_PICK,  # order | decide (decide uses prefs decide_provider / JEV)
    "phase_decide_cap": DEFAULT_PHASE_DECIDE_CAP,
    # Task-lane catalog (data/model_lane_catalog.json): specialized model pick after phase.
    "task_lane_routing": False,
    "task_lane_pick": DEFAULT_TASK_LANE_PICK,  # catalog | decide | catalog+decide
    "task_lane_min_confidence": DEFAULT_TASK_LANE_MIN_CONF,  # JEV must clear this to lead
    "task_lane_cap": DEFAULT_TASK_LANE_CAP,
    # force = sticky always first (legacy); prefer = high-conf lane pick may lead.
    "sticky_mode": "force",
    # Legacy content-route flag; no effect in this build.
    "content_route": False,
    "content_route_threshold": 0.6,
    # Refusal-score ordering (off by default).
    "soft_refusal_score_sort": False,
    "soft_refusal_score_shadow": True,
    "soft_refusal_scores_path": None,  # None → %LOCALAPPDATA%/PowerCore/Vault/rotator/refusal_scores.json
    "route_mode": "auto",
    "fixed_provider": None,
    "fixed_model_id": None,
    "fallback_to_auto": True,
    "custom_instructions": "",
    "system_prompt_override": None,
    # Paginated instruction sets (Hub + Vault gear). Active slot mirrors the two fields above.
    "instruction_sets": [],
    "instruction_set_index": 0,
    # Sibling decide axis (vault/rotator/instruction_set_route.py): shadow-first.
    "instruction_set_routing": False,
    "instruction_set_pick": DEFAULT_INSTRUCTION_SET_PICK,  # sticky | decide
    "instruction_set_min_confidence": DEFAULT_INSTRUCTION_SET_MIN_CONF,
    "instruction_set_shadow": True,  # log would-use vs sticky
    "instruction_set_live": False,  # bind chosen set into compose for this turn
    "instruction_set_suggest": True,  # attach confirm-chip suggest after ask when useful
    # History compaction before each Ask (0/None = off); see vault/rotator/compact.py.
    "max_history_turns": DEFAULT_MAX_TURNS,
    "max_history_chars": DEFAULT_MAX_CHARS,
    # Auto route hint: prompt-size ordering of the local hop (vault/rotator/route_hint.py).
    "route_hint": True,
    "route_hint_short_tokens": DEFAULT_SHORT_TOKENS,
    "route_hint_long_tokens": DEFAULT_LONG_TOKENS,
    # Explicit [subtask] / route_override.subtask → local-first on Auto (independent of route_hint).
    "subtask_route": True,
    # Decision hop provider name (vault/rotator/decide.py); "stub" = offline deterministic.
    "decide_provider": "stub",
    # SystemOne decide failover (vault/rotator/jev.py): BeatAPI free → TypeSafe pin.
    "jev_decide_hops": [dict(h) for h in DEFAULT_JEV_DECIDE_HOPS],
    # Research Desk: decide() keep|watch|drop gate before the MoE panel (feeds/moe.py).
    "desk_prefilter": False,
    "desk_prefilter_threshold": 0.8,
    # Research Desk shadow mode: ask the decide provider about each item but NEVER skip anything; the answer
    # is only recorded in the report meta so it can be compared with the Council and your thumbs first.
    "desk_prefilter_shadow": False,
    # Adaptive panel depth (feeds/adaptive.py): none→free drop, single→chair-only, multi→full panel.
    "desk_adaptive_depth": False,
    # Phase 9 health ledger (vault/rotator/health.py). All default ON; each can be turned off.
    "health_ranking": True,  # learn from outcomes: rank auto candidates, skip cooling ones, last-OK model
    "max_auto_hops": 4,  # providers tried per auto ask (0 = all, the old behaviour)
    "hop_timeout_s": 20.0,  # per-hop read timeout on the auto walk (a fixed route keeps 60 s)
    "hop_connect_timeout_s": 5.0,
    "provider_max_concurrency": 2,  # simultaneous asks per provider (0 = unlimited)
    "provider_concurrency": {},  # per-provider override, e.g. {"featherless": 4}
    "rate_limit_retry": True,  # a 429: one jittered 2-5 s backoff retry on the SAME provider
    "auto_sticky": False,  # the top healthy route keeps first place while it stays healthy (no state.json write)
    "light_probe": True,  # daemon start + every 24 h: one tiny ping to providers with no outcome in 24 h
    # Auto routing only (an explicit fixed route, a lane expert's pin and a Models-tab sticky still reach these):
    "auto_exclude_providers": [],  # provider keys the auto walk never uses, e.g. ["featherless"]
    "auto_skip_image_models": True,  # pass over image-generation ids (-image / image-generation / imagen) in auto
    # Opt-in local CLI providers (vault/rotator/cli_agents.py): Claude Code, Codex, Bedrock, OpenCode, …
    "cli_providers": [],
    # Combo scoring (OmniRoute-inspired). Live off until shadow soak; shadow on when code present.
    "combo_scoring": False,
    "combo_shadow": True,
    "auto_variant": "",  # balanced | fast | cheap | coding | smart | offline | reliable
    "exploration_rate": 0.0,
}


def _non_negative_int(val: Any, default: int) -> int:
    try:
        n = int(val)
    except (TypeError, ValueError):
        return default
    return n if n >= 0 else default


def _positive_float(val: Any, default: float) -> float:
    try:
        f = float(val)
    except (TypeError, ValueError):
        return default
    return f if f > 0 else default


def _positive_int_or_none(val: Any) -> int | None:
    """Positive int, else None (= compaction off for that limit)."""
    try:
        n = int(val)
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


def _prefs_file() -> Path:
    ensure_dirs()
    path = rotator_prefs_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _normalize(
    raw: dict[str, Any] | None,
    *,
    patch_keys: set[str] | None = None,
) -> dict[str, Any]:
    out = dict(DEFAULT_PREFS)
    if not isinstance(raw, dict):
        _normalize_instruction_sets({}, out, patch_keys=patch_keys)
        return out

    route_mode = raw.get("route_mode", out["route_mode"])
    if route_mode in _VALID_ROUTE_MODES:
        out["route_mode"] = route_mode

    fixed_provider = raw.get("fixed_provider", out["fixed_provider"])
    if fixed_provider is None:
        out["fixed_provider"] = None
    else:
        fixed_provider = str(fixed_provider).strip() or None
        out["fixed_provider"] = fixed_provider

    fixed_model_id = raw.get("fixed_model_id", out["fixed_model_id"])
    if fixed_model_id is None:
        out["fixed_model_id"] = None
    else:
        fixed_model_id = str(fixed_model_id).strip() or None
        out["fixed_model_id"] = fixed_model_id

    if "fallback_to_auto" in raw:
        out["fallback_to_auto"] = bool(raw["fallback_to_auto"])

    if "custom_instructions" in raw:
        val = raw["custom_instructions"]
        out["custom_instructions"] = "" if val is None else str(val)

    if "system_prompt_override" in raw:
        override = raw["system_prompt_override"]
        if override is None:
            out["system_prompt_override"] = None
        else:
            text = str(override).strip()
            out["system_prompt_override"] = text or None

    _normalize_instruction_sets(
        raw if isinstance(raw, dict) else {},
        out,
        patch_keys=patch_keys,
    )

    for key in ("max_history_turns", "max_history_chars"):
        if key in raw:
            out[key] = _positive_int_or_none(raw[key])

    if "route_hint" in raw:
        out["route_hint"] = bool(raw["route_hint"])
    if "subtask_route" in raw:
        out["subtask_route"] = bool(raw["subtask_route"])
    for key, default in (
        ("route_hint_short_tokens", DEFAULT_SHORT_TOKENS),
        ("route_hint_long_tokens", DEFAULT_LONG_TOKENS),
    ):
        if key in raw:
            out[key] = positive_int_or_default(raw[key], default)

    if "decide_provider" in raw:
        val = raw["decide_provider"]
        name = val.strip().lower() if isinstance(val, str) else ""
        out["decide_provider"] = name if re.fullmatch(r"[a-z0-9_-]+", name) else "stub"
    if "jev_decide_hops" in raw:
        out["jev_decide_hops"] = normalize_jev_decide_hops(raw["jev_decide_hops"])

    for key in (
        "health_ranking",
        "rate_limit_retry",
        "auto_sticky",
        "light_probe",
        "combo_scoring",
        "combo_shadow",
    ):
        if key in raw:
            out[key] = bool(raw[key])
    if "auto_variant" in raw:
        from vault.rotator.auto_variant import parse_auto_variant

        parsed = parse_auto_variant(raw.get("auto_variant"))
        out["auto_variant"] = parsed.get("variant") or ""
    if "exploration_rate" in raw:
        try:
            rate = float(raw["exploration_rate"])
        except (TypeError, ValueError):
            rate = 0.0
        out["exploration_rate"] = max(0.0, min(1.0, rate))
    if "auto_exclude_providers" in raw:
        names = raw["auto_exclude_providers"]
        seen: set[str] = set()
        cleaned: list[str] = []
        for n in names if isinstance(names, (list, tuple)) else []:
            name = str(n).strip() if isinstance(n, str) else ""
            if name and name.lower() not in seen:
                seen.add(name.lower())
                cleaned.append(name)
        out["auto_exclude_providers"] = cleaned
    if "auto_skip_image_models" in raw:
        out["auto_skip_image_models"] = bool(raw["auto_skip_image_models"])
    if "cli_providers" in raw:
        from vault.rotator.cli_agents import PROVIDERS as _CLI

        names = raw["cli_providers"] if isinstance(raw["cli_providers"], (list, tuple)) else []
        wanted = {str(n).strip().lower() for n in names if isinstance(n, str)}
        out["cli_providers"] = [p for p in _CLI if p in wanted]
    if "max_auto_hops" in raw:
        out["max_auto_hops"] = _non_negative_int(raw["max_auto_hops"], DEFAULT_PREFS["max_auto_hops"])
    for key in ("hop_timeout_s", "hop_connect_timeout_s"):
        if key in raw:
            out[key] = _positive_float(raw[key], DEFAULT_PREFS[key])
    if "provider_max_concurrency" in raw:
        out["provider_max_concurrency"] = _non_negative_int(
            raw["provider_max_concurrency"], DEFAULT_PREFS["provider_max_concurrency"]
        )
    if "provider_concurrency" in raw:
        per = raw["provider_concurrency"]
        out["provider_concurrency"] = (
            {str(k).strip(): _non_negative_int(v, 0) for k, v in per.items() if str(k).strip()}
            if isinstance(per, dict)
            else {}
        )

    if "desk_prefilter" in raw:
        out["desk_prefilter"] = raw["desk_prefilter"] is True
    if "desk_prefilter_shadow" in raw:
        out["desk_prefilter_shadow"] = raw["desk_prefilter_shadow"] is True
    if "desk_prefilter_threshold" in raw:
        try:
            thr = float(raw["desk_prefilter_threshold"])
        except (TypeError, ValueError):
            thr = 0.8
        out["desk_prefilter_threshold"] = thr if 0.0 <= thr <= 1.0 else 0.8
    if "desk_adaptive_depth" in raw:
        out["desk_adaptive_depth"] = raw["desk_adaptive_depth"] is True

    if "phase_routing" in raw:
        out["phase_routing"] = raw["phase_routing"] is True
    if "phase_providers" in raw:
        out["phase_providers"] = normalize_phase_providers(raw["phase_providers"])
    if "phase_pick" in raw:
        out["phase_pick"] = normalize_phase_pick(raw["phase_pick"])
    if "phase_decide_cap" in raw:
        out["phase_decide_cap"] = _non_negative_int(
            raw["phase_decide_cap"], DEFAULT_PHASE_DECIDE_CAP
        )
        if out["phase_decide_cap"] < 2:
            out["phase_decide_cap"] = DEFAULT_PHASE_DECIDE_CAP

    if "content_route" in raw:
        out["content_route"] = raw["content_route"] is True
    if "content_route_threshold" in raw:
        try:
            thr = float(raw["content_route_threshold"])
        except (TypeError, ValueError):
            thr = 0.6
        out["content_route_threshold"] = thr if 0.0 <= thr <= 1.0 else 0.6
    if "soft_refusal_score_sort" in raw:
        out["soft_refusal_score_sort"] = raw["soft_refusal_score_sort"] is True
    if "soft_refusal_score_shadow" in raw:
        out["soft_refusal_score_shadow"] = raw["soft_refusal_score_shadow"] is not False
    if "soft_refusal_scores_path" in raw:
        sp = raw["soft_refusal_scores_path"]
        if sp is None:
            out["soft_refusal_scores_path"] = None
        else:
            text = str(sp).strip()
            out["soft_refusal_scores_path"] = text or None

    if "task_lane_routing" in raw:
        out["task_lane_routing"] = raw["task_lane_routing"] is True
    if "task_lane_pick" in raw:
        out["task_lane_pick"] = normalize_task_lane_pick(raw["task_lane_pick"])
    if "task_lane_min_confidence" in raw:
        try:
            thr = float(raw["task_lane_min_confidence"])
        except (TypeError, ValueError):
            thr = DEFAULT_TASK_LANE_MIN_CONF
        out["task_lane_min_confidence"] = thr if 0.0 <= thr <= 1.0 else DEFAULT_TASK_LANE_MIN_CONF
    if "task_lane_cap" in raw:
        out["task_lane_cap"] = _non_negative_int(raw["task_lane_cap"], DEFAULT_TASK_LANE_CAP)
        if out["task_lane_cap"] < 2:
            out["task_lane_cap"] = DEFAULT_TASK_LANE_CAP
    if "sticky_mode" in raw:
        out["sticky_mode"] = normalize_sticky_mode(raw["sticky_mode"])

    if "instruction_set_routing" in raw:
        out["instruction_set_routing"] = raw["instruction_set_routing"] is True
    if "instruction_set_pick" in raw:
        out["instruction_set_pick"] = normalize_instruction_set_pick(raw["instruction_set_pick"])
    if "instruction_set_min_confidence" in raw:
        try:
            thr = float(raw["instruction_set_min_confidence"])
        except (TypeError, ValueError):
            thr = DEFAULT_INSTRUCTION_SET_MIN_CONF
        out["instruction_set_min_confidence"] = (
            thr if 0.0 <= thr <= 1.0 else DEFAULT_INSTRUCTION_SET_MIN_CONF
        )
    if "instruction_set_shadow" in raw:
        out["instruction_set_shadow"] = raw["instruction_set_shadow"] is not False
    if "instruction_set_live" in raw:
        out["instruction_set_live"] = raw["instruction_set_live"] is True
    if "instruction_set_suggest" in raw:
        out["instruction_set_suggest"] = raw["instruction_set_suggest"] is not False

    return out


def get_prefs() -> dict[str, Any]:
    path = _prefs_file()
    if not path.is_file():
        return dict(DEFAULT_PREFS)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return dict(DEFAULT_PREFS)
    return _normalize(data if isinstance(data, dict) else None)


def set_prefs(prefs: dict[str, Any]) -> dict[str, Any]:
    """Merge partial prefs onto current, persist, return full prefs."""
    if not isinstance(prefs, dict):
        raise TypeError("prefs must be a dict")
    if "auto_task_aware" in prefs and prefs["auto_task_aware"] is not False:
        raise TypeError("task-aware routing activation is unavailable pending accepted harness/wiring; auto_task_aware must be boolean False")
    current = get_prefs()
    merged = dict(current)
    patch_keys = {k for k in prefs if k in DEFAULT_PREFS}
    for key in patch_keys:
        merged[key] = prefs[key]
    normalized = _normalize(merged, patch_keys=patch_keys)
    path = _prefs_file()
    path.write_text(json.dumps(normalized, indent=2) + "\n", encoding="utf-8")
    try:
        from vault.rotator.shared_prefs_sync import push_rotator_to_shared

        # an explicit Auto also drops the shared sticky, or the next GET would pin the old route again
        push_rotator_to_shared(rotator_prefs=normalized, clear_sticky="route_mode" in prefs and normalized.get("route_mode") == "auto")
    except Exception:
        pass
    return normalized
