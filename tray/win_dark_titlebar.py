"""Apply Windows immersive dark title bar to a Tk / Win32 HWND."""

from __future__ import annotations

import ctypes
import sys
from typing import Any


def apply_dark_titlebar(window: Any, *, dark: bool = True) -> bool:
    """Best-effort DWM dark mode for the OS title bar (Win10 1809+ / Win11)."""
    if sys.platform != "win32":
        return False
    try:
        window.update_idletasks()
        hwnd = int(window.winfo_id())
        # Tk wraps the real toplevel; walk to root owner when needed.
        get_parent = ctypes.windll.user32.GetParent
        parent = get_parent(hwnd)
        if parent:
            hwnd = parent

        dwm = ctypes.windll.dwmapi
        value = ctypes.c_int(1 if dark else 0)
        # 20 = DWMWA_USE_IMMERSIVE_DARK_MODE (Win10 20H1+)
        # 19 = older undocumented attribute used on some builds
        for attr in (20, 19):
            hr = dwm.DwmSetWindowAttribute(
                hwnd,
                attr,
                ctypes.byref(value),
                ctypes.sizeof(value),
            )
            if hr == 0:
                return True
        return False
    except Exception:
        return False
