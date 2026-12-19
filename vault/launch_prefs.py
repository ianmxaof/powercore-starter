"""Shared launch / window prefs for PowerCore apps (Vault tray behaviour, hide console)."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

from vault.paths import ensure_dirs, ui_dir

DEFAULTS: dict[str, Any] = {
    "version": 1,
    "hide_console": True,
    # Window behaviour (Vault tray — Windows Terminal-ish)
    "always_on_top": False,  # Pin: stay above other windows; also blocks glass auto-hide
    "glass_mode": False,  # Hide when focus leaves Vault (unless pinned)
    "close_to_tray": True,  # X hides to tray instead of quitting
    "launch_visible": True,  # Start shown (False = start withdrawn until tray/hotkey)
    # Secrets tab idle lock (requires passcode)
    "secrets_auto_lock": False,
    "secrets_auto_lock_minutes": 15,
}


def launch_prefs_path() -> Path:
    override = (os.getenv("POWERCORE_LAUNCH_PREFS_FILE") or "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return ui_dir() / "launch_prefs.json"


def load_launch_prefs(path: Path | None = None) -> dict[str, Any]:
    target = path or launch_prefs_path()
    try:
        if not target.is_file():
            return dict(DEFAULTS)
        raw = json.loads(target.read_text(encoding="utf-8-sig"))
        if not isinstance(raw, dict):
            return dict(DEFAULTS)
        out = dict(DEFAULTS)
        for key in (
            "hide_console",
            "always_on_top",
            "glass_mode",
            "close_to_tray",
            "launch_visible",
            "secrets_auto_lock",
        ):
            if key in raw:
                out[key] = bool(raw[key])
        if "secrets_auto_lock_minutes" in raw:
            try:
                mins = int(raw["secrets_auto_lock_minutes"])
                out["secrets_auto_lock_minutes"] = max(1, min(120, mins))
            except (TypeError, ValueError):
                pass
        if "version" in raw:
            try:
                out["version"] = int(raw["version"])
            except (TypeError, ValueError):
                pass
        return out
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return dict(DEFAULTS)


def save_launch_prefs(data: dict[str, Any], path: Path | None = None) -> dict[str, Any]:
    ensure_dirs()
    target = path or launch_prefs_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    merged = dict(DEFAULTS)
    if isinstance(data, dict):
        for key in (
            "hide_console",
            "always_on_top",
            "glass_mode",
            "close_to_tray",
            "launch_visible",
            "secrets_auto_lock",
        ):
            if key in data:
                merged[key] = bool(data[key])
        if "secrets_auto_lock_minutes" in data:
            try:
                mins = int(data["secrets_auto_lock_minutes"])
                merged["secrets_auto_lock_minutes"] = max(1, min(120, mins))
            except (TypeError, ValueError):
                pass
    target.write_text(json.dumps(merged, indent=2) + "\n", encoding="utf-8")
    return merged


def hide_console_enabled(path: Path | None = None) -> bool:
    return bool(load_launch_prefs(path).get("hide_console", True))


def always_on_top_enabled(path: Path | None = None) -> bool:
    return bool(load_launch_prefs(path).get("always_on_top", False))


def glass_mode_enabled(path: Path | None = None) -> bool:
    return bool(load_launch_prefs(path).get("glass_mode", False))


def close_to_tray_enabled(path: Path | None = None) -> bool:
    return bool(load_launch_prefs(path).get("close_to_tray", True))


def launch_visible_enabled(path: Path | None = None) -> bool:
    return bool(load_launch_prefs(path).get("launch_visible", True))


def resolve_python_executable(*, hide_console: bool | None = None) -> str:
    """Return interpreter path; prefer pythonw.exe when hide_console is on."""
    if hide_console is None:
        hide_console = hide_console_enabled()
    exe = Path(sys.executable).resolve()
    if hide_console:
        candidate = exe.with_name("pythonw.exe")
        if candidate.is_file():
            return str(candidate)
    return str(exe)


def subprocess_no_window_kwargs(*, hide_console: bool | None = None) -> dict[str, Any]:
    """Extra kwargs for subprocess when launching sibling PowerCore tools."""
    if hide_console is None:
        hide_console = hide_console_enabled()
    if not hide_console:
        return {}
    flags = getattr(__import__("subprocess"), "CREATE_NO_WINDOW", 0)
    return {"creationflags": flags} if flags else {}
