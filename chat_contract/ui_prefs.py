"""Shared PowerCore chat UI prefs (sash sizes, Show-thinking toggle) — same
``ui.json`` file Vault Tk's history rail / composer sash and the daemon's
``/v1/chat/ui`` route read and write. Pure json/pathlib, no Tk, so the
headless daemon can import this directly (unlike ``tray.rotator_panes``,
which hard-requires tkinter at import time).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from vault.paths import chat_dir, ensure_dirs

HISTORY_PANE_MIN = 120
COMPOSER_PANE_MIN = 110
DEFAULT_HISTORY_WIDTH = 196
DEFAULT_COMPOSER_PANE_H = 130
# Matches PC-Notes' assistantIncludeThinkingInCompletion default (preferences
# schema) so a fresh install behaves the same across surfaces.
DEFAULT_SHOW_THINKING = True


def chat_ui_path() -> Path:
    return chat_dir() / "ui.json"


def _default_chat_ui_prefs() -> dict[str, Any]:
    from chat_contract.upsell_toasts import default_upsell_state

    return {
        "history_expanded": True,
        "history_width": DEFAULT_HISTORY_WIDTH,
        "composer_height": DEFAULT_COMPOSER_PANE_H,
        "show_thinking": DEFAULT_SHOW_THINKING,
        "upsell_toasts": default_upsell_state(),
    }


def load_chat_ui_prefs(path: Path | None = None) -> dict[str, Any]:
    from chat_contract.upsell_toasts import normalize_upsell_state

    target = path or chat_ui_path()
    defaults = _default_chat_ui_prefs()
    try:
        if not target.is_file():
            return dict(defaults)
        data = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return dict(defaults)
        out = dict(defaults)
        out["history_expanded"] = bool(data.get("history_expanded", True))
        try:
            hw = int(data.get("history_width", defaults["history_width"]))
            out["history_width"] = max(HISTORY_PANE_MIN, min(hw, 480))
        except (TypeError, ValueError):
            pass
        try:
            ch = int(data.get("composer_height", defaults["composer_height"]))
            out["composer_height"] = max(COMPOSER_PANE_MIN, min(ch, 480))
        except (TypeError, ValueError):
            pass
        out["show_thinking"] = bool(data.get("show_thinking", DEFAULT_SHOW_THINKING))
        out["upsell_toasts"] = normalize_upsell_state(data.get("upsell_toasts"))
        return out
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return dict(defaults)


def save_chat_ui_prefs(prefs: dict[str, Any], path: Path | None = None) -> None:
    from chat_contract.upsell_toasts import normalize_upsell_state

    target = path or chat_ui_path()
    ensure_dirs()
    merged = load_chat_ui_prefs(target)
    if "history_expanded" in prefs:
        merged["history_expanded"] = bool(prefs["history_expanded"])
    if "history_width" in prefs:
        try:
            merged["history_width"] = max(HISTORY_PANE_MIN, min(int(prefs["history_width"]), 480))
        except (TypeError, ValueError):
            pass
    if "composer_height" in prefs:
        try:
            merged["composer_height"] = max(COMPOSER_PANE_MIN, min(int(prefs["composer_height"]), 480))
        except (TypeError, ValueError):
            pass
    if "show_thinking" in prefs:
        merged["show_thinking"] = bool(prefs["show_thinking"])
    if "upsell_toasts" in prefs and isinstance(prefs["upsell_toasts"], dict):
        # Merge patch onto existing cadence state (index / last_shown survive partial puts).
        patch = dict(merged.get("upsell_toasts") or {})
        patch.update(prefs["upsell_toasts"])
        merged["upsell_toasts"] = normalize_upsell_state(patch)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(merged, indent=2) + "\n", encoding="utf-8")
