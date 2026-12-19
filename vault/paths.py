"""PowerCore Ops — shared local paths under %LOCALAPPDATA%/PowerCore."""

from __future__ import annotations

import os
from pathlib import Path


def powercore_root() -> Path:
    override = (os.getenv("POWERCORE_HOME") or "").strip()
    if override:
        return Path(override).expanduser().resolve()
    local = os.getenv("LOCALAPPDATA") or os.getenv("HOME") or str(Path.home())
    return Path(local) / "PowerCore"


def entitlements_dir() -> Path:
    return powercore_root() / "entitlements"


def entitlement_file() -> Path:
    override = (os.getenv("POWERCORE_ENTITLEMENT_FILE") or "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return entitlements_dir() / "current.json"


def vault_dir() -> Path:
    return powercore_root() / "Vault"


def catalog_db_path() -> Path:
    override = (os.getenv("POWERCORE_VAULT_DB") or "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return vault_dir() / "catalog.sqlite3"


def rotator_dir() -> Path:
    return vault_dir() / "rotator"


def rotator_index_db_path() -> Path:
    override = (os.getenv("POWERCORE_ROTATOR_INDEX_DB") or "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return rotator_dir() / "index.sqlite3"


def rotator_state_path() -> Path:
    override = (os.getenv("POWERCORE_ROTATOR_STATE_FILE") or "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return rotator_dir() / "state.json"


def rotator_prefs_path() -> Path:
    override = (os.getenv("POWERCORE_ROTATOR_PREFS_FILE") or "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return rotator_dir() / "prefs.json"


def rotator_favorites_path() -> Path:
    override = (os.getenv("POWERCORE_ROTATOR_FAVORITES_FILE") or "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return rotator_dir() / "favorites.json"



def chat_dir() -> Path:
    return powercore_root() / "chat"


def chat_history_path() -> Path:
    override = (os.getenv("POWERCORE_CHAT_HISTORY_FILE") or "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return chat_dir() / "history.json"


def chat_prefs_path() -> Path:
    override = (os.getenv("POWERCORE_CHAT_PREFS_FILE") or "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return chat_dir() / "prefs.json"


def hotkeys_path() -> Path:
    override = (os.getenv("POWERCORE_HOTKEYS_FILE") or "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return powercore_root() / "hotkeys.json"


def ui_dir() -> Path:
    return powercore_root() / "ui"


def focus_quick_ask_flag_path() -> Path:
    return ui_dir() / "focus_quick_ask.flag"


def show_vault_flag_path() -> Path:
    return ui_dir() / "show_vault.flag"


def capture_clipboard_flag_path() -> Path:
    return ui_dir() / "capture_clipboard.flag"


def card_images_dir() -> Path:
    """Per-secret API card art (PNG/JPEG) for Vault list/detail cards."""
    d = vault_dir() / "card-images"
    d.mkdir(parents=True, exist_ok=True)
    return d


def screen_toolbar_flag_path() -> Path:
    return ui_dir() / "screen_toolbar.flag"


def screen_record_flag_path() -> Path:
    return ui_dir() / "screen_record.flag"


def screen_shot_flag_path() -> Path:
    return ui_dir() / "screen_shot.flag"


def vincent_dir() -> Path:
    return powercore_root() / "vincent"



def ensure_dirs() -> None:
    entitlements_dir().mkdir(parents=True, exist_ok=True)
    vault_dir().mkdir(parents=True, exist_ok=True)
    rotator_dir().mkdir(parents=True, exist_ok=True)
    chat_dir().mkdir(parents=True, exist_ok=True)
    ui_dir().mkdir(parents=True, exist_ok=True)
    vincent_dir().mkdir(parents=True, exist_ok=True)
