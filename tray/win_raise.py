"""Raise / restore a Tk toplevel on Windows (minimized → visible + foreground)."""

from __future__ import annotations

import ctypes
import sys
from typing import Any


def toplevel_hwnd(window: Any) -> int | None:
    """Resolve the Win32 HWND for a Tk toplevel (walk past the frame wrapper)."""
    if sys.platform != "win32":
        return None
    try:
        window.update_idletasks()
        hwnd = int(window.winfo_id())
        get_parent = ctypes.windll.user32.GetParent
        parent = get_parent(hwnd)
        if parent:
            hwnd = parent
        return hwnd
    except Exception:
        return None


def raise_toplevel(window: Any, *, keep_topmost: bool = False) -> bool:
    """Restore if minimized/withdrawn, then bring to the front. Best-effort.

    keep_topmost=True leaves -topmost on (Vault Pin). Otherwise a short topmost
    pulse is cleared so stacking returns to normal.
    """
    ok = False
    try:
        window.deiconify()
        try:
            window.state("normal")
        except Exception:
            pass
        window.lift()
        # Brief topmost pulse helps when another process owns the foreground.
        try:
            window.attributes("-topmost", True)
            if not keep_topmost:
                window.after(80, lambda: _clear_topmost(window))
        except Exception:
            pass
        window.focus_force()
        ok = True
    except Exception:
        pass

    if sys.platform != "win32":
        return ok

    hwnd = toplevel_hwnd(window)
    if not hwnd:
        return ok

    try:
        user32 = ctypes.windll.user32
        SW_RESTORE = 9
        SW_SHOW = 5
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)
        else:
            user32.ShowWindow(hwnd, SW_SHOW)
        _force_foreground(hwnd)
        ok = True
    except Exception:
        pass
    return ok


def _clear_topmost(window: Any) -> None:
    try:
        window.attributes("-topmost", False)
    except Exception:
        pass


def _force_foreground(hwnd: int) -> None:
    """SetForegroundWindow with AttachThreadInput fallback (Windows focus rules)."""
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    try:
        if user32.SetForegroundWindow(hwnd):
            return
    except Exception:
        pass
    try:
        fg = user32.GetForegroundWindow()
        if not fg or fg == hwnd:
            user32.BringWindowToTop(hwnd)
            return
        this_tid = kernel32.GetCurrentThreadId()
        fg_tid = user32.GetWindowThreadProcessId(fg, None)
        attached = False
        if fg_tid and fg_tid != this_tid:
            attached = bool(user32.AttachThreadInput(this_tid, fg_tid, True))
        try:
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
        finally:
            if attached:
                user32.AttachThreadInput(this_tid, fg_tid, False)
    except Exception:
        try:
            user32.BringWindowToTop(hwnd)
        except Exception:
            pass
