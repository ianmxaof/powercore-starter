"""Sticky provider/model pin persisted under Vault/rotator/state.json."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from vault.paths import ensure_dirs, rotator_state_path
from vault.rotator.activation import model_activation_state


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _state_file() -> Path:
    ensure_dirs()
    path = rotator_state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def get_sticky() -> dict[str, Any] | None:
    path = _state_file()
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None
    if not isinstance(data, dict):
        return None
    provider = (data.get("provider") or "").strip()
    if not provider:
        return None
    model_id = data.get("model_id")
    if model_id is not None:
        model_id = str(model_id).strip() or None
    out: dict[str, Any] = {
        "provider": provider,
        "model_id": model_id,
    }
    if data.get("updated_at"):
        out["updated_at"] = data["updated_at"]
    return out


def set_sticky(provider: str, model_id: str | None) -> None:
    provider = (provider or "").strip()
    if not provider:
        raise ValueError("provider required")
    if model_id is not None:
        model_id = str(model_id).strip() or None
    payload = {
        "provider": provider,
        "model_id": model_id,
        "updated_at": _now_iso(),
    }
    path = _state_file()
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def _candidate_key(candidate: dict[str, Any]) -> tuple[str, str | None]:
    provider = (candidate.get("provider") or "").strip()
    model_id = candidate.get("model_id")
    if model_id is not None:
        model_id = str(model_id).strip() or None
    return provider, model_id


def _pickable(candidate: dict[str, Any]) -> bool:
    if candidate.get("exhausted"):
        return False
    if "activatable" in candidate:
        return bool(candidate["activatable"])
    return bool(model_activation_state(candidate).get("activatable"))


def _matches_sticky(sticky: dict[str, Any] | None, provider: str, model_id: str | None) -> bool:
    if sticky is None:
        return False
    if (sticky.get("provider") or "").strip() != provider:
        return False
    return sticky.get("model_id") == model_id


def advance_sticky(candidates: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Move sticky to the next activatable candidate after the current pin.

    Skips exhausted rows and rows that fail model_activation_state (non-activatable).
    When nothing is pinned yet, selects the first pickable candidate."""
    if not candidates:
        return None

    current = get_sticky()
    start = 0
    if current:
        cur_provider = (current.get("provider") or "").strip()
        cur_model = current.get("model_id")
        for idx, candidate in enumerate(candidates):
            provider, model_id = _candidate_key(candidate)
            if provider != cur_provider:
                continue
            if cur_model is None:
                start = idx + 1
                break
            if model_id == cur_model:
                start = idx + 1
                break

    n = len(candidates)
    sticky_now = current
    for offset in range(n):
        candidate = candidates[(start + offset) % n]
        provider, model_id = _candidate_key(candidate)
        if not provider or not _pickable(candidate):
            continue
        if _matches_sticky(sticky_now, provider, model_id):
            continue
        set_sticky(provider, model_id)
        return candidate

    return None
