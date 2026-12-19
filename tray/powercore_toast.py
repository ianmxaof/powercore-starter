"""Short-lived dark toast popups (PowerCore chrome). One at a time — PX-016."""

from __future__ import annotations

from typing import Any, Callable

try:
    import tkinter as tk
except ImportError as e:  # pragma: no cover
    raise SystemExit(f"tkinter required: {e}") from e

from tray.powercore_chrome import ui_font

_active: tk.Toplevel | None = None



def show_toast(
    parent: tk.Misc | None,
    *,
    title: str,
    body: str = "",
    colors: dict[str, str] | None = None,
    duration_ms: int = 6000,
    on_click: Callable[[], Any] | None = None,
) -> tk.Toplevel | None:
    """Show one dark toast near the bottom-right of ``parent`` (or the screen)."""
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
        # Labels cover most of the toast; without this, clicks on title/body are a no-op (PX-040).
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
