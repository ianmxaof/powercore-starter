"""Windows taskbar / titlebar icon for Tk hosts (override python.exe glyph)."""

from __future__ import annotations

import ctypes
import sys
from pathlib import Path
from typing import Any, Sequence


def set_process_app_id(app_id: str = "PowerCore.Vault") -> bool:
    """Decouple this process from the python.exe AppUserModelID group."""
    if sys.platform != "win32":
        return False
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(str(app_id))
        return True
    except Exception:
        return False


def _toplevel_hwnd(window: Any) -> int | None:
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


def _load_icon(path: Path, size: int) -> int:
    """Load an HICON from an .ico via LoadImageW (0 on failure)."""
    IMAGE_ICON = 1
    LR_LOADFROMFILE = 0x0010
    user32 = ctypes.windll.user32
    user32.LoadImageW.restype = ctypes.c_void_p
    user32.LoadImageW.argtypes = [
        ctypes.c_void_p,
        ctypes.c_wchar_p,
        ctypes.c_uint,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_uint,
    ]
    handle = user32.LoadImageW(None, str(path), IMAGE_ICON, size, size, LR_LOADFROMFILE)
    return int(handle or 0)


def _send_wm_seticon(hwnd: int, ico: Path) -> list[int]:
    """Apply WM_SETICON; return HICON handles that must stay alive."""
    WM_SETICON = 0x0080
    ICON_SMALL = 0
    ICON_BIG = 1
    user32 = ctypes.windll.user32
    held: list[int] = []
    big = _load_icon(ico, 32)
    small = _load_icon(ico, 16)
    if big:
        user32.SendMessageW(hwnd, WM_SETICON, ICON_BIG, big)
        held.append(big)
    if small:
        user32.SendMessageW(hwnd, WM_SETICON, ICON_SMALL, small)
        held.append(small)
    return held


def resolve_brand_ico(brand_dir: Path, names: Sequence[str] | None = None) -> Path | None:
    for name in names or ("favicon.ico", "vault.ico", "hub.ico"):
        path = brand_dir / name
        if path.is_file():
            return path
    return None


def apply_tk_window_icon(
    window: Any,
    brand_dir: Path,
    *,
    names: Sequence[str] | None = None,
) -> bool:
    """Set titlebar + taskbar icon from design/brand/*.ico (best-effort)."""
    ico = resolve_brand_ico(brand_dir, names)
    if ico is None:
        return False

    ok = False
    try:
        window.iconbitmap(default=str(ico))
        ok = True
    except Exception:
        try:
            window.iconbitmap(str(ico))
            ok = True
        except Exception:
            pass

    # PNG ladder helps some Tk builds paint the titlebar when .ico alone fails.
    for png_name in ("icon-32.png", "vault-256.png", "hub-256.png", "icon-256.png"):
        png = brand_dir / png_name
        if not png.is_file():
            continue
        try:
            from PIL import Image, ImageTk

            img = Image.open(png).convert("RGBA")
            if max(img.size) > 64:
                img = img.resize((32, 32), Image.Resampling.LANCZOS)
            photo = ImageTk.PhotoImage(img)
            # Keep a strong ref on the window so Tk does not GC the image.
            photos = getattr(window, "_pc_icon_photos", None)
            if photos is None:
                photos = []
                setattr(window, "_pc_icon_photos", photos)
            photos.append(photo)
            window.iconphoto(True, photo)
            ok = True
            break
        except Exception:
            continue

    if sys.platform == "win32":
        hwnd = _toplevel_hwnd(window)
        if hwnd:
            held = _send_wm_seticon(hwnd, ico)
            if held:
                setattr(window, "_pc_hicons", held)
                ok = True

    return ok
