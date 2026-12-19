"""Rotator health ledger: what actually answers, ranked, cooled down, and rate-limited (Phase 9).

Passive learning: every ask outcome (``record_outcome``) lands in ``hop_health`` in the rotator
index db. Auto routing then orders candidates fresh-and-fast first, keeps dead ones at the bottom,
and skips the ones that are cooling down (``rank_candidates``). Nothing here sends a request.

Rows are keyed ``(provider, model_id)``; ``model_id == ''`` is the *provider-level* row (a dead key,
an exhausted plan, a rate limit or an outage hits every model of the provider) and a real model id is
the *model-level* row (per-model stats, and the only place ``model_not_found`` cools down).

Error classes -> cooldown:
  auth / no_credit        6 h        (provider)
  model_not_found         24 h       (that model only)
  rate_limit              2 min      (provider)
  server / timeout        2 min, doubling per consecutive failure up to 30 min (provider)
  empty / other           no cooldown, still counted as a failure
A success clears the cooldown and the failure streak.

Thread-safety: ledger writes are short sqlite transactions under the index write lock; the lock is
never held across a network call. ``ProviderGate`` (the per-provider concurrency limit) is separate
and only ever held around the call itself.
"""

from __future__ import annotations

import math
import re
import sqlite3
import threading
import time
from contextlib import closing
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterable

from vault.rotator import index_store

FRESH_HOURS = 24.0
HOUR = timedelta(hours=1)
MINUTE = timedelta(minutes=1)

COOLDOWN_AUTH = 6 * HOUR
COOLDOWN_MODEL_NOT_FOUND = 24 * HOUR
COOLDOWN_RATE_LIMIT = 2 * MINUTE
COOLDOWN_SERVER_BASE = 2 * MINUTE
COOLDOWN_SERVER_MAX = 30 * MINUTE

_MODEL_ONLY = frozenset({"model_not_found", "empty", "other"})  # with a known model these never touch the provider row
ERROR_CLASSES = ("auth", "no_credit", "model_not_found", "rate_limit", "server", "timeout", "empty", "other")

_EMA_ALPHA = 0.3
_QUOTA_RE = re.compile(r"quota|credit|billing|insufficient|balance|payment|exceeded your current|out of (?:funds|credits)", re.I)
_MODEL_RE = re.compile(r"model|not found|does not exist|unknown|invalid", re.I)
_EMPTY_RE = re.compile(r"empty (?:content|choices)|missing message\.content|no content", re.I)
_TIMEOUT_RE = re.compile(r"timed? ?out|timeout", re.I)

_SCHEMA_LOCK = threading.Lock()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None


def _parse(raw: Any) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(str(raw))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


# ---- classification ---------------------------------------------------------------------------


def _status_and_text(exc: BaseException | None, status: int | None, text: str | None) -> tuple[int | None, str]:
    code = status
    body = text or ""
    if exc is not None:
        resp = getattr(exc, "response", None)
        if code is None:
            code = getattr(resp, "status_code", None) or getattr(exc, "status_code", None)
        if resp is not None and not body:
            try:
                body = str(getattr(resp, "text", "") or "")[:400]
            except Exception:  # noqa: BLE001 - a streaming/closed response must not break classification
                body = ""
        body = f"{body} {type(exc).__name__}: {exc}"
    try:
        code = int(code) if code is not None else None
    except (TypeError, ValueError):
        code = None
    return code, body[:600]


def classify_error(exc: BaseException | None = None, *, status: int | None = None, text: str | None = None) -> str:
    """Error class of a failed ask: auth | no_credit | model_not_found | rate_limit | server | timeout | empty | other."""
    code, body = _status_and_text(exc, status, text)
    name = type(exc).__name__ if exc is not None else ""
    if code == 402:
        return "no_credit"
    if code in (401, 403):
        return "auth"
    if code in (429, 400, 403) and _QUOTA_RE.search(body):
        return "no_credit"
    if code == 429:
        return "rate_limit"
    if code in (404, 422):
        return "model_not_found"
    if code == 400 and _MODEL_RE.search(body):
        return "model_not_found"
    if code is not None and code >= 500:
        return "server"
    if "Timeout" in name or (code is None and _TIMEOUT_RE.search(body)):
        return "timeout"
    if _EMPTY_RE.search(body):
        return "empty"
    if code is None and exc is not None and any(k in name for k in ("Connect", "Network", "Protocol", "Read", "Remote", "OSError", "Gaierror")):
        return "server"  # DNS / refused / reset: transient from our side
    return "other"


