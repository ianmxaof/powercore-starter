"""UI focus signals between Hub and Vault tray."""

from __future__ import annotations

from pathlib import Path

from vault.paths import (
    capture_clipboard_flag_path,
    ensure_dirs,
    focus_quick_ask_flag_path,
    screen_record_flag_path,
    screen_shot_flag_path,
    screen_toolbar_flag_path,
    show_vault_flag_path,
)

# Product / Hub ids → Vault front-tab keys
VAULT_TAB_BY_PRODUCT: dict[str, str] = {
    "vault": "secrets",
    "secrets": "secrets",
    "rotator": "models",
    "models": "models",
    "ops-feeds": "feeds",
    "research-desk": "feeds",
    "feeds": "feeds",
}

_ALLOWED_TABS = frozenset({"secrets", "models", "ask", "feeds", "products"})


def normalize_vault_tab(raw: str | None) -> str:
    """Map a product id or tab key to a Vault tab key; empty if unknown/raise-only."""
    t = (raw or "").strip().lower()
    if not t or t == "1":
        return ""
    if t.startswith("tab="):
        t = t[4:].strip().lower()
    mapped = VAULT_TAB_BY_PRODUCT.get(t, t)
    return mapped if mapped in _ALLOWED_TABS else ""


def request_focus_quick_ask() -> Path:
    ensure_dirs()
    path = focus_quick_ask_flag_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("1\n", encoding="utf-8")
    return path


def consume_focus_quick_ask_flag() -> bool:
    path = focus_quick_ask_flag_path()
    if not path.is_file():
        return False
    try:
        path.unlink()
    except OSError:
        return False
    return True


def request_show_vault(*, tab: str | None = None) -> Path:
    """Ask Vault to raise. Optional ``tab`` selects Secrets / Models / Research Desk / …"""
    ensure_dirs()
    path = show_vault_flag_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    key = normalize_vault_tab(tab)
    path.write_text((key or "1") + "\n", encoding="utf-8")
    return path


def consume_show_vault_flag() -> str | None:
    """Return tab key to select, ``\"\"`` for raise-only, or ``None`` if no flag."""
    path = show_vault_flag_path()
    if not path.is_file():
        return None
    try:
        raw = path.read_text(encoding="utf-8").strip()
        path.unlink()
    except OSError:
        return None
    return normalize_vault_tab(raw)


def request_capture_clipboard() -> Path:
    """Ask Vault to raise Secrets and open Add API key with the system clipboard."""
    ensure_dirs()
    # Also deep-link Secrets so a cold start lands on the right tab.
    request_show_vault(tab="secrets")
    path = capture_clipboard_flag_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("1\n", encoding="utf-8")
    return path


def consume_capture_clipboard_flag() -> bool:
    path = capture_clipboard_flag_path()
    if not path.is_file():
        return False
    try:
        path.unlink()
    except OSError:
        return False
    return True


def _write_flag(path: Path) -> Path:
    ensure_dirs()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("1\n", encoding="utf-8")
    return path


def _consume_flag(path: Path) -> bool:
    if not path.is_file():
        return False
    try:
        path.unlink()
    except OSError:
        return False
    return True


def request_screen_toolbar() -> Path:
    """Ask Vault to open/raise the Screen tools toolbar."""
    return _write_flag(screen_toolbar_flag_path())


def consume_screen_toolbar_flag() -> bool:
    return _consume_flag(screen_toolbar_flag_path())


def request_screen_record() -> Path:
    """Ask Vault to open Screen tools and start a region recording."""
    request_screen_toolbar()
    return _write_flag(screen_record_flag_path())


def consume_screen_record_flag() -> bool:
    return _consume_flag(screen_record_flag_path())


def request_screen_shot() -> Path:
    """Ask Vault to open Screen tools and take a region screenshot."""
    request_screen_toolbar()
    return _write_flag(screen_shot_flag_path())


def consume_screen_shot_flag() -> bool:
    return _consume_flag(screen_shot_flag_path())
