"""Toast notifications: Windows notification center first, dark in-app popup as fallback."""

from __future__ import annotations

import os
import sys
import webbrowser
from pathlib import Path
from typing import Any, Callable

try:
    import tkinter as tk
except ImportError as e:  # pragma: no cover
    raise SystemExit(f"tkinter required: {e}") from e

from tray.powercore_chrome import ui_font

_active: tk.Toplevel | None = None
_toaster: Any = None

APP_ID = "PowerCore.Vault"
APP_NAME = "PowerCore Vault"
_ICON = Path(__file__).resolve().parents[1] / "design" / "brand" / "vault.ico"


def _native_enabled() -> bool:
    if sys.platform != "win32":
        return False
    return os.environ.get("POWERCORE_TOAST_NATIVE", "").strip().lower() not in ("0", "false", "off", "no")


def _app_id() -> str:
    return os.environ.get("POWERCORE_TOAST_APP_ID", "").strip() or APP_ID


def _get_toaster() -> Any:
    """One toaster per process; registers the app name + icon for the current user if missing."""
    global _toaster
    if _toaster is not None:
        return _toaster
    import winreg

    from windows_toasts import InteractableWindowsToaster
    from windows_toasts.register_hkey_aumid import register_hkey

    app_id = _app_id()
    try:
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf"Software\Classes\AppUserModelId\{app_id}"))
    except FileNotFoundError:
        register_hkey(app_id, APP_NAME, _ICON if _ICON.is_file() else None)
    _toaster = InteractableWindowsToaster(APP_NAME, app_id)
    return _toaster


def _show_native(
    parent: tk.Misc | None,
    title: str,
    body: str,
    duration_ms: int,
    url: str | None,
    on_click: Callable[[], Any] | None,
) -> bool:
    try:
        from windows_toasts import Toast, ToastDuration

        toast = Toast([(title or "Notice")[:80]] + ([body[:200]] if body else []))
        if duration_ms > 10_000:
            toast.duration = ToastDuration.Long
        if url:
            # Protocol activation: Windows opens the link itself, even after Vault exits.
            toast.launch_action = url
        elif on_click is not None:
            def _activated(_args: Any) -> None:
                if parent is not None:
                    parent.after(0, on_click)
                else:
                    on_click()

            toast.on_activated = _activated
        _get_toaster().show_toast(toast)
        return True
    except Exception:  # noqa: BLE001 - missing package, old Windows, notifications off: use the popup
        return False


def show_toast(
    parent: tk.Misc | None,
    *,
    title: str,
    body: str = "",
    colors: dict[str, str] | None = None,
    duration_ms: int = 6000,
    on_click: Callable[[], Any] | None = None,
    url: str | None = None,
) -> tk.Toplevel | None:
    """Show a Windows notification; fall back to one dark popup near the bottom-right of the screen.

    ``url`` opens on click. ``POWERCORE_TOAST_NATIVE=0`` forces the in-app popup.
    Returns the popup window, or None when Windows showed it.
    """
    if _native_enabled() and _show_native(parent, title, body, duration_ms, url, on_click):
        return None
    if url and on_click is None:
        on_click = lambda: webbrowser.open(url)  # noqa: E731
    return _show_popup(parent, title=title, body=body, colors=colors, duration_ms=duration_ms, on_click=on_click)


def _show_popup(
    parent: tk.Misc | None,
    *,
    title: str,
    body: str = "",
    colors: dict[str, str] | None = None,
    duration_ms: int = 6000,
    on_click: Callable[[], Any] | None = None,
) -> tk.Toplevel | None:
    global _active
    pc = colors or {
        "bg": "#0b0f14",
        "elevated": "#151b24",
        "fg": "#e2e8f0",
        "muted": "#94a3b8",
        "accent": "#38bdf8",
        "border": "#1e293b",
    }
    try:
        root = parent.winfo_toplevel() if parent is not None else tk._get_default_root()  # type: ignore[attr-defined]
    except Exception:
        root = None
    if root is None:
        return None

    if _active is not None:
        try:
            _active.destroy()
        except tk.TclError:
            pass
        _active = None

    win = tk.Toplevel(root)
    _active = win
    win.overrideredirect(True)
    win.attributes("-topmost", True)
    win.configure(bg=pc.get("border") or "#1e293b")

    outer = tk.Frame(win, bg=pc.get("elevated") or pc["bg"], highlightthickness=0)
    outer.pack(fill="both", expand=True, padx=1, pady=1)

    accent = tk.Frame(outer, bg=pc.get("accent") or "#38bdf8", width=3, highlightthickness=0)
    accent.pack(side="left", fill="y")

    content = tk.Frame(outer, bg=pc.get("elevated") or pc["bg"], highlightthickness=0)
    content.pack(side="left", fill="both", expand=True, padx=10, pady=8)

    tk.Label(
        content,
        text=(title or "Notice")[:80],
        bg=pc.get("elevated") or pc["bg"],
        fg=pc["fg"],
        font=ui_font(10, "bold"),
        anchor="w",
    ).pack(anchor="w")
    if body:
        tk.Label(
            content,
            text=body[:200],
            bg=pc.get("elevated") or pc["bg"],
            fg=pc.get("muted") or pc["fg"],
            font=ui_font(9),
            anchor="w",
            justify="left",
            wraplength=280,
        ).pack(anchor="w", pady=(2, 0))

    def _close(_e=None) -> None:
        global _active
        try:
            win.destroy()
        except tk.TclError:
            pass
        if _active is win:
            _active = None

    def _click(_e=None) -> None:
        if callable(on_click):
            try:
                on_click()
            except Exception:
                pass
        _close()

    def _bind_tree(w: tk.Misc) -> None:
        # Labels cover most of the toast; without this, clicks on title/body are a no-op.
        w.bind("<Button-1>", _click)
        if on_click is not None:
            try:
                w.configure(cursor="hand2")
            except tk.TclError:
                pass
        for child in w.winfo_children():
            _bind_tree(child)

    _bind_tree(win)

    win.update_idletasks()
    tw = max(260, win.winfo_reqwidth())
    th = max(56, win.winfo_reqheight())
    # Always pin to the primary screen's lower-right (Hub balloon zone) —
    # never relative to Vault, which may be glass-hidden or off-screen.
    try:
        sw = int(win.winfo_screenwidth())
        sh = int(win.winfo_screenheight())
    except tk.TclError:
        sw, sh = 1280, 720
    x = sw - tw - 24
    y = sh - th - 72
    win.geometry(f"{tw}x{th}+{max(8, x)}+{max(8, y)}")
    win.attributes("-topmost", True)
    win.after(max(1500, int(duration_ms)), _close)
    return win
