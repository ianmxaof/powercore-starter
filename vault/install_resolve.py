"""Resolve Install click target: registry / local MSI/exe if present, else store URL.

Hard rule (Vault Products): after a local installer launch, the tray MUST wait for
completion when possible, confirm the outcome to the operator, and refresh the
Installed / Available lists from presence truth. See
`design/powercore-vault-install-feedback.md`.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any, Callable

STORE_BASE = "https://powercore.app"


def resolve_install_target(
    *,
    product_id: str,
    store_url: str,
    installer_path: str | None = None,
    has_artifact: bool = False,
    path_exists: Callable[[Path], bool] | None = None,
) -> dict[str, str]:
    """Prefer explicit path, then install_registry, else store product page.

    `has_artifact` is reserved; v1 still uses the product page for remote deliverables.
    """
    _ = has_artifact
    exists = path_exists or (lambda p: p.is_file() or p.is_dir())
    pid = (product_id or "").strip()

    candidates: list[str] = []
    raw = (installer_path or "").strip()
    if raw:
        candidates.append(raw)
    try:
        from vault.install_registry import resolve_local_installer

        reg = resolve_local_installer(pid)
        if reg is not None:
            candidates.append(str(reg))
    except Exception:
        pass

    seen: set[str] = set()
    for cand in candidates:
        if cand in seen:
            continue
        seen.add(cand)
        path = Path(cand).expanduser()
        try:
            path = path.resolve()
        except OSError:
            path = Path(cand)
        if exists(path):
            kind = "dir" if path.is_dir() else "local"
            return {"kind": kind, "path": str(path)}

    url = (store_url or "").strip()
    if not url:
        from vault.store_catalog import product_store_url_for_id

        url = product_store_url_for_id(pid)
    return {"kind": "url", "url": url}


def apply_install_target(target: dict[str, Any], *, wait: bool = False) -> int | None:
    """Launch local installer, open folder, or open URL.

    When ``wait`` is True and the target is a local ``.msi``, run
    ``msiexec /i`` synchronously and return its exit code (0 = success,
    1602 = user cancelled). Other local targets still use ``os.startfile``
    and return ``0`` after launch (no wait). URL / dir targets return ``None``.
    """
    import os
    import webbrowser

    kind = str(target.get("kind") or "")
    if kind in {"local", "dir"}:
        path = str(target.get("path") or "")
        if not path:
            return None
        if wait and kind == "local" and path.lower().endswith(".msi"):
            msi = Path(path)
            if not msi.is_file():
                raise OSError(f"Installer not found: {path}")
            # Never call bare msiexec — that opens the Windows Installer help dialog.
            return int(subprocess.call(["msiexec.exe", "/i", str(msi.resolve())]))
        os.startfile(path)  # type: ignore[attr-defined]
        return 0
    url = str(target.get("url") or STORE_BASE)
    webbrowser.open(url)
    return None