def cooldown_for(error_class: str, consecutive_fails: int) -> timedelta | None:
    if error_class in ("auth", "no_credit"):
        return COOLDOWN_AUTH
    if error_class == "model_not_found":
        return COOLDOWN_MODEL_NOT_FOUND
    if error_class == "rate_limit":
        return COOLDOWN_RATE_LIMIT
    if error_class in ("server", "timeout"):
        step = COOLDOWN_SERVER_BASE * (2 ** max(0, consecutive_fails - 1))
        return min(step, COOLDOWN_SERVER_MAX)
    return None


# ---- storage ----------------------------------------------------------------------------------


def _open() -> sqlite3.Connection:
    return index_store._connect()  # also creates/upgrades the schema (hop_health lives in index_store)


def record_outcome(
    provider: str,
    model_id: str | None,
    *,
    ok: bool,
    latency_ms: float | None = None,
    error_class: str | None = None,
    rate_limited: int = 0,
    now: datetime | None = None,
) -> None:
    """Write one ask outcome. Never raises (a ledger failure must not fail the ask)."""
    prov = (provider or "").strip()
    if not prov:
        return
    now = now or _now()
    mid = (model_id or "").strip()
    cls = error_class if error_class in ERROR_CLASSES else ("other" if not ok else None)
    try:
        with index_store._INDEX_LOCK:
            with closing(_open()) as conn:
                targets = [""]
                if mid:
                    targets.append(mid)
                for target in targets:
                    if not ok and target == "" and mid and cls in _MODEL_ONLY:
                        continue  # a wrong model name / one empty reply says nothing about the provider
                    _apply(conn, prov, target, ok=ok, latency_ms=latency_ms, cls=cls, rate_limited=rate_limited, now=now)
                conn.commit()
    except Exception:  # noqa: BLE001
        return


def _apply(conn, prov, mid, *, ok, latency_ms, cls, rate_limited, now) -> None:
    row = conn.execute("SELECT * FROM hop_health WHERE provider=? AND model_id=?", (prov, mid)).fetchone()
    cur = dict(row) if row else {
        "last_ok_at": None, "last_fail_at": None, "last_error_class": None, "consecutive_fails": 0,
        "ok_count": 0, "fail_count": 0, "ema_latency_ms": None, "cooldown_until": None,
        "learned_concurrency": None, "rate_limit_hits": 0, "ok_streak": 0,
    }
    if ok:
        cur["last_ok_at"] = _iso(now)
        cur["ok_count"] += 1
        cur["consecutive_fails"] = 0
        cur["cooldown_until"] = None
        cur["ok_streak"] += 1
        if latency_ms is not None:
            prev = cur["ema_latency_ms"]
            cur["ema_latency_ms"] = float(latency_ms) if prev is None else _EMA_ALPHA * float(latency_ms) + (1 - _EMA_ALPHA) * float(prev)
    else:
        cur["last_fail_at"] = _iso(now)
        cur["last_error_class"] = cls
        cur["fail_count"] += 1
        cur["consecutive_fails"] += 1
        cur["ok_streak"] = 0
        wait = cooldown_for(cls or "other", cur["consecutive_fails"])
        if wait is not None:
            until = now + wait
            old = _parse(cur["cooldown_until"])
            cur["cooldown_until"] = _iso(max(until, old) if old and old > now else until)
    cur["rate_limit_hits"] += max(0, int(rate_limited))
    conn.execute(
        "INSERT OR REPLACE INTO hop_health (provider, model_id, last_ok_at, last_fail_at, last_error_class, "
        "consecutive_fails, ok_count, fail_count, ema_latency_ms, cooldown_until, learned_concurrency, "
        "rate_limit_hits, ok_streak) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            prov, mid, cur["last_ok_at"], cur["last_fail_at"], cur["last_error_class"], cur["consecutive_fails"],
            cur["ok_count"], cur["fail_count"], cur["ema_latency_ms"], cur["cooldown_until"],
            cur["learned_concurrency"], cur["rate_limit_hits"], cur["ok_streak"],
        ),
    )


