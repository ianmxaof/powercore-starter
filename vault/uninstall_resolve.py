"""Resolve Uninstall click target for Vault Settings operator mode."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from vault.install_registry import install_roots
from vault.product_presence import HUB_PREINSTALLS


def resolve_uninstall_target(product_id: str) -> dict[str, str]:
    """Find a local uninstaller exe, or explain why Uninstall cannot run."""
    pid = (product_id or "").strip()
    if not pid:
        return {"kind": "none", "reason": "Missing product id."}
    if pid in HUB_PREINSTALLS:
        return {
            "kind": "blocked",
            "reason": "Hub modules stay with Vault — uninstall Vault instead of this row.",
        }

    for root in install_roots(pid):
        if not root.is_dir():
            continue
        # Bundled NSIS / electron-builder uninstallers
        for pattern in ("Uninstall*.exe", "uninstall*.exe", "Uninstall *.exe"):
            for cand in sorted(root.glob(pattern)):
                if cand.is_file():
                    return {"kind": "local", "path": str(cand.resolve())}
        # Nested one level (some electron layouts)
        for cand in sorted(root.glob("**/Uninstall*.exe")):
            if cand.is_file() and "node_modules" not in cand.parts:
                return {"kind": "local", "path": str(cand.resolve())}

    return {
        "kind": "none",
        "reason": f"No uninstaller found for {pid} on this machine.",
    }


def apply_uninstall_target(target: dict[str, Any]) -> None:
    """Launch local uninstaller when kind=local."""
    import os

    if str(target.get("kind") or "") != "local":
        return
    path = str(target.get("path") or "")
    if path:
        os.startfile(path)  # type: ignore[attr-defined]
