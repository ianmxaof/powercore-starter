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


def rotator_refusal_scores_path() -> Path:
    """Offline dual refusal scores (Auto reads only; bench writer owns the file)."""
    override = (os.getenv("POWERCORE_ROTATOR_REFUSAL_SCORES_FILE") or "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return rotator_dir() / "refusal_scores.json"


def feeds_dir() -> Path:
    return powercore_root() / "feeds"


def feeds_db_path() -> Path:
    override = (os.getenv("POWERCORE_FEEDS_DB") or "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return feeds_dir() / "feeds.sqlite3"


def feeds_reports_dir() -> Path:
    override = (os.getenv("POWERCORE_FEEDS_REPORTS") or "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return feeds_dir() / "reports"


def cache_dir() -> Path:
    return powercore_root() / "cache"


def captures_dir() -> Path:
    """Screen recordings + screenshots from Vault Screen tools."""
    override = (os.getenv("POWERCORE_CAPTURES_DIR") or "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return powercore_root() / "captures"


def captures_gifs_dir() -> Path:
    """GIF captures from Screen tools (captures/gifs)."""
    return captures_dir() / "gifs"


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


def vincent_recordings_dir() -> Path:
    override = (os.getenv("POWERCORE_VINCENT_RECORDINGS") or "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return vincent_dir() / "recordings"


def vincent_skills_dir() -> Path:
    override = (os.getenv("POWERCORE_VINCENT_SKILLS") or "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return vincent_dir() / "skills"


def vincent_jobs_dir() -> Path:
    override = (os.getenv("POWERCORE_VINCENT_JOBS") or "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return vincent_dir() / "jobs"



def threat_monitor_dir() -> Path:
    """Threat Monitor local state (budgets, dossiers later)."""
    override = (os.getenv("POWERCORE_THREAT_MONITOR_DIR") or "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return powercore_root() / "threat_monitor"


def whoisfreaks_budget_path() -> Path:
    override = (os.getenv("POWERCORE_WHOISFREAKS_BUDGET_FILE") or "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return threat_monitor_dir() / "whoisfreaks_budget.json"


def threat_intel_cache_dir() -> Path:
    override = (os.getenv("POWERCORE_THREAT_INTEL_CACHE") or "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return threat_monitor_dir() / "intel_cache"


def threat_dossiers_dir() -> Path:
    override = (os.getenv("POWERCORE_THREAT_DOSSIERS") or "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return threat_monitor_dir() / "dossiers"


def paste_hub_dir() -> Path:
    return powercore_root() / "paste-hub"


def log_ship_dir() -> Path:
    """Aggregated Windows events + tailed app logs (System face Logs page)."""
    override = (os.getenv("POWERCORE_LOG_SHIP_DIR") or "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return powercore_root() / "logs" / "ship"


def te_store_dir() -> Path:
    """Text Expander data (profiles, snippets, settings) — DPAPI files; the browser keeps none."""
    return powercore_root() / "text-expander-store"


def paste_hub_db_path() -> Path:
    override = (os.getenv("POWERCORE_PASTE_HUB_DB") or "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return paste_hub_dir() / "paste.sqlite3"


def ensure_dirs() -> None:
    entitlements_dir().mkdir(parents=True, exist_ok=True)
    vault_dir().mkdir(parents=True, exist_ok=True)
    rotator_dir().mkdir(parents=True, exist_ok=True)
    feeds_dir().mkdir(parents=True, exist_ok=True)
    feeds_reports_dir().mkdir(parents=True, exist_ok=True)
    cache_dir().mkdir(parents=True, exist_ok=True)
    captures_dir().mkdir(parents=True, exist_ok=True)
    captures_gifs_dir().mkdir(parents=True, exist_ok=True)
    chat_dir().mkdir(parents=True, exist_ok=True)
    ui_dir().mkdir(parents=True, exist_ok=True)
    vincent_dir().mkdir(parents=True, exist_ok=True)
    vincent_recordings_dir().mkdir(parents=True, exist_ok=True)
    vincent_skills_dir().mkdir(parents=True, exist_ok=True)
    vincent_jobs_dir().mkdir(parents=True, exist_ok=True)
    threat_monitor_dir().mkdir(parents=True, exist_ok=True)
    threat_intel_cache_dir().mkdir(parents=True, exist_ok=True)
    threat_dossiers_dir().mkdir(parents=True, exist_ok=True)
    paste_hub_dir().mkdir(parents=True, exist_ok=True)
    log_ship_dir().mkdir(parents=True, exist_ok=True)