def snapshot() -> dict[tuple[str, str], dict[str, Any]]:
    """Every ledger row keyed ``(provider, model_id)`` (provider-level rows use model_id '')."""
    try:
        with closing(_open()) as conn:
            rows = conn.execute("SELECT * FROM hop_health").fetchall()
    except Exception:  # noqa: BLE001 - the ledger is advisory: an unreadable db means "no data", never a failed ask
        return {}
    return {(r["provider"], r["model_id"]): dict(r) for r in rows}


def clear_cooldown(provider: str, model_id: str | None = None) -> None:
    """Manual reset (a rotated key): forget the cooldown + failure streak of a provider (and model)."""
    try:
        with index_store._INDEX_LOCK:
            with closing(_open()) as conn:
                if model_id:
                    conn.execute(
                        "UPDATE hop_health SET cooldown_until=NULL, consecutive_fails=0 WHERE provider=? AND model_id=?",
                        (provider, model_id),
                    )
                else:
                    conn.execute(
                        "UPDATE hop_health SET cooldown_until=NULL, consecutive_fails=0 WHERE provider=?", (provider,)
                    )
                conn.commit()
    except Exception:  # noqa: BLE001
        pass


# ---- state of one route -----------------------------------------------------------------------


def cooling(row: dict[str, Any] | None, now: datetime) -> datetime | None:
    until = _parse((row or {}).get("cooldown_until"))
    return until if until and until > now else None


def route_cooldown(snap: dict, provider: str, model_id: str | None, now: datetime) -> tuple[datetime, str] | None:
    """(until, error_class) when the provider (or this model) is cooling down, else None."""
    keys = [(provider, "")]
    if (model_id or "").strip():
        keys.append((provider, (model_id or "").strip()))
    for key in keys:
        row = snap.get(key)
        until = cooling(row, now)
        if until:
            return until, str((row or {}).get("last_error_class") or "other")
    return None


def _fresh(row: dict[str, Any] | None, now: datetime) -> bool:
    ok = _parse((row or {}).get("last_ok_at"))
    return bool(ok and now - ok <= timedelta(hours=FRESH_HOURS))


def route_bucket(snap: dict, provider: str, model_id: str | None, now: datetime) -> int:
    """0 healthy · 1 unknown / stale · 2 failing but not cooling · 3 cooling (skipped)."""
    if route_cooldown(snap, provider, model_id, now):
        return 3
    prow = snap.get((provider, ""))
    mrow = snap.get((provider, (model_id or "").strip())) if model_id else None
    for row in (mrow, prow):
        if row and int(row.get("consecutive_fails") or 0) > 0:
            return 2
    if _fresh(prow, now) or _fresh(mrow, now):
        return 0
    return 1


def score(snap: dict, provider: str, model_id: str | None, now: datetime) -> tuple[float, float]:
    """(score, ema latency ms): success rate x recency; higher score first, then lower latency."""
    row = snap.get((provider, (model_id or "").strip())) if model_id else None
    row = row or snap.get((provider, ""))
    if not row:
        return 0.0, math.inf
    ok, bad = int(row.get("ok_count") or 0), int(row.get("fail_count") or 0)
    rate = (ok + 1) / (ok + bad + 2)  # Laplace: one lucky call does not beat a long record
    last = _parse(row.get("last_ok_at"))
    age_h = (now - last).total_seconds() / 3600 if last else FRESH_HOURS * 4
    recency = 0.5 ** (age_h / 12.0)
    lat = row.get("ema_latency_ms")
    return rate * recency, float(lat) if lat is not None else math.inf


