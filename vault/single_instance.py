"""Single-instance guard for the Vault tray window (Windows named mutex)."""

from __future__ import annotations

import ctypes
import sys
from typing import Any

# Must match tools/powercore-hub.ps1 Test-VaultTrayRunning / Open-VaultWindow.
VAULT_MUTEX_NAME = "Global\\PowerCoreVaultTray"

_mutex_handle: Any = None


def vault_tray_already_running() -> bool:
    """True when another process holds ``VAULT_MUTEX_NAME``."""
    if sys.platform != "win32":
        return False
    try:
        kernel32 = ctypes.windll.kernel32
        # OpenMutexW: only succeeds if the named mutex already exists.
        SYNCHRONIZE = 0x00100000
        handle = kernel32.OpenMutexW(SYNCHRONIZE, False, VAULT_MUTEX_NAME)
        if handle:
            kernel32.CloseHandle(handle)
            return True
        return False
    except Exception:
        return False


def try_acquire_vault_tray_mutex() -> bool:
    """Claim the Vault tray singleton. False if another instance owns it.

    The handle is kept process-wide until ``release_vault_tray_mutex`` (or exit).
    """
    global _mutex_handle
    if sys.platform != "win32":
        return True
    if _mutex_handle is not None:
        return True
    try:
        kernel32 = ctypes.windll.kernel32
        kernel32.SetLastError(0)
        handle = kernel32.CreateMutexW(None, False, VAULT_MUTEX_NAME)
        if not handle:
            return False
        ERROR_ALREADY_EXISTS = 183
        if kernel32.GetLastError() == ERROR_ALREADY_EXISTS:
            kernel32.CloseHandle(handle)
            return False
        _mutex_handle = handle
        return True
    except Exception:
        return False


def release_vault_tray_mutex() -> None:
    global _mutex_handle
    if sys.platform != "win32" or _mutex_handle is None:
        _mutex_handle = None
        return
    try:
        ctypes.windll.kernel32.CloseHandle(_mutex_handle)
    except Exception:
        pass
    _mutex_handle = None


def signal_existing_vault_tray() -> None:
    """Ask the running Vault to raise (disk flag, then daemon HTTP)."""
    from vault.ui_focus import request_show_vault

    try:
        request_show_vault()
    except Exception:
        pass
    try:
        import os
        import urllib.request

        base = (os.getenv("POWERCORE_VAULT_URL") or "http://127.0.0.1:18792").rstrip("/")
        req = urllib.request.Request(
            f"{base}/v1/ui/show-vault",
            data=b"{}",
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=2) as resp:
            resp.read()
    except Exception:
        pass
