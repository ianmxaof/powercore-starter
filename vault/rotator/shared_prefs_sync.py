"""Vault rotator ↔ shared chat_contract prefs sync."""

from __future__ import annotations

import json
from pathlib import Path

from chat_contract.prefs import (
    apply_vault_snapshot,
    ensure_migrated,
    load_prefs,
    map_vault_favorite_scope,
    map_vault_provider,
    save_prefs,
)
from vault.paths import ensure_dirs, rotator_favorites_path
from vault.rotator import favorites as fav_mod
from vault.rotator import prefs as prefs_mod


def push_rotator_to_shared(
    *,
    path: Path | None = None,
    favorites: dict | None = None,
    rotator_prefs: dict | None = None,
    clear_sticky: bool = False,
) -> dict:
    """Merge current rotator favorites/prefs into shared prefs.json and save.

    ``clear_sticky``: the user just chose Auto, so the shared sticky goes in the same write (otherwise
    ``pull_shared_sticky_into_rotator`` re-applies it on the next prefs read)."""
    favs = favorites if favorites is not None else fav_mod.get_favorites()
    rprefs = rotator_prefs if rotator_prefs is not None else prefs_mod.get_prefs()
    shared = load_prefs(path)
    merged = apply_vault_snapshot(shared, favorites=favs, rotator_prefs=rprefs)
    if clear_sticky:
        merged["sticky"] = None
    return save_prefs(merged, path)


def drop_shared_favorites(removed: dict[str, list[str]], *, path: Path | None = None) -> dict:
    """Star-off: remove each model from the shared list of ITS provider's scope (featherless ->
    openai_compatible, openrouter -> openrouter, ...). Other scopes are untouched, and so is every
    rotator list: the union merge in ``pull_shared_into_rotator`` would otherwise restore the star."""
    drops: dict[str, set[str]] = {}
    for prov, models in (removed or {}).items():
        ids = {str(m).strip() for m in models or []}
        drops.setdefault(map_vault_favorite_scope(str(prov)), set()).update(ids)
        if str(prov).strip().lower() == "groq":  # stars saved before groq had its own bucket
            drops.setdefault(map_vault_provider("groq"), set()).update(ids)
    shared = load_prefs(path)
    changed = False
    for scope, gone in drops.items():
        have = shared["favorites"].get(scope)
        if have and any(m in gone for m in have):
            shared["favorites"][scope] = [m for m in have if m not in gone]
            changed = True
    return save_prefs(shared, path) if changed else shared


def _sticky_patch(sticky: object, current: dict) -> dict | None:
    """Partial prefs patch from shared sticky, or None if no change needed."""
    if current.get("route_mode") == "fixed" and current.get("fixed_model_id"):
        return None
    if not isinstance(sticky, dict):
        return None
    model_id = str(sticky.get("model_id") or "").strip()
    provider = str(sticky.get("provider") or "").strip()
    if not model_id or not provider:
        return None
    base = str(sticky.get("openai_compatible_base_url") or "")
    fixed_provider = provider
    if provider == "openai_compatible" and "featherless.ai" in base:
        fixed_provider = "featherless"
    return {
        "route_mode": "fixed",
        "fixed_provider": fixed_provider,
        "fixed_model_id": model_id,
    }


def pull_shared_sticky_into_rotator(*, path: Path | None = None) -> dict:
    """If rotator has no fixed route but shared sticky exists, apply into rotator prefs."""
    ensure_migrated(
        path,
        vault_favorites=fav_mod.get_favorites(),
        vault_prefs=prefs_mod.get_prefs(),
    )
    shared = load_prefs(path)
    current = prefs_mod.get_prefs()
    patch = _sticky_patch(shared.get("sticky"), current)
    if not patch:
        return current
    return prefs_mod.set_prefs(patch)


def pull_shared_into_rotator(*, path: Path | None = None) -> tuple[dict, dict]:
    """Apply shared sticky + merge shared favorites into rotator files.

    Favorites are written before sticky set_prefs so a push cannot clobber
    shared favorites with the pre-merge local map.

    Returns (prefs, favorites) after sync.
    """
    ensure_migrated(
        path,
        vault_favorites=fav_mod.get_favorites(),
        vault_prefs=prefs_mod.get_prefs(),
    )
    shared = load_prefs(path)

    shared_favs = shared.get("favorites") or {}
    local = fav_mod.get_favorites()
    merged = dict(local)
    for scope, models in shared_favs.items():
        if not isinstance(models, list):
            continue
        bucket = list(merged.get(scope) or [])
        seen = set(bucket)
        for mid in models:
            m = str(mid).strip()
            if m and m not in seen:
                bucket.insert(0, m)
                seen.add(m)
        if scope == "openai_compatible":
            fb = list(merged.get("featherless") or [])
            fseen = set(fb)
            for mid in models:
                m = str(mid).strip()
                if m and m not in fseen:
                    fb.insert(0, m)
                    fseen.add(m)
            merged["featherless"] = fb
        merged[scope] = bucket

    # Direct write avoids set_favorites → push recursion
    ensure_dirs()
    p = rotator_favorites_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(merged, indent=2) + "\n", encoding="utf-8")

    current = prefs_mod.get_prefs()
    patch = _sticky_patch(shared.get("sticky"), current)
    prefs = prefs_mod.set_prefs(patch) if patch else current
    return prefs, fav_mod.get_favorites()