# ---- Models-tab view of one row ---------------------------------------------------------------

HEALTH_ORDER = {"ok": 0, "untested": 1, "bad": 2}


def row_health(snap: dict, row: dict[str, Any], now: datetime) -> dict[str, Any]:
    """Chat-based status of one model row (see ``list_model_rows``) + the facts behind it."""
    prov, mid = str(row.get("provider") or ""), str(row.get("model_id") or "")
    prow, mrow = snap.get((prov, "")), snap.get((prov, mid))
    cool = route_cooldown(snap, prov, mid, now)
    best = mrow if (mrow and mrow.get("last_ok_at")) else prow
    status, reason = "untested", "not chat-tested yet"
    if cool:
        status, reason = "bad", f"cooling down until {cool[0].astimezone().strftime('%H:%M')} ({cool[1]})"
    elif mrow and int(mrow.get("consecutive_fails") or 0) > 0:
        status, reason = "bad", f"last ask failed ({mrow.get('last_error_class') or 'error'})"
    elif prow and int(prow.get("consecutive_fails") or 0) > 0:
        status, reason = "bad", f"provider failing ({prow.get('last_error_class') or 'error'})"
    elif _fresh(mrow, now):
        status, reason = "ok", "answered within 24 h"
    elif _fresh(prow, now):
        status, reason = "untested", "provider answers; this model not tested"
    if status != "ok" and not _fresh(prow, now) and row.get("models_endpoint_ok") == 0:
        status, reason = "bad", "provider /models failed"
    if row.get("exhausted"):
        status, reason = "bad", "provider exhausted"
    if row.get("stale"):
        status, reason = "bad", "stale catalog row"
    if not _chat_like(mid):
        status, reason = "bad", "non-chat model"
    return {
        "health_status": status,
        "health_reason": reason,
        "last_ok_at": (best or {}).get("last_ok_at"),
        "ema_latency_ms": (best or {}).get("ema_latency_ms"),
        "last_error_class": (prow or {}).get("last_error_class") if (prow or {}).get("consecutive_fails") else None,
        "cooldown_until": _iso(cool[0]) if cool else None,
    }


# ---- model choice -----------------------------------------------------------------------------

_NON_CHAT = ("prompt-guard", "promptguard", "safeguard", "-guard-", "whisper", "orpheus", "tts", "text-to-speech",
             "speech-to-text", "asr", "embed", "rerank", "moderation")


def _chat_like(model_id: str) -> bool:
    mid = model_id.lower()
    return not any(h in mid for h in _NON_CHAT)


# Clearly image-generation ids: kept in the catalog, but never chosen for a text hop while anything else exists.
_IMAGE_GEN = ("image-generation", "imagen")


def _image_gen(model_id: str) -> bool:
    mid = model_id.lower()
    if any(h in mid for h in _IMAGE_GEN):
        return True
    if "nano-banana" in mid:
        return True
    # *-image and *-image-preview (not *-image-captioner)
    return mid.endswith("-image") or mid.endswith("-image-preview")


# GUI / computer-use agents: chat-capable transport but unsuitable for text RP / craft.
_GUI_AGENT = ("ui-tars", "ui_tars", "computer-use", "computer_use")


def _gui_agent(model_id: str) -> bool:
    mid = model_id.lower()
    return any(h in mid for h in _GUI_AGENT)


def _skip_auto_text_model(model_id: str) -> bool:
    """True when Auto should pass over this id for text chat (image-gen or GUI-agent)."""
    return _image_gen(model_id) or _gui_agent(model_id)


def skip_image_models(prefs: dict[str, Any] | None = None) -> bool:
    """Pref ``auto_skip_image_models`` (default True). With no prefs given, the stored ones are read."""
    try:
        if prefs is None:
            from vault.rotator.prefs import get_prefs

            prefs = get_prefs()
        return bool(prefs.get("auto_skip_image_models", True))
    except Exception:  # noqa: BLE001 - a preference must never break routing
        return True


