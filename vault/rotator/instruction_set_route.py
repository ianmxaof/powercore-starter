"""Sibling decide axis: which custom-instruction set to inject for a Vincent turn.

Walk order (design lock): phase → task lane → **instruction_set** → compose →
content_route. JEV rates set ids separately from model/lane menus.

Modes (prefs):
- ``instruction_set_routing`` master gate
- ``instruction_set_pick``: sticky | decide
- ``instruction_set_shadow``: log would-use vs sticky (default on when routing)
- ``instruction_set_live``: bind chosen set into compose for this turn only
- ``instruction_set_min_confidence``: live / decide gate (stub/conf0 keeps sticky)

Suggest → confirm chip only (never silent mutate). Stats on each set feed rank.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

DEFAULT_PICK = "sticky"  # sticky | decide
DEFAULT_MIN_CONF = 0.7
_MAX_HINTS = 3
_MAX_DOMAINS = 8
_HINT_LEN = 160
_DOMAIN_LEN = 32
_TOKEN_RE = re.compile(r"[a-z0-9]+")


def normalize_instruction_set_pick(raw: Any) -> str:
    name = raw.strip().lower() if isinstance(raw, str) else ""
    return name if name in ("sticky", "decide") else DEFAULT_PICK


def _clamp_conf(val: Any, default: float = DEFAULT_MIN_CONF) -> float:
    try:
        f = float(val)
    except (TypeError, ValueError):
        return default
    if f != f:
        return default
    return max(0.0, min(1.0, f))


def _tokens(s: str) -> set[str]:
    return set(_TOKEN_RE.findall((s or "").lower()))


def normalize_when_hints(raw: Any) -> list[str]:
    out: list[str] = []
    if isinstance(raw, str) and raw.strip():
        raw = [raw]
    if not isinstance(raw, (list, tuple)):
        return out
    for item in raw:
        if not isinstance(item, str):
            continue
        text = " ".join(item.split()).strip()
        if not text:
            continue
        out.append(text[:_HINT_LEN])
        if len(out) >= _MAX_HINTS:
            break
    return out


def normalize_domains(raw: Any) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    if isinstance(raw, str) and raw.strip():
        raw = [raw]
    if not isinstance(raw, (list, tuple)):
        return out
    for item in raw:
        if not isinstance(item, str):
            continue
        name = item.strip().lower()[:_DOMAIN_LEN]
        if not name or name in seen:
            continue
        seen.add(name)
        out.append(name)
        if len(out) >= _MAX_DOMAINS:
            break
    return out


def normalize_stats(raw: Any) -> dict[str, Any]:
    base = {"uses": 0, "applied": 0, "ack": 0, "reject": 0, "last_chosen_at": None}
    if not isinstance(raw, dict):
        return dict(base)
    out = dict(base)
    for key in ("uses", "applied", "ack", "reject"):
        try:
            n = int(raw.get(key, 0))
        except (TypeError, ValueError):
            n = 0
        out[key] = max(0, n)
    ts = raw.get("last_chosen_at")
    if isinstance(ts, str) and ts.strip():
        out["last_chosen_at"] = ts.strip()[:40]
    return out


def enrich_instruction_set(raw: dict[str, Any]) -> dict[str, Any]:
    """Ensure index fields on a normalized set dict (mutates a copy)."""
    out = dict(raw) if isinstance(raw, dict) else {}
    out["when_hints"] = normalize_when_hints(out.get("when_hints"))
    out["domains"] = normalize_domains(out.get("domains"))
    out["stats"] = normalize_stats(out.get("stats"))
    return out


def sets_from_prefs(prefs: dict[str, Any] | None) -> list[dict[str, Any]]:
    raw = (prefs or {}).get("instruction_sets")
    if not isinstance(raw, list):
        return []
    return [enrich_instruction_set(s) for s in raw if isinstance(s, dict)]


def sticky_index(prefs: dict[str, Any] | None) -> int:
    sets = sets_from_prefs(prefs)
    if not sets:
        return 0
    try:
        idx = int((prefs or {}).get("instruction_set_index") or 0)
    except (TypeError, ValueError):
        idx = 0
    return max(0, min(idx, len(sets) - 1))


def sticky_set(prefs: dict[str, Any] | None) -> dict[str, Any] | None:
    sets = sets_from_prefs(prefs)
    if not sets:
        return None
    return sets[sticky_index(prefs)]


def indexable_sets(prefs: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Non-empty slabs (or any with when_hints) — decide menu candidates."""
    out: list[dict[str, Any]] = []
    for s in sets_from_prefs(prefs):
        custom = str(s.get("custom_instructions") or "").strip()
        hints = s.get("when_hints") or []
        if custom or hints:
            out.append(s)
    return out


