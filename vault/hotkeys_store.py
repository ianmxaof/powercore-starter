"""Hotkeys JSON store for Vault / Hub global bindings."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

from vault.paths import ensure_dirs, hotkeys_path

_SAVE_RETRIES = 3
_SAVE_RETRY_SLEEP_S = 0.05

ACTION_CATALOG: list[tuple[str, str]] = [
    ("quick_ask.focus", "Open Vincent (focus Ask field)"),
    ("vault.show", "Show Vault window"),
    ("hub.show", "Browser Hub (Vincent / gallery focus)"),
    ("te.focus", "Text Expander — focus / options"),
    ("vault.new_chat", "Vincent — New chat"),
    ("vault.capture_clipboard", "Capture clipboard"),
    ("vault.screen_toolbar", "Screen tools toolbar"),
    ("vault.screen_record", "Screen tools — record region"),
    ("vault.screen_shot", "Screen tools — screenshot"),
    ("vault.refresh", "Refresh"),
    ("secrets.lock_focus", "Secrets — focus unlock"),
]

_CTRL_ALT = ["ctrl", "alt"]


def default_bindings() -> dict[str, Any]:
    return {
        "quick_ask.focus": {"kind": "combo", "mods": ["alt"], "key": "space"},
        "vault.show": {"kind": "combo", "mods": list(_CTRL_ALT), "key": "v"},
        "hub.show": {"kind": "combo", "mods": list(_CTRL_ALT), "key": "b"},
        "te.focus": {"kind": "combo", "mods": list(_CTRL_ALT), "key": "e"},
    }


def empty_hotkeys() -> dict[str, Any]:
    return {"version": 1, "bindings": default_bindings()}


def format_binding(binding: dict[str, Any] | None) -> str:
    if not isinstance(binding, dict):
        return "—"
    kind = binding.get("kind")
    key = str(binding.get("key") or "").strip().lower()
    if kind == "double_tap":
        label = {"lwin": "Win", "rwin": "Win", "win": "Win"}.get(key, key.upper() or "?")
        return f"{label}×2"
    mods = [str(m).lower() for m in (binding.get("mods") or []) if str(m).strip()]
    parts = []
    for m in ("ctrl", "alt", "shift", "win"):
        if m in mods:
            parts.append({"ctrl": "Ctrl", "alt": "Alt", "shift": "Shift", "win": "Win"}[m])
    key_label = {"space": "Space", "lwin": "Win", "rwin": "Win"}.get(key, key.upper() if key else "?")
    parts.append(key_label)
    return "+".join(parts)


def _normalize(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict) or raw.get("version") != 1:
        return empty_hotkeys()
    bindings_raw = raw.get("bindings")
    if not isinstance(bindings_raw, dict):
        return empty_hotkeys()
    bindings: dict[str, Any] = {}
    for action, b in bindings_raw.items():
        if not isinstance(action, str) or not isinstance(b, dict):
            continue
        kind = b.get("kind")
        if kind not in ("combo", "double_tap"):
            continue
        key = str(b.get("key") or "").strip().lower()
        if not key:
            continue
        entry: dict[str, Any] = {"kind": kind, "key": key}
        if kind == "combo":
            mods = [str(m).lower() for m in (b.get("mods") or []) if str(m).strip()]
            entry["mods"] = mods
        else:
            entry["window_ms"] = int(b.get("window_ms") or 350)
        bindings[action] = entry
    # Ensure catalog defaults if missing (do not overwrite user bindings)
    for action, binding in default_bindings().items():
        if action not in bindings:
            bindings[action] = binding
    return {"version": 1, "bindings": bindings}


def load_hotkeys(path: Path | None = None) -> dict[str, Any]:
    target = path or hotkeys_path()
    try:
        if not target.is_file():
            return empty_hotkeys()
        return _normalize(json.loads(target.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return empty_hotkeys()


def _atomic_write(target: Path, payload: dict[str, Any]) -> None:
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


def save_hotkeys(data: dict[str, Any], path: Path | None = None) -> dict[str, Any]:
    target = path or hotkeys_path()
    ensure_dirs()
    normalized = _normalize(data)
    _atomic_write(target, normalized)
    return normalized


def binding_conflict(bindings: dict[str, Any], action: str, binding: dict[str, Any]) -> str | None:
    """Return action id that already uses an equivalent binding, else None."""
    kind = binding.get("kind")
    key = str(binding.get("key") or "").lower()
    mods = sorted(str(m).lower() for m in (binding.get("mods") or []))
    for other, b in (bindings or {}).items():
        if other == action or not isinstance(b, dict):
            continue
        if b.get("kind") != kind:
            continue
        if str(b.get("key") or "").lower() != key:
            continue
        if kind == "combo" and sorted(str(m).lower() for m in (b.get("mods") or [])) != mods:
            continue
        return other
    return None
