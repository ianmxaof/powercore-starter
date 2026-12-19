"""Vincent phase routing: plan / grind / verify prefer different provider classes.

Opt-in via prefs ``phase_routing``. Separate from Desk ``auto_task_aware`` (panel engine gate).
Sticky (Models-tab pin) stays first; only the non-sticky tail is reordered.
"""

from __future__ import annotations

from typing import Any

PHASES = frozenset({"plan", "grind", "verify"})

# Default provider preference per phase (first listed = preferred). Only keys that
# exist in the live hop pool are used; missing providers are skipped.
DEFAULT_PHASE_PROVIDERS: dict[str, list[str]] = {
    # Planning / long-form reasoning first when available.
    "plan": ["experiential", "moonmath", "openrouter", "featherless", "groq"],
    # Long mechanical grind: cloud OpenAI-compat with usage headroom.
    "grind": ["openrouter", "featherless", "deepseek", "groq", "cerebras"],
    # Cheap / local verify (tests, boilerplate checks).
    "verify": ["local", "moonmath", "groq", "cerebras", "openrouter"],
}

PHASE_RUBRIC = {
    "plan": "Planning, design, ops character, and scoped instructions that may need a looser model.",
    "grind": "Long mechanical implementation after a plan is locked; prefer a rigid frontier-class hop.",
    "verify": "Tests, boilerplate, and cheap checks; prefer free or fast local hops.",
}

DEFAULT_PHASE_PICK = "order"  # order | decide
DEFAULT_PHASE_DECIDE_CAP = 8


def normalize_phase(raw: Any) -> str | None:
    """Return a known phase id or None (unknown / blank = no phase routing)."""
    if not isinstance(raw, str):
        return None
    name = raw.strip().lower()
    return name if name in PHASES else None


def normalize_phase_providers(raw: Any) -> dict[str, list[str]]:
    """Merge user map onto defaults; drop unknown phases and blank provider names."""
    out: dict[str, list[str]] = {k: list(v) for k, v in DEFAULT_PHASE_PROVIDERS.items()}
    if not isinstance(raw, dict):
        return out
    for phase, names in raw.items():
        key = normalize_phase(phase)
        if key is None:
            continue
        cleaned: list[str] = []
        seen: set[str] = set()
        for n in names if isinstance(names, (list, tuple)) else []:
            if not isinstance(n, str):
                continue
            p = n.strip()
            if not p or p.lower() in seen:
                continue
            seen.add(p.lower())
            cleaned.append(p)
        if cleaned:
            out[key] = cleaned
    return out


def normalize_phase_pick(raw: Any) -> str:
    name = raw.strip().lower() if isinstance(raw, str) else ""
    return name if name in ("order", "decide") else DEFAULT_PHASE_PICK


def _provider_of(pair: tuple[dict[str, Any], str | None]) -> str:
    return str(pair[0].get("provider") or "").strip()


def apply_phase_order(
    ordered: list[tuple[dict[str, Any], str | None]],
    *,
    phase: str,
    preferred: list[str],
    sticky_provider: str | None,
) -> tuple[list[tuple[dict[str, Any], str | None]], str | None]:
    """Reorder the non-sticky tail: preferred providers first (stable within each group)."""
    phase = normalize_phase(phase) or ""
    if not phase or not preferred or not ordered:
        return list(ordered), None

    sp = (sticky_provider or "").strip().lower()
    head_n = 0
    if ordered and sp and _provider_of(ordered[0]).lower() == sp:
        head_n = 1
    head, tail = list(ordered[:head_n]), list(ordered[head_n:])
    if not tail:
        return list(ordered), None

    want = [p.strip().lower() for p in preferred if isinstance(p, str) and p.strip()]
    prefer_set = set(want)
    preferred_pairs: list[tuple[dict[str, Any], str | None]] = []
    # Keep preference order across providers that appear in the tail.
    by_prov: dict[str, list[tuple[dict[str, Any], str | None]]] = {}
    others: list[tuple[dict[str, Any], str | None]] = []
    for pair in tail:
        key = _provider_of(pair).lower()
        if key in prefer_set:
            by_prov.setdefault(key, []).append(pair)
        else:
            others.append(pair)
    for key in want:
        preferred_pairs.extend(by_prov.get(key, []))

    new_tail = preferred_pairs + others
    if new_tail == tail:
        return list(ordered), None
    hit = [p for p in preferred if p.strip().lower() in by_prov]
    note = f"phase {phase}: prefer {', '.join(hit)}" if hit else f"phase {phase}: no preferred hops in pool"
    return head + new_tail, note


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


