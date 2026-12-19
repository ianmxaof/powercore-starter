"""Launch installed PowerCore apps (daemon + Vault + Hub share this path).

Never opens a folder in Explorer. Prefer raise-existing over a second instance.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any


def _win_hidden_flags() -> int:
    """Flags so PowerPlayer never flashes a console / Windows Terminal."""
    if sys.platform != "win32":
        return 0
    return (
        int(getattr(subprocess, "CREATE_NO_WINDOW", 0))
        | int(getattr(subprocess, "DETACHED_PROCESS", 0))
        | int(getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
    )



def _popen_hidden(argv: list[str], *, cwd: str | Path) -> bool:
    """Start argv without a console window (Windows) and without inheriting stdio."""
    kwargs: dict[str, Any] = {
        "cwd": str(cwd),
        "shell": False,
        "close_fds": True,
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }
    flags = _win_hidden_flags()
    if flags:
        kwargs["creationflags"] = flags
    try:
        subprocess.Popen(argv, **kwargs)
        return True
    except OSError:
        return False



def launch_product(product_id: str) -> bool:
    """Start or raise an installed add-on. False when it is not installed (caller opens its product page)."""
    pid = (product_id or "").strip()
    if not pid:
        return False

    if pid == "vault":
        return True

    from vault.install_registry import resolve_launch_exe

    exe = resolve_launch_exe(pid)
    if exe is not None and exe.is_file():
        return _raise_or_start(exe)
    return False



def _raise_or_start(exe: Path, *, extra_args: list[str] | None = None) -> bool:
    """If this exe is already running, raise it; otherwise start one instance.

    Never spawn a second process just to deliver ``extra_args`` (e.g. ``--top``).
    That path created 2–3 Notes/PowerPlayer windows when tray Open was clicked
    repeatedly before single-instance IPC was ready. Pinning flags belong on the
    first start only; a running instance is raised as-is.
    """
    resolved = exe.resolve()
    extras = list(extra_args or [])
    if _raise_existing(resolved):
        return True
    return _popen_hidden([str(resolved), *extras], cwd=resolved.parent)


def _raise_existing(exe: Path) -> bool:
    """Find a process whose exe matches and bring its main window forward."""
    try:
        import psutil
    except ImportError:
        return False

    target = str(exe).lower()
    matched_pids: list[int] = []
    for proc in psutil.process_iter(["pid", "exe"]):
        try:
            pexe = proc.info.get("exe") or ""
            if pexe and str(Path(pexe).resolve()).lower() == target:
                matched_pids.append(int(proc.info["pid"]))
        except (psutil.Error, OSError, TypeError, ValueError):
            continue

    if not matched_pids:
        return False

    # Prefer raising the oldest instance; leave extras alone (caller may kill later).
    pid = min(matched_pids)
    return _raise_pid_main_window(pid)


def _raise_pid_main_window(pid: int) -> bool:
    if sys.platform != "win32":
        return True
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        found: list[int] = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def enum_cb(hwnd: int, _lparam: int) -> bool:
            if not user32.IsWindowVisible(hwnd):
                return True
            proc_id = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(proc_id))
            if int(proc_id.value) == pid:
                # Skip owned tool windows with no title when a titled one exists.
                length = user32.GetWindowTextLengthW(hwnd)
                if length > 0 or not found:
                    found.append(int(hwnd))
            return True

        user32.EnumWindows(enum_cb, 0)
        if not found:
            return True  # process lives; nothing to raise

        hwnd = found[0]
        SW_RESTORE = 9
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)
        user32.ShowWindow(hwnd, 5)  # SW_SHOW
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
        return True
    except Exception:
        return True


