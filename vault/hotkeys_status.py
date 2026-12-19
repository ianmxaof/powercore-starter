"""Persist Hub hotkey registration status for Vault Settings."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from vault.paths import ensure_dirs, ui_dir


def hotkeys_status_path() -> Path:
    return ui_dir() / "hotkeys_status.json"


def write_hotkeys_status(*, ok: bool, action: str, detail: str) -> Path:
    ensure_dirs()
    path = hotkeys_status_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "ok": bool(ok),
        "action": action,
        "detail": detail,
        "updatedAt": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
    }
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return path


def read_hotkeys_status() -> dict:
    path = hotkeys_status_path()
    try:
        if not path.is_file():
            return {}
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return {}
