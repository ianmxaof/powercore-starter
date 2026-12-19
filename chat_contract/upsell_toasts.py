"""Slow-cadence PowerCore product upsell toasts (PX-016 / PX-075).

Canonical pitches: ``design/powercore-upsell-toasts.json``.
Cadence state lives in shared ``ui.json`` under ``upsell_toasts``.
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from vault.store_catalog import product_store_url_for_id

_CATALOG_NAME = "powercore-upsell-toasts.json"
_STORE_HOME = "https://powercore.app/"


def catalog_path() -> Path:
    return Path(__file__).resolve().parents[1] / "design" / _CATALOG_NAME


def load_catalog(path: Path | None = None) -> dict[str, Any]:
    target = path or catalog_path()
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return {"schema": "powercore-upsell-toasts/1", "defaults": {}, "toasts": []}
    if not isinstance(data, dict):
        return {"schema": "powercore-upsell-toasts/1", "defaults": {}, "toasts": []}
    toasts = data.get("toasts")
    if not isinstance(toasts, list):
        data["toasts"] = []
    return data


def default_upsell_state(catalog: dict[str, Any] | None = None) -> dict[str, Any]:
    cat = catalog or load_catalog()
    defaults = cat.get("defaults") if isinstance(cat.get("defaults"), dict) else {}
    return {
        "enabled": bool(defaults.get("enabled", True)),
        "interval_ms": int(defaults.get("interval_ms") or 2_700_000),
        "warmup_ms": int(defaults.get("warmup_ms") or 120_000),
        "duration_ms": int(defaults.get("duration_ms") or 9_000),
        "index": 0,
        "last_shown_at": None,
        "snooze_until": None,
    }


def normalize_upsell_state(raw: Any, catalog: dict[str, Any] | None = None) -> dict[str, Any]:
    base = default_upsell_state(catalog)
    if not isinstance(raw, dict):
        return base
    out = dict(base)
    if "enabled" in raw:
        out["enabled"] = bool(raw["enabled"])
    for key in ("interval_ms", "warmup_ms", "duration_ms", "index"):
        if key in raw:
            try:
                n = int(raw[key])
            except (TypeError, ValueError):
                continue
            if key == "index":
                out[key] = max(0, n)
            else:
                out[key] = max(0, n)
    for key in ("last_shown_at", "snooze_until"):
        if key in raw:
            val = raw[key]
            out[key] = None if val in (None, "") else str(val)
    return out


def _parse_iso(raw: Any) -> float | None:
    if not raw or not isinstance(raw, str):
        return None
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def _now_iso(now: float | None = None) -> str:
    ts = now if now is not None else time.time()
    return datetime.fromtimestamp(ts, tz=timezone.utc).replace(microsecond=0).isoformat().replace(
        "+00:00", "Z"
    )


def _eligible_toasts(
    catalog: dict[str, Any],
    *,
    surface: str,
    owned: set[str],
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for item in catalog.get("toasts") or []:
        if not isinstance(item, dict):
            continue
        tid = str(item.get("id") or "").strip()
        if not tid:
            continue
        surfaces = item.get("surfaces") or []
        if isinstance(surfaces, list) and surfaces and surface not in surfaces:
            continue
        product = str(item.get("product") or "").strip()
        if product and product in owned:
            continue
        out.append(item)
    return out


def due_for_toast(state: dict[str, Any], *, now: float | None = None, warmed: bool = True) -> bool:
    """Whether cadence allows showing a toast now (does not pick which)."""
    if not state.get("enabled", True):
        return False
    ts = now if now is not None else time.time()
    snooze = _parse_iso(state.get("snooze_until"))
    if snooze is not None and ts < snooze:
        return False
    last = _parse_iso(state.get("last_shown_at"))
    if last is None:
        return bool(warmed)
    interval = max(60_000, int(state.get("interval_ms") or 2_700_000)) / 1000.0
    return (ts - last) >= interval


def enrich_toast(item: dict[str, Any]) -> dict[str, Any]:
    product = str(item.get("product") or "").strip()
    url = product_store_url_for_id(product) if product else _STORE_HOME
    if product == "" or product == "store":
        url = _STORE_HOME
    return {
        "id": str(item.get("id") or ""),
        "product": product,
        "title": str(item.get("title") or "PowerCore")[:80],
        "body": str(item.get("body") or "")[:280],
        "cta": str(item.get("cta") or "Learn more")[:48],
        "url": url,
    }


def pick_next_toast(
    state: dict[str, Any],
    *,
    surface: str = "hub",
    owned: list[str] | None = None,
    catalog: dict[str, Any] | None = None,
    now: float | None = None,
    warmed: bool = True,
    force: bool = False,
) -> dict[str, Any] | None:
    """Return the next enriched toast if cadence allows, else None."""
    cat = catalog or load_catalog()
    st = normalize_upsell_state(state, cat)
    if not st.get("enabled", True):
        return None
    if not force and not due_for_toast(st, now=now, warmed=warmed):
        return None
    owned_set = {str(x).strip() for x in (owned or []) if str(x).strip()}
    eligible = _eligible_toasts(cat, surface=surface, owned=owned_set)
    if not eligible:
        return None
    idx = int(st.get("index") or 0) % len(eligible)
    return enrich_toast(eligible[idx])


def advance_upsell_state(
    state: dict[str, Any],
    *,
    toast_id: str | None = None,
    catalog: dict[str, Any] | None = None,
    surface: str = "hub",
    owned: list[str] | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Bump index + last_shown_at after a toast was shown (or dismissed)."""
    cat = catalog or load_catalog()
    st = normalize_upsell_state(state, cat)
    owned_set = {str(x).strip() for x in (owned or []) if str(x).strip()}
    eligible = _eligible_toasts(cat, surface=surface, owned=owned_set)
    if eligible:
        # Advance past the shown id when possible; else +1.
        cur = int(st.get("index") or 0) % len(eligible)
        if toast_id:
            for i, item in enumerate(eligible):
                if str(item.get("id") or "") == toast_id:
                    cur = i
                    break
        st["index"] = (cur + 1) % len(eligible)
    st["last_shown_at"] = _now_iso(now)
    return st


def snooze_upsell_state(
    state: dict[str, Any],
    *,
    hours: float = 24.0,
    catalog: dict[str, Any] | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    cat = catalog or load_catalog()
    st = normalize_upsell_state(state, cat)
    ts = (now if now is not None else time.time()) + max(0.0, float(hours)) * 3600.0
    st["snooze_until"] = _now_iso(ts)
    return st
