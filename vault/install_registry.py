"""Local installer / launch path registry for Vault Products Install ladder."""

from __future__ import annotations

import os
from pathlib import Path

# product_id -> (install dir names under %LOCALAPPDATA% / %LOCALAPPDATA%\Programs, launcher exe names)
_KNOWN: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "pc-notes": (("PC-Notes", "pc-notes"), ("pc-notes.exe", "PC-Notes.exe")),
    "prompt-library": (("Prompt Library", "prompt-library"), ("app.exe", "prompt-library.exe", "Prompt Library.exe")),
    "powerplayer": ((), ("PowerPlayer.exe",)),
}


def _local() -> Path:
    return Path(os.getenv("LOCALAPPDATA") or "")


def _addon_dir(product_id: str) -> Path:
    from vault.paths import powercore_root

    return powercore_root() / "addons" / product_id


def _newest_glob(directory: Path, pattern: str) -> Path | None:
    if not directory.is_dir():
        return None
    matches = sorted(directory.glob(pattern), key=lambda p: p.stat().st_mtime, reverse=True)
    for m in matches:
        if m.is_file():
            return m
    return None


def resolve_local_installer(product_id: str) -> Path | None:
    """Return a downloaded setup/msi for product_id when present in the add-on folder."""
    pid = (product_id or "").strip()
    if not pid:
        return None
    d = _addon_dir(pid)
    return _newest_glob(d, "*setup*.exe") or _newest_glob(d, "*.msi")


def install_roots(product_id: str) -> list[Path]:
    """Likely install directories used for Uninstall / Open detection."""
    pid = (product_id or "").strip()
    if not pid:
        return []
    local = _local()
    names = _KNOWN.get(pid, ((), ()))[0]
    roots: list[Path] = [_addon_dir(pid)]
    for name in names:
        roots.extend([local / name, local / "Programs" / name])
    roots.append(local / "PowerCore" / "bin")
    return [r for r in roots if r and str(r) not in (".", "")]


def resolve_launch_exe(product_id: str) -> Path | None:
    """Best-effort app executable for Open."""
    pid = (product_id or "").strip()
    exe_names = _KNOWN.get(pid, ((), ()))[1]
    for root in install_roots(pid):
        for name in exe_names:
            exe = root / name
            if exe.is_file() and "uninstall" not in exe.name.lower():
                return exe
    return None