def auto_excluded_providers(prefs: dict[str, Any] | None = None) -> frozenset[str]:
    """Pref ``auto_exclude_providers`` as lower-case keys. With no prefs given, the stored ones are read."""
    try:
        if prefs is None:
            from vault.rotator.prefs import get_prefs

            prefs = get_prefs()
        return frozenset(str(n).strip().lower() for n in (prefs.get("auto_exclude_providers") or []) if str(n).strip())
    except Exception:  # noqa: BLE001
        return frozenset()


def best_model(
    provider: str,
    snap: dict,
    now: datetime,
    *,
    index_rows: Iterable[dict[str, Any]] | None = None,
    favorites: dict[str, list[str]] | None = None,
    skip_image: bool | None = None,
) -> str | None:
    """The model to use for a non-pinned provider: its last-OK chat model, else a favourite, else the
    first fresh chat-looking model in the index, else None (the provider's own default). With ``skip_image``
    (default: the ``auto_skip_image_models`` pref, True) image-generation ids are passed over while any other
    candidate exists; an image-only pool resolves as it always did."""
    ok_models = [
        (mid, _parse(r.get("last_ok_at")))
        for (prov, mid), r in snap.items()
        if prov == provider and mid and r.get("last_ok_at") and not cooling(r, now)
    ]
    ok_models = [(m, t) for m, t in ok_models if t is not None]
    rows = [
        r for r in (index_rows if index_rows is not None else _index_rows(provider))
        if r.get("provider") == provider and not r.get("stale")
    ]
    usable = [
        str(r["model_id"]) for r in rows
        if r.get("model_id") and _chat_like(str(r["model_id"])) and not cooling(snap.get((provider, str(r["model_id"]))), now)
    ]
    favs = (favorites or {}).get(provider, [])

    def choose(ok: list[tuple[str, datetime]], pool: list[str]) -> str | None:
        if ok:
            return max(ok, key=lambda p: p[1])[0]
        for fav in favs:
            if fav in pool:
                return fav
        return pool[0] if pool else None

    if skip_image is None:
        skip_image = skip_image_models()
    if not skip_image:
        return choose(ok_models, usable)
    return (
        choose(
            [p for p in ok_models if not _skip_auto_text_model(p[0])],
            [m for m in usable if not _skip_auto_text_model(m)],
        )
        or choose(ok_models, usable)
    )


def _index_rows(provider: str) -> list[dict[str, Any]]:
    try:
        with closing(_open()) as conn:
            rows = conn.execute(
                "SELECT provider, model_id, stale FROM models WHERE provider=? ORDER BY model_id", (provider,)
            ).fetchall()
    except Exception:  # noqa: BLE001
        return []
    return [dict(r) for r in rows]


# ---- ranking ----------------------------------------------------------------------------------

_LEADER_LOCK = threading.Lock()
_LEADER: tuple[str, str] | None = None


def current_leader() -> tuple[str, str] | None:
    with _LEADER_LOCK:
        return _LEADER