def decide_phase_provider(
    *,
    phase: str,
    candidates: list[str],
    messages: list[dict] | None,
    prefs: dict[str, Any],
    decide_fn: Any = None,
) -> tuple[str | None, str | None]:
    """Ask ``decide()`` which provider fits this phase. Returns (provider|None, log note|None).

    ``candidates`` must already be capped and present in the hop pool. On stub / failure /
    out-of-menu, returns (None, note) so the caller keeps the order-only preference.
    """
    phase = normalize_phase(phase) or ""
    opts: list[str] = []
    seen: set[str] = set()
    for c in candidates:
        if not isinstance(c, str):
            continue
        name = c.strip()
        if not name or name.lower() in seen:
            continue
        seen.add(name.lower())
        opts.append(name)
    if len(opts) < 2 or not phase:
        return None, None

    from vault.rotator.decide import decide as _decide

    fn = decide_fn if decide_fn is not None else _decide
    rubric = PHASE_RUBRIC.get(phase, phase)
    blob = f"phase={phase}\n{rubric}\n\n{last_user_text(messages)}"
    try:
        result = fn(blob, opts, prefs=prefs)
    except Exception as exc:  # noqa: BLE001 - routing stays order-only
        return None, f"phase {phase} decide failed: {type(exc).__name__}"

    choice = result.get("choice") if isinstance(result, dict) else None
    provider_name = result.get("provider") if isinstance(result, dict) else None
    conf = float(result.get("confidence") or 0.0) if isinstance(result, dict) else 0.0
    if not isinstance(choice, str) or choice not in opts:
        return None, f"phase {phase} decide: no usable choice"
    # Stub hash picks (confidence 0) are noise for model selection — keep order.
    if provider_name == "stub" and conf <= 0.0:
        return None, f"phase {phase} decide: stub ignored (confidence {conf})"
    return choice, f"phase {phase} decide: {choice} (provider={provider_name}, conf={conf:.2f})"


def promote_provider(
    ordered: list[tuple[dict[str, Any], str | None]],
    *,
    provider: str,
    sticky_provider: str | None,
) -> list[tuple[dict[str, Any], str | None]]:
    """Move the first matching non-sticky hop to the front of the tail."""
    want = (provider or "").strip().lower()
    if not want or not ordered:
        return list(ordered)
    sp = (sticky_provider or "").strip().lower()
    head_n = 0
    if ordered and sp and _provider_of(ordered[0]).lower() == sp:
        head_n = 1
    head, tail = list(ordered[:head_n]), list(ordered[head_n:])
    match_i = next((i for i, p in enumerate(tail) if _provider_of(p).lower() == want), None)
    if match_i is None or match_i == 0:
        return list(ordered)
    pick = tail.pop(match_i)
    return head + [pick] + tail


def apply_phase_routing_with_sticky(
    ordered: list[tuple[dict[str, Any], str | None]],
    *,
    phase: str | None,
    prefs: dict[str, Any],
    messages: list[dict] | None,
    sticky_provider: str | None,
    failover_log: list[str],
    decide_fn: Any = None,
) -> list[tuple[dict[str, Any], str | None]]:
    if not prefs.get("phase_routing"):
        return ordered
    ph = normalize_phase(phase)
    if ph is None:
        return ordered

    preferred_map = normalize_phase_providers(prefs.get("phase_providers"))
    preferred = preferred_map.get(ph) or list(DEFAULT_PHASE_PROVIDERS.get(ph) or [])
    out, note = apply_phase_order(
        ordered, phase=ph, preferred=preferred, sticky_provider=sticky_provider
    )
    if note:
        failover_log.append(note)

    pick_mode = normalize_phase_pick(prefs.get("phase_pick"))
    if pick_mode != "decide":
        return out

    try:
        cap = int(prefs.get("phase_decide_cap") or DEFAULT_PHASE_DECIDE_CAP)
    except (TypeError, ValueError):
        cap = DEFAULT_PHASE_DECIDE_CAP
    if cap < 2:
        cap = DEFAULT_PHASE_DECIDE_CAP

    # Candidates: preferred providers that still appear in the ordered pool, capped.
    present = {_provider_of(p).lower(): _provider_of(p) for p in out}
    shortlist: list[str] = []
    for name in preferred:
        key = name.strip().lower()
        if key in present and present[key] not in shortlist:
            shortlist.append(present[key])
        if len(shortlist) >= cap:
            break
    # If preference list missed everyone, fall back to first N non-sticky providers.
    if len(shortlist) < 2:
        sp = (sticky_provider or "").strip().lower()
        shortlist = []
        for pair in out:
            prov = _provider_of(pair)
            if not prov or prov.lower() == sp:
                continue
            if prov not in shortlist:
                shortlist.append(prov)
            if len(shortlist) >= cap:
                break

    chosen, dnote = decide_phase_provider(
        phase=ph, candidates=shortlist, messages=messages, prefs=prefs, decide_fn=decide_fn
    )
    if dnote:
        failover_log.append(dnote)
    if chosen:
        out = promote_provider(out, provider=chosen, sticky_provider=sticky_provider)
    return out
