"""Shared PowerCore AI chat prefs (favorites / sticky / recents)."""

from __future__ import annotations

import copy
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from vault.paths import chat_prefs_path, ensure_dirs

_SAVE_RETRIES = 3
_SAVE_RETRY_SLEEP_S = 0.05

# Vault rotator provider id → Notes/chat_contract scope
_VAULT_SCOPE: dict[str, str] = {
    "featherless": "openai_compatible",
    "openai_compatible": "openai_compatible",
    "groq": "openai_compatible",
    "openrouter": "openrouter",
    "gemini": "gemini",
    "anthropic": "anthropic",
}

_FEATHERLESS_BASE = "https://api.featherless.ai/v1"


def empty_prefs() -> dict[str, Any]:
    return {
        "version": 1,
        "favorites": {},
        "recents": {},
        "sticky": None,
        "updatedAt": None,
    }


def _iso_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _normalize_prefs(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return empty_prefs()
    if raw.get("version") != 1:
        return empty_prefs()
    favs: dict[str, list[str]] = {}
    for k, v in (raw.get("favorites") or {}).items() if isinstance(raw.get("favorites"), dict) else []:
        if isinstance(k, str) and isinstance(v, list):
            favs[k] = [str(x).strip() for x in v if str(x).strip()]
    recents: dict[str, list[str]] = {}
    for k, v in (raw.get("recents") or {}).items() if isinstance(raw.get("recents"), dict) else []:
        if isinstance(k, str) and isinstance(v, list):
            recents[k] = [str(x).strip() for x in v if str(x).strip()]
    sticky = raw.get("sticky")
    if sticky is not None and not isinstance(sticky, dict):
        sticky = None
    return {
        "version": 1,
        "favorites": favs,
        "recents": recents,
        "sticky": copy.deepcopy(sticky) if sticky else None,
        "updatedAt": raw.get("updatedAt") if isinstance(raw.get("updatedAt"), str) else None,
    }


def load_prefs(path: Path | None = None) -> dict[str, Any]:
    target = path or chat_prefs_path()
    try:
        if not target.is_file():
            return empty_prefs()
        return _normalize_prefs(json.loads(target.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return empty_prefs()


def _atomic_write_json(target: Path, payload: dict[str, Any]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".tmp")
    data = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    last_err: OSError | None = None
    for attempt in range(_SAVE_RETRIES):
        try:
            with open(tmp, "w", encoding="utf-8") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, target)
            return
        except OSError as exc:
            last_err = exc
            if tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass
            if attempt + 1 < _SAVE_RETRIES:
                time.sleep(_SAVE_RETRY_SLEEP_S)
    if last_err is not None:
        raise last_err


def save_prefs(data: dict[str, Any], path: Path | None = None) -> dict[str, Any]:
    target = path or chat_prefs_path()
    ensure_dirs()
    normalized = _normalize_prefs(data)
    normalized["updatedAt"] = _iso_now()
    _atomic_write_json(target, normalized)
    return normalized


def merge_favorites(a: dict[str, list[str]], b: dict[str, list[str]]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {k: list(v) for k, v in (a or {}).items() if isinstance(v, list)}
    for scope, models in (b or {}).items():
        if not isinstance(scope, str) or not isinstance(models, list):
            continue
        cur = out.get(scope) or []
        seen = set(cur)
        for mid in models:
            m = str(mid).strip()
            if m and m not in seen:
                cur = [m] + cur
                seen.add(m)
        out[scope] = cur
    return out


def map_vault_provider(provider: str) -> str:
    p = (provider or "").strip().lower()
    return _VAULT_SCOPE.get(p, p or "openai_compatible")


def map_vault_favorite_scope(provider: str) -> str:
    """Shared favorites bucket for a Vault provider.

    Groq keeps its own bucket: ``openai_compatible`` favorites are mirrored back into Vault's
    featherless list, so a groq star filed there reappeared as a phantom featherless star.
    (Sticky routing still uses ``map_vault_provider``; other apps read that shape.)"""
    p = (provider or "").strip().lower()
    return "groq" if p == "groq" else map_vault_provider(p)


def apply_vault_snapshot(
    shared: dict[str, Any],
    *,
    favorites: dict[str, list[str]],
    rotator_prefs: dict[str, Any],
) -> dict[str, Any]:
    out = _normalize_prefs(shared)
    mapped: dict[str, list[str]] = {}
    for prov, models in (favorites or {}).items():
        if not isinstance(models, list):
            continue
        scope = map_vault_favorite_scope(str(prov))
        bucket = mapped.setdefault(scope, [])
        seen = set(bucket)
        for mid in models:
            m = str(mid).strip()
            if m and m not in seen:
                bucket.insert(0, m)
                seen.add(m)
    out["favorites"] = merge_favorites(out["favorites"], mapped)

    mode = str(rotator_prefs.get("route_mode") or "").strip() or "auto"
    provider = str(rotator_prefs.get("fixed_provider") or "").strip()
    model_id = str(rotator_prefs.get("fixed_model_id") or "").strip()
    if mode == "fixed" and provider and model_id:
        scope = map_vault_provider(provider)
        sticky: dict[str, Any] = {
            "route_mode": "fixed",
            "provider": scope,
            "model_id": model_id,
        }
        if provider.lower() == "featherless":
            sticky["openai_compatible_base_url"] = _FEATHERLESS_BASE
        elif scope == "openai_compatible":
            prev = (out.get("sticky") or {}).get("openai_compatible_base_url")
            if prev:
                sticky["openai_compatible_base_url"] = prev
        out["sticky"] = sticky
    return out


def apply_notes_snapshot(
    shared: dict[str, Any],
    *,
    favorites: dict[str, list[str]],
    recents: dict[str, list[str]],
    sticky: dict[str, Any] | None,
    openai_base_url: str | None = None,
) -> dict[str, Any]:
    out = _normalize_prefs(shared)
    out["favorites"] = merge_favorites(out["favorites"], favorites or {})
    # Recents: prepend-unique per scope
    for scope, models in (recents or {}).items():
        if not isinstance(scope, str) or not isinstance(models, list):
            continue
        cur = out["recents"].get(scope) or []
        seen = set(cur)
        for mid in models:
            m = str(mid).strip()
            if m and m not in seen:
                cur = [m] + cur
                seen.add(m)
        out["recents"][scope] = cur[:16]
    if isinstance(sticky, dict) and sticky.get("model_id"):
        st = {
            "route_mode": sticky.get("route_mode") or "fixed",
            "provider": str(sticky.get("provider") or sticky.get("choice") or "").strip(),
            "model_id": str(sticky.get("model_id") or "").strip(),
        }
        base = sticky.get("openai_compatible_base_url") or openai_base_url
        if base:
            st["openai_compatible_base_url"] = str(base).strip()
        if st["provider"] and st["model_id"]:
            out["sticky"] = st
    return out


def ensure_migrated(
    path: Path | None = None,
    *,
    vault_favorites: dict[str, list[str]] | None = None,
    vault_prefs: dict[str, Any] | None = None,
    notes_favorites: dict[str, list[str]] | None = None,
    notes_recents: dict[str, list[str]] | None = None,
    notes_sticky: dict[str, Any] | None = None,
    notes_openai_base_url: str | None = None,
) -> dict[str, Any]:
    """If shared prefs have no favorites and no sticky, merge sources once and save."""
    target = path or chat_prefs_path()
    current = load_prefs(target)
    has_favs = any(current["favorites"].values())
    if has_favs or current.get("sticky"):
        return current
    out = current
    if vault_favorites is not None or vault_prefs is not None:
        out = apply_vault_snapshot(
            out,
            favorites=vault_favorites or {},
            rotator_prefs=vault_prefs or {},
        )
    if notes_favorites is not None or notes_recents is not None or notes_sticky is not None:
        out = apply_notes_snapshot(
            out,
            favorites=notes_favorites or {},
            recents=notes_recents or {},
            sticky=notes_sticky,
            openai_base_url=notes_openai_base_url,
        )
    if any(out["favorites"].values()) or out.get("sticky"):
        return save_prefs(out, target)
    return out