def rank_candidates(
    pairs: list[tuple[dict[str, Any], str | None]],
    *,
    sticky_provider: str | None,
    snap: dict | None = None,
    now: datetime | None = None,
    favorites: dict[str, list[str]] | None = None,
    auto_sticky: bool = False,
    pick_model: Callable[[str], str | None] | None = None,
    skip_image: bool | None = None,
    combo_scoring: bool = False,
    combo_shadow: bool = False,
    auto_variant: str | None = None,
    out_meta: dict[str, Any] | None = None,
) -> tuple[list[tuple[dict[str, Any], str | None]], list[dict[str, Any]]]:
    """Order auto candidates and split off the cooling ones.

    ``pairs`` = ``(hop, model)`` in the Rotator's own order (sticky first). Returns
    ``(ordered, skipped)``. The pinned provider always stays first and is always tried (an explicit
    pin wins). Everything else sorts healthy -> unknown -> failing-but-not-cooling; within each
    bucket, by score then latency (so a proven flaky hop still beats never-OK free stubs that
    route_hint may have put first). Cooling providers/models are dropped into ``skipped`` with
    their class and expiry. A non-pinned provider gets its best chat model instead of ``None``.

    When ``combo_shadow`` is on, combo ranking is computed and written to ``out_meta`` while health
    order is still used (unless ``combo_scoring`` is also on).
    """
    global _LEADER
    now = now or _now()
    snap = snapshot() if snap is None else snap
    sp = (sticky_provider or "").strip().lower()
    if skip_image is None:
        skip_image = skip_image_models()

    def prov_of(hop: dict[str, Any]) -> str:
        return str(hop.get("provider") or hop.get("key_name") or "").strip()

    head: list[tuple[dict[str, Any], str | None]] = []
    rest: list[tuple[int, dict[str, Any], str | None]] = []
    skipped: list[dict[str, Any]] = []
    for idx, (hop, model) in enumerate(pairs):
        prov = prov_of(hop)
        if sp and idx == 0 and prov.lower() == sp:
            head.append((hop, model))
            continue
        chosen = model
        if chosen is None:
            chosen = pick_model(prov) if pick_model else best_model(prov, snap, now, favorites=favorites, skip_image=skip_image)
        cool = route_cooldown(snap, prov, chosen, now)
        if cool:
            alt = None
            if chosen and not cooling(snap.get((prov, "")), now):  # only the model is cooling: try another one
                alt = _other_model(prov, chosen, snap, now, skip_image=skip_image)
            if alt is None:
                skipped.append({"provider": prov, "model_id": chosen, "error_class": cool[1], "until": _iso(cool[0])})
                continue
            chosen = alt
        rest.append((idx, hop, chosen))

    def key(item: tuple[int, dict[str, Any], str | None]) -> tuple:
        idx, hop, model = item
        prov = prov_of(hop)
        bucket = route_bucket(snap, prov, model, now)
        sc, lat = score(snap, prov, model, now)
        # Score inside every usable bucket. Ignoring score in failing/unknown used to leave
        # route_hint's "local first" order intact, so max_auto_hops burned on dead free stubs
        # while featherless/mistral (fresh OK, one flaky fail → bucket 2) never got a turn.
        return (bucket, -sc, lat, idx)

    rest.sort(key=key)
    health_order = [{"provider": prov_of(h), "model_id": m} for _i, h, m in rest]

    if combo_scoring or combo_shadow:
        try:
            from vault.rotator import combo_score as _combo

            combo_rest, score_rows = _combo.order_pairs(
                list(rest),
                snap=snap,
                now=now,
                variant=auto_variant,
                route_bucket_fn=route_bucket,
                prov_of=prov_of,
            )
            if out_meta is not None:
                out_meta["health_order"] = health_order
                out_meta["combo_shadow"] = score_rows
                out_meta["variant"] = (auto_variant or "") or "balanced"
                out_meta["combo_live"] = bool(combo_scoring)
            if combo_scoring:
                rest = combo_rest
        except Exception:  # noqa: BLE001 - combo is advisory; never break Auto
            if out_meta is not None:
                out_meta["combo_error"] = "combo_score_failed"

    if auto_sticky and rest:
        healthy = [r for r in rest if route_bucket(snap, prov_of(r[1]), r[2], now) == 0]
        with _LEADER_LOCK:
            lead = _LEADER
        keep = next((r for r in healthy if lead and (prov_of(r[1]), r[2] or "") == lead), None)
        if keep is not None and rest[0] is not keep:
            rest.remove(keep)
            rest.insert(0, keep)  # hysteresis: the learned leader stays first while it stays healthy
        top = rest[0]
        if route_bucket(snap, prov_of(top[1]), top[2], now) == 0:
            with _LEADER_LOCK:
                _LEADER = (prov_of(top[1]), top[2] or "")
    return head + [(h, m) for _i, h, m in rest], skipped