def _option_label(s: dict[str, Any]) -> str:
    sid = str(s.get("id") or "?").strip() or "?"
    hints = s.get("when_hints") or []
    domains = s.get("domains") or []
    stats = normalize_stats(s.get("stats"))
    rubric = hints[0] if hints else (str(s.get("label") or "").strip() or "no when_hints")
    dom = ",".join(domains[:3]) if domains else "-"
    return (
        f"{sid} [ack={stats['ack']} uses={stats['uses']} domains={dom}] — {rubric}"
    )


def rank_sets_for_decide(sets: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Prefer ACK'd / applied sets when presenting the decide menu (stable ties)."""

    def key(s: dict[str, Any]) -> tuple[int, int, int, str]:
        st = normalize_stats(s.get("stats"))
        return (-st["ack"], -st["applied"], -st["uses"], str(s.get("id") or ""))

    return sorted(sets, key=key)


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


def _heuristic_overlap_pick(
    text: str, sets: list[dict[str, Any]]
) -> tuple[str | None, float]:
    """Offline fallback when decide is stub/unavailable: token overlap vs hints/domains/body."""
    toks = _tokens(text)
    if not toks or not sets:
        return None, 0.0
    best_id: str | None = None
    best = 0
    scores: list[int] = []
    for s in sets:
        blob = " ".join(
            [
                " ".join(s.get("when_hints") or []),
                " ".join(s.get("domains") or []),
                str(s.get("label") or ""),
                str(s.get("custom_instructions") or "")[:400],
            ]
        )
        sc = len(toks & _tokens(blob))
        scores.append(sc)
        if sc > best:
            best = sc
            best_id = str(s.get("id") or "") or None
    total = sum(scores)
    if best <= 0 or not best_id:
        return None, 0.0
    return best_id, best / total if total else 0.0


def decide_instruction_set(
    prefs: dict[str, Any],
    messages: list[dict] | None,
    *,
    decide_fn: Any = None,
) -> dict[str, Any]:
    """Pick a set id (or sticky). Never mutates prefs.

    Returns meta: sticky_id, chosen_id, confidence, provider, tier, notes, applied.
    """
    sets = indexable_sets(prefs)
    sticky = sticky_set(prefs)
    sticky_id = str((sticky or {}).get("id") or "") or None
    sticky_idx = sticky_index(prefs)
    notes: list[str] = []
    meta: dict[str, Any] = {
        "sticky_id": sticky_id,
        "sticky_index": sticky_idx,
        "chosen_id": sticky_id,
        "chosen_index": sticky_idx,
        "confidence": 0.0,
        "provider": None,
        "tier": "sticky",
        "applied": False,
        "notes": notes,
    }
    if sticky_id:
        notes.append(f"instruction_set_id={sticky_id} index={sticky_idx}")

    routing = bool(prefs.get("instruction_set_routing"))
    if not routing:
        return meta

    pick_mode = normalize_instruction_set_pick(prefs.get("instruction_set_pick"))
    shadow = prefs.get("instruction_set_shadow") is not False
    live = prefs.get("instruction_set_live") is True
    min_conf = _clamp_conf(prefs.get("instruction_set_min_confidence"), DEFAULT_MIN_CONF)
    text = last_user_text(messages)

    if pick_mode != "decide" or len(sets) < 2 or not text:
        if pick_mode != "decide":
            notes.append(f"instruction_set pick={pick_mode} (no decide)")
        elif len(sets) < 2:
            notes.append("instruction_set decide skipped: need ≥2 indexable sets")
        else:
            notes.append("instruction_set decide skipped: empty user text")
        return meta

    ranked = rank_sets_for_decide(sets)
    id_by_label = {_option_label(s): str(s.get("id") or "") for s in ranked}
    labels = list(id_by_label.keys())

    from vault.rotator.decide import decide as _decide

    fn = decide_fn if decide_fn is not None else _decide
    result: dict[str, Any] | None
    try:
        try:
            result = fn(text, labels, prefs=prefs)
        except TypeError:
            result = fn(text, labels)
    except Exception as exc:  # noqa: BLE001
        notes.append(f"instruction_set decide failed: {type(exc).__name__}")
        # Heuristic shadow pick still useful for logs.
        hid, hconf = _heuristic_overlap_pick(text, ranked)
        if hid:
            meta["chosen_id"] = hid
            meta["confidence"] = hconf
            meta["provider"] = "heuristic"
            meta["tier"] = "shadow"
            notes.append(
                f"instruction_set would_use={hid} sticky={sticky_id} "
                f"conf={hconf:.2f} tier=shadow reason=decide_fail_heuristic"
            )
        return meta

    if not isinstance(result, dict):
        notes.append("instruction_set decide: empty result")
        return meta

    choice = result.get("choice")
    conf = _clamp_conf(result.get("confidence"), 0.0)
    provider = str(result.get("provider") or "?")
    chosen_id = id_by_label.get(choice) if isinstance(choice, str) else None
    # If provider returned a raw id, accept it.
    if not chosen_id and isinstance(choice, str):
        ids = {str(s.get("id") or "") for s in ranked}
        if choice in ids:
            chosen_id = choice

    meta["confidence"] = conf
    meta["provider"] = provider

    if not chosen_id:
        notes.append("instruction_set decide: no usable choice")
        return meta

    meta["chosen_id"] = chosen_id
    for i, s in enumerate(sets_from_prefs(prefs)):
        if str(s.get("id") or "") == chosen_id:
            meta["chosen_index"] = i
            break

    usable = conf >= min_conf and provider != "stub"
    if not usable:
        notes.append(
            f"instruction_set would_use={chosen_id} sticky={sticky_id} "
            f"conf={conf:.2f} provider={provider} tier=ignored"
        )
        meta["tier"] = "ignored"
        meta["chosen_id"] = sticky_id
        meta["chosen_index"] = sticky_idx
        return meta

    if shadow or not live:
        notes.append(
            f"instruction_set would_use={chosen_id} sticky={sticky_id} "
            f"conf={conf:.2f} provider={provider} tier=shadow"
        )
        meta["tier"] = "shadow"

    if live and usable:
        meta["applied"] = True
        meta["tier"] = "live"
        notes.append(
            f"instruction_set applied={chosen_id} sticky={sticky_id} "
            f"conf={conf:.2f} provider={provider} tier=live"
        )
    elif not shadow and not live:
        notes.append(
            f"instruction_set decide={chosen_id} sticky={sticky_id} "
            f"conf={conf:.2f} (shadow+live off — sticky compose)"
        )

    return meta


def prefs_for_compose(
    prefs: dict[str, Any],
    meta: dict[str, Any],
) -> dict[str, Any]:
    """Copy prefs with active custom fields bound to chosen set when live-applied."""
    out = dict(prefs)
    if not meta.get("applied"):
        return out
    chosen_id = meta.get("chosen_id")
    if not chosen_id:
        return out
    for i, s in enumerate(sets_from_prefs(prefs)):
        if str(s.get("id") or "") != chosen_id:
            continue
        out["custom_instructions"] = str(s.get("custom_instructions") or "")
        out["system_prompt_override"] = s.get("system_prompt_override")
        out["instruction_set_index"] = i
        break
    return out


def apply_instruction_set_routing(
    prefs: dict[str, Any],
    messages: list[dict] | None,
    failover_log: list[str],
    *,
    decide_fn: Any = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Decide (+ optional live bind). Appends notes to failover_log. Returns (compose_prefs, meta)."""
    meta = decide_instruction_set(prefs, messages, decide_fn=decide_fn)
    for note in meta.get("notes") or []:
        if isinstance(note, str) and note:
            failover_log.append(note)
    # Always surface sticky id when routing is off but sets exist (index phase).
    if not prefs.get("instruction_set_routing"):
        sticky = sticky_set(prefs)
        if sticky and not any(
            isinstance(n, str) and n.startswith("instruction_set_id=")
            for n in (meta.get("notes") or [])
        ):
            sid = str(sticky.get("id") or "")
            if sid:
                line = f"instruction_set_id={sid} index={sticky_index(prefs)}"
                failover_log.append(line)
                meta.setdefault("notes", []).append(line)
                meta["sticky_id"] = sid
                meta["chosen_id"] = sid
    compose = prefs_for_compose(prefs, meta)
    return compose, meta


def bump_stats(
    prefs: dict[str, Any],
    set_id: str,
    *,
    uses: int = 0,
    applied: int = 0,
    ack: int = 0,
    reject: int = 0,
) -> dict[str, Any]:
    """Return a prefs patch that increments stats for ``set_id`` (no disk write)."""
    sets = sets_from_prefs(prefs)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    found = False
    out_sets: list[dict[str, Any]] = []
    for s in sets:
        row = dict(s)
        if str(row.get("id") or "") == set_id:
            st = normalize_stats(row.get("stats"))
            st["uses"] += max(0, uses)
            st["applied"] += max(0, applied)
            st["ack"] += max(0, ack)
            st["reject"] += max(0, reject)
            if uses or applied or ack:
                st["last_chosen_at"] = now
            row["stats"] = st
            found = True
        out_sets.append(row)
    if not found:
        return {}
    return {"instruction_sets": out_sets}


def suggest_improvements(
    prefs: dict[str, Any],
    meta: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Deterministic suggest payload for confirm-chip (no LLM). None if nothing useful."""
    sid = (meta or {}).get("chosen_id") or (meta or {}).get("sticky_id")
    if not sid:
        sticky = sticky_set(prefs)
        sid = str((sticky or {}).get("id") or "") or None
    if not sid:
        return None
    target: dict[str, Any] | None = None
    for s in sets_from_prefs(prefs):
        if str(s.get("id") or "") == sid:
            target = s
            break
    if not target:
        return None

    custom = str(target.get("custom_instructions") or "").strip()
    hints = list(target.get("when_hints") or [])
    domains = list(target.get("domains") or [])

    # Prefer adding when_hints when missing.
    if custom and not hints:
        first = ""
        for line in custom.splitlines():
            line = line.strip().lstrip("-*# ").strip()
            if len(line) >= 12:
                first = line[:_HINT_LEN]
                break
        if first:
            return {
                "set_id": sid,
                "kind": "when_hints",
                "summary": "Add when_hints so JEV can rate this set",
                "chip_label": "Apply when_hints",
                "patch": {"when_hints": [first]},
            }

    if len(custom) > 6000:
        trimmed = custom[:5500].rstrip() + "\n\n# (trimmed for decide clarity — review)"
        return {
            "set_id": sid,
            "kind": "trim",
            "summary": "Custom instructions are long; trim noise for cleaner decide",
            "chip_label": "Apply trimmed instructions",
            "patch": {"custom_instructions": trimmed},
        }

    # Domain tag from label/id tokens when empty.
    if not domains:
        blob = f"{target.get('label') or ''} {sid}"
        guessed = [t for t in _tokens(blob) if len(t) >= 3][:3]
        if guessed:
            return {
                "set_id": sid,
                "kind": "domains",
                "summary": "Tag domains for rank/decide shortlist",
                "chip_label": "Apply domain tags",
                "patch": {"domains": guessed},
            }

    return None


def apply_suggest_ack(
    prefs: dict[str, Any],
    *,
    set_id: str,
    patch: dict[str, Any] | None,
    reject: bool = False,
) -> dict[str, Any]:
    """Merge confirm-chip patch into the named set. Returns prefs patch for set_prefs.

    Only adds/replaces when_hints, domains, custom_instructions — never clears
    prompt_core / override unless explicitly patched. Reject bumps reject stats only.
    """
    sid = (set_id or "").strip()
    if not sid:
        raise ValueError("set_id required")

    if reject:
        bumped = bump_stats(prefs, sid, reject=1)
        if not bumped:
            raise ValueError(f"unknown set_id: {sid}")
        return bumped

    if not isinstance(patch, dict) or not patch:
        raise ValueError("patch required unless reject")

    sets = sets_from_prefs(prefs)
    out_sets: list[dict[str, Any]] = []
    found = False
    for s in sets:
        row = dict(s)
        if str(row.get("id") or "") != sid:
            out_sets.append(row)
            continue
        found = True
        if "when_hints" in patch:
            # Merge unique hints (add, never wipe unspecified).
            merged = list(row.get("when_hints") or [])
            for h in normalize_when_hints(patch.get("when_hints")):
                if h not in merged:
                    merged.append(h)
            row["when_hints"] = merged[:_MAX_HINTS]
        if "domains" in patch:
            merged_d = list(row.get("domains") or [])
            for d in normalize_domains(patch.get("domains")):
                if d not in merged_d:
                    merged_d.append(d)
            row["domains"] = merged_d[:_MAX_DOMAINS]
        if "custom_instructions" in patch:
            raw = patch.get("custom_instructions")
            if raw is not None:
                row["custom_instructions"] = str(raw)[:8000]
        st = normalize_stats(row.get("stats"))
        st["ack"] += 1
        st["last_chosen_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        row["stats"] = st
        out_sets.append(row)

    if not found:
        raise ValueError(f"unknown set_id: {sid}")

    patch_out: dict[str, Any] = {"instruction_sets": out_sets}
    # Keep active fields coherent if the ACK'd set is the sticky page.
    sticky = sticky_set(prefs)
    if sticky and str(sticky.get("id") or "") == sid:
        for s in out_sets:
            if str(s.get("id") or "") == sid:
                patch_out["custom_instructions"] = str(s.get("custom_instructions") or "")
                break
    return patch_out


def public_meta(meta: dict[str, Any] | None) -> dict[str, Any] | None:
    """Strip internal notes for ask() payload."""
    if not isinstance(meta, dict):
        return None
    return {
        "sticky_id": meta.get("sticky_id"),
        "sticky_index": meta.get("sticky_index"),
        "chosen_id": meta.get("chosen_id"),
        "chosen_index": meta.get("chosen_index"),
        "confidence": meta.get("confidence"),
        "provider": meta.get("provider"),
        "tier": meta.get("tier"),
        "applied": bool(meta.get("applied")),
    }
