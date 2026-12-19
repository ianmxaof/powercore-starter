"""Detect whether known PowerCore products are present on this machine."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Callable

from vault.paths import powercore_root

# Stable labels for shelf rows.
PRODUCT_LABELS: dict[str, str] = {
    "vault": "Vault",
    "rotator": "Rotator",
    "ops-feeds": "Research Desk",
    "prompt-library": "Prompt Library",
    "ops-links": "Ops Links",
    "ops-library": "Ops Library",
    "scan": "Scan",
    "pc-notes": "PC-Notes",
    "text-expander": "Text Expander",
    "threat-monitor": "Threat Monitor",
    "search-answer": "Search Answer",
    "powerplayer": "PowerPlayer",
}

STORE_BASE = "https://powercore.app"

# Ships inside the Vault — never Uninstall.
HUB_PREINSTALLS = frozenset({"vault"})


def friendly_label(product_id: str) -> str:
    pid = (product_id or "").strip()
    return PRODUCT_LABELS.get(pid, pid)


def store_url(product_id: str) -> str:
    from vault.store_catalog import product_store_url_for_id

    return product_store_url_for_id(product_id)


def derive_action(
    *,
    owned: bool,
    installed: bool,
    operator_mode: bool | None = None,
) -> str:
    """Primary shell UX action: open | install | activate.

    Operator mode (POWERCORE_ENTITLEMENT_DEV): Install/Open without ownership.
    Retail: Activate when not owned.
    """
    if operator_mode is None:
        from vault.entitlements import dev_mode

        operator_mode = dev_mode()
    if operator_mode:
        return "open" if installed else "install"
    if owned and installed:
        return "open"
    if owned and not installed:
        return "install"
    return "activate"


def can_uninstall(product_id: str, *, installed: bool) -> bool:
    """Hub modules stay in the tray; other installed products may offer Uninstall."""
    pid = (product_id or "").strip()
    if not pid or not installed:
        return False
    if pid in HUB_PREINSTALLS:
        return False
    return True


def derive_row_actions(
    *,
    owned: bool,
    installed: bool,
    product_id: str,
    operator_mode: bool | None = None,
) -> list[str]:
    """Ordered button labels for a Settings row (primary first)."""
    if operator_mode is None:
        from vault.entitlements import dev_mode

        operator_mode = dev_mode()
    pid = (product_id or "").strip()
    primary = derive_action(owned=owned, installed=installed, operator_mode=operator_mode)
    actions = [primary]
    # Ownership is separate from on-disk install — keep Activate when not owned
    # (pre-store SKUs like Threat Monitor grant locally; store SKUs open checkout).
    if not owned and "activate" not in actions:
        actions.append("activate")
    if operator_mode:
        if installed and can_uninstall(pid, installed=True) and "uninstall" not in actions:
            actions.append("uninstall")
    return actions



def _env_installed_ids() -> set[str]:
    raw = (os.getenv("POWERCORE_INSTALLED_PRODUCTS") or "").strip()
    if not raw:
        return set()
    return {p.strip() for p in raw.split(",") if p.strip()}


def _path_exists(path: Path) -> bool:
    try:
        return path.is_file() or path.is_dir()
    except OSError:
        return False



def powercore_local_bin_exe(launcher_name: str) -> Path:
    """Path for product-template MSI payloads under %LOCALAPPDATA%\\PowerCore\\bin\\."""
    local = Path(os.getenv("LOCALAPPDATA") or "")
    return local / "PowerCore" / "bin" / launcher_name


def _detect_powercore_msi_launcher(launcher_name: str) -> bool:
    """True when an MSI (or install-dev) drop exists in the shared PowerCore bin dir."""
    name = (launcher_name or "").strip()
    if not name or name in (".", "..") or "/" in name or "\\" in name:
        return False
    return _path_exists(powercore_local_bin_exe(name))


# product_id → frozen launcher filename dropped by packaging/product-template MSI
_POWERCORE_BIN_LAUNCHERS: dict[str, str] = {
    "powerplayer": "PowerPlayer.exe",
}



def _detect_addon(product_id: str) -> Callable[[], bool]:
    """Add-ons count as installed when their folder exists or the install registry finds a launcher."""

    def detect() -> bool:
        from vault.install_registry import resolve_launch_exe

        if _path_exists(powercore_root() / "addons" / product_id):
            return True
        launcher = _POWERCORE_BIN_LAUNCHERS.get(product_id)
        if launcher and _detect_powercore_msi_launcher(launcher):
            return True
        return resolve_launch_exe(product_id) is not None

    return detect


_DETECTORS: dict[str, Callable[[], bool]] = {
    "vault": lambda: True,
    **{
        pid: _detect_addon(pid)
        for pid in ("rotator", "ops-feeds", "prompt-library", "pc-notes", "text-expander", "threat-monitor", "powerplayer")
    },
}


def is_installed(product_id: str) -> bool:
    """Return True when the product appears present on this OS."""
    pid = (product_id or "").strip()
    if not pid:
        return False
    if pid in _env_installed_ids():
        return True
    fn = _DETECTORS.get(pid)
    if fn is None:
        return False
    try:
        return bool(fn())
    except Exception:
        return False


def list_installed(known_ids: list[str] | None = None) -> list[str]:
    """Return sorted product_ids detected as installed."""
    ids = known_ids if known_ids is not None else list(_DETECTORS.keys())
    env_extra = _env_installed_ids()
    found = {pid for pid in ids if is_installed(pid)}
    found |= env_extra
    return sorted(found)


def known_detector_ids() -> list[str]:
    return sorted(_DETECTORS.keys())