def _other_model(prov, bad, snap, now, skip_image: bool = True) -> str | None:
    rows = [r for r in _index_rows(prov) if not r.get("stale")]
    others = [
        str(r["model_id"]) for r in rows
        if str(r["model_id"]) != bad and _chat_like(str(r["model_id"])) and not cooling(snap.get((prov, str(r["model_id"]))), now)
    ]
    if not skip_image:
        return others[0] if others else None
    return next((m for m in others if not _skip_auto_text_model(m)), others[0] if others else None)


# ---- council preflight (9e) ------------------------------------------------------------------


def preflight(
    experts: list[dict[str, Any]],
    hops: list[dict[str, Any]],
    *,
    strict: bool = False,
    snap: dict | None = None,
    now: datetime | None = None,
    min_failing: int = 2,
    exclude: Iterable[str] | None = None,
) -> tuple[dict[str, dict[str, Any]], dict[str, Any], str | None]:
    """Before a Desk tick, check each role's route against the ledger.

    Returns ``(overrides, fallback, abort_reason)``. ``overrides`` maps a role to the
    ``{provider, model_id}`` it should use instead of its fixed route (never persisted); ``fallback``
    records each swap for ``meta.route.fallback``; ``abort_reason`` is set when no keyed provider is
    usable at all ("no healthy provider") or a *strict* lane's pinned route is cooling. A fixed route
    counts as bad when its provider/model is cooling down, or its provider has ``min_failing`` failures
    in a row. Auto roles need no override: the Rotator already ranks them. Unknown (never tried)
    providers are fine. With no keyed hops known, nothing is judged (the asks will say what is wrong).
    """
    now = now or _now()
    snap = snapshot() if snap is None else snap
    keyed = [hp for hp in hops if hp.get("has_key", True) is not False]
    if not keyed:
        return {}, {}, None
    names = [str(hp.get("provider") or hp.get("key_name") or "").strip() for hp in keyed]
    if all(route_bucket(snap, n, None, now) == 3 for n in names if n):
        return {}, {}, "no healthy provider: every keyed provider is cooling down"
    # a failing pin is swapped for the best OTHER provider, which is an auto pick: never an excluded one
    banned = auto_excluded_providers() if exclude is None else frozenset(str(n).strip().lower() for n in exclude)
    pool = [hp for hp in keyed if str(hp.get("provider") or hp.get("key_name") or "").strip().lower() not in banned]
    ranked, _skipped = rank_candidates([(hp, None) for hp in pool], sticky_provider=None, snap=snap, now=now)
    overrides: dict[str, dict[str, Any]] = {}
    fallback: dict[str, Any] = {}
    for ex in experts:
        if str(ex.get("route_mode") or "auto") != "fixed" or not ex.get("provider"):
            continue
        prov, model = str(ex["provider"]), (str(ex.get("model_id") or "").strip() or None)
        cool = route_cooldown(snap, prov, model, now)
        streak = max(
            int((snap.get((prov, "")) or {}).get("consecutive_fails") or 0),
            int((snap.get((prov, model or "")) or {}).get("consecutive_fails") or 0) if model else 0,
        )
        if not cool and streak < min_failing:
            continue
        reason = f"cooling down ({cool[1]})" if cool else f"{streak} failures in a row"
        role = str(ex.get("role") or "")
        if strict:
            return {}, {}, f"strict lane: {role} is pinned to {prov}/{model or '?'} which is {reason}"
        best = next(((hp, m) for hp, m in ranked if str(hp.get("provider") or "").strip().lower() != prov.lower()), None)
        if best is None:
            return {}, {}, f"no healthy provider: {prov} is {reason} and nothing else is usable"
        hop, m = best
        to_prov = str(hop.get("provider") or "").strip()
        overrides[role] = {"provider": to_prov, "model_id": m}
        fallback[role] = {"from": f"{prov}/{model or '?'}", "to": f"{to_prov}/{m or '?'}", "reason": reason}
    return overrides, fallback, None


# ---- per-provider concurrency (9h) ------------------------------------------------------------


