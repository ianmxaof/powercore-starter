"""Per-scope favorited model ids (pc-notes assistantModelFavorites shape)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from vault.paths import ensure_dirs, rotator_favorites_path


def _favorites_file() -> Path:
    ensure_dirs()
    path = rotator_favorites_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _normalize(raw: Any) -> dict[str, list[str]]:
    if not isinstance(raw, dict):
        return {}
    out: dict[str, list[str]] = {}
    for scope, models in raw.items():
        scope_key = str(scope).strip()
        if not scope_key:
            continue
        if not isinstance(models, list):
            continue
        cleaned: list[str] = []
        seen: set[str] = set()
        for item in models:
            mid = str(item).strip() if item is not None else ""
            if not mid or mid in seen:
                continue
            seen.add(mid)
            cleaned.append(mid)
        out[scope_key] = cleaned
    return out


def get_favorites() -> dict[str, list[str]]:
    path = _favorites_file()
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}
    return _normalize(data)


def set_favorites(favs: dict[str, list[str]]) -> dict[str, list[str]]:
    """Replace favorites map and persist. Returns normalized map."""
    if not isinstance(favs, dict):
        raise TypeError("favs must be a dict")
    normalized = _normalize(favs)
    before = get_favorites()
    # openai_compatible is derived from featherless (the pull mirror), so a featherless star-off takes the same
    # id out of it too; otherwise the mirror restores the star on the next read. Featherless only.
    gone = {m for m in before.get("featherless", []) if m not in normalized.get("featherless", [])}
    if gone and "openai_compatible" in normalized:
        normalized["openai_compatible"] = [m for m in normalized["openai_compatible"] if m not in gone]
    path = _favorites_file()
    path.write_text(json.dumps(normalized, indent=2) + "\n", encoding="utf-8")
    try:
        from vault.rotator.shared_prefs_sync import drop_shared_favorites, push_rotator_to_shared

        push_rotator_to_shared(favorites=normalized)
        removed = {p: [m for m in ms if m not in normalized.get(p, [])] for p, ms in before.items()}
        drop_shared_favorites({p: ms for p, ms in removed.items() if ms})  # star-off: the shared union must not restore it
    except Exception:
        pass
    return normalized


def toggle_favorite(scope: str, model_id: str) -> dict[str, list[str]]:
    """Add model_id under scope if missing; remove if present. Returns full map."""
    scope_key = (scope or "").strip()
    mid = (model_id or "").strip()
    if not scope_key:
        raise ValueError("scope required")
    if not mid:
        raise ValueError("model_id required")

    favs = get_favorites()
    current = list(favs.get(scope_key, []))
    if mid in current:
        current = [m for m in current if m != mid]
    else:
        current.append(mid)
    favs[scope_key] = current
    return set_favorites(favs)