class ProviderGate:
    """Adjustable per-provider concurrency limit. ``acquire`` waits for a free slot (bounded wait,
    then proceeds so a stuck holder can never wedge the Rotator); ``release`` always pairs with it."""

    MAX_WAIT_SEC = 300.0

    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._active: dict[str, int] = {}

    def acquire(self, provider: str, limit: int, *, sleep_poll: float = 0.5) -> bool:
        key = provider.strip().lower()
        if limit <= 0:
            return False  # unlimited: no slot taken, nothing to release
        deadline = time.monotonic() + self.MAX_WAIT_SEC
        with self._cond:
            while self._active.get(key, 0) >= limit:
                left = deadline - time.monotonic()
                if left <= 0:
                    break
                self._cond.wait(min(sleep_poll, left))
            self._active[key] = self._active.get(key, 0) + 1
        return True

    def release(self, provider: str) -> None:
        key = provider.strip().lower()
        with self._cond:
            n = self._active.get(key, 0) - 1
            if n > 0:
                self._active[key] = n
            else:
                self._active.pop(key, None)
            self._cond.notify_all()

    def active(self, provider: str) -> int:
        with self._cond:
            return self._active.get(provider.strip().lower(), 0)


GATE = ProviderGate()


def concurrency_limit(provider: str, prefs: dict[str, Any], snap: dict | None = None) -> int:
    """Effective slots: the per-provider override, else the default, lowered (never raised) by what
    repeated 429s taught us. 0 = unlimited (only when the operator sets it)."""
    per = prefs.get("provider_concurrency") or {}
    base = None
    for k, v in per.items() if isinstance(per, dict) else []:
        if str(k).strip().lower() == provider.strip().lower():
            base = v
            break
    try:
        limit = int(base if base is not None else prefs.get("provider_max_concurrency", 2))
    except (TypeError, ValueError):
        limit = 2
    if limit <= 0:
        return 0
    snap = snapshot() if snap is None else snap
    learned = (snap.get((provider, "")) or {}).get("learned_concurrency")
    if learned:
        limit = max(1, min(limit, int(learned)))
    return limit


def note_rate_limit(provider: str, *, base_limit: int, repeated: bool, now: datetime | None = None) -> int | None:
    """Persist a 429 on this provider. ``repeated`` (the retry also got 429) lowers the learned
    concurrency by one (floor 1). Returns the new learned value when it changed."""
    try:
        with index_store._INDEX_LOCK:
            with closing(_open()) as conn:
                row = conn.execute(
                    "SELECT learned_concurrency FROM hop_health WHERE provider=? AND model_id=''", (provider,)
                ).fetchone()
                cur = int(row["learned_concurrency"]) if row and row["learned_concurrency"] else None
                new = None
                if repeated:
                    start = cur or max(1, base_limit)
                    new = max(1, start - 1)
                    if new == cur:
                        new = None
                if row is None:
                    conn.execute("INSERT INTO hop_health (provider, model_id) VALUES (?, '')", (provider,))
                if new is not None:
                    conn.execute("UPDATE hop_health SET learned_concurrency=? WHERE provider=? AND model_id=''", (new, provider))
                conn.commit()
                return new
    except Exception:  # noqa: BLE001
        return None


def note_recovery(provider: str, *, base_limit: int, streak_needed: int = 10) -> None:
    """After a long clean streak on a provider that was throttled, give one slot back."""
    try:
        with index_store._INDEX_LOCK:
            with closing(_open()) as conn:
                row = conn.execute(
                    "SELECT learned_concurrency, ok_streak FROM hop_health WHERE provider=? AND model_id=''", (provider,)
                ).fetchone()
                if not row or not row["learned_concurrency"] or int(row["ok_streak"] or 0) < streak_needed:
                    return
                new = int(row["learned_concurrency"]) + 1
                conn.execute(
                    "UPDATE hop_health SET learned_concurrency=?, ok_streak=0 WHERE provider=? AND model_id=''",
                    (None if new >= max(1, base_limit) else new, provider),
                )
                conn.commit()
    except Exception:  # noqa: BLE001
        return
