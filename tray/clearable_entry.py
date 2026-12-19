"""Entry + accent × clear control (vault input hygiene — Phase 2 A3)."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Any, Callable

from tray.powercore_chrome import ui_font


def wrap_clearable_entry(
    parent: tk.Misc,
    textvariable: tk.StringVar,
    *,
    colors: dict[str, str],
    style: str = "PC.TEntry",
    width: int = 36,
    show: str = "",
    frame_style: str = "PC.TFrame",
) -> tuple[ttk.Frame, ttk.Entry, tk.Label]:
    """Pack Entry + accent × that clears the variable and refocuses."""
    fr = ttk.Frame(parent, style=frame_style)
    entry = ttk.Entry(
        fr, textvariable=textvariable, width=width, show=show, style=style
    )
    entry.pack(side="left", fill="x", expand=True)

    accent = colors.get("accent") or "#6366f1"
    muted = colors.get("muted") or "#71717a"
    bg = colors.get("elevated") or colors.get("bg") or "#18181b"

    clear_lbl = tk.Label(
        fr,
        text="\u00d7",
        fg=accent,
        bg=bg,
        cursor="hand2",
        font=ui_font(11, "bold"),
        padx=4,
    )
    clear_lbl.pack(side="right", padx=(4, 0))

    def _clear(_event: Any = None) -> None:
        textvariable.set("")
        try:
            entry.focus_set()
        except tk.TclError:
            pass

    def _enter(_e: Any = None) -> None:
        clear_lbl.configure(fg=colors.get("accent_hot") or accent)

    def _leave(_e: Any = None) -> None:
        # Dim when empty so the control does not shout on blank fields.
        clear_lbl.configure(fg=accent if (textvariable.get() or "").strip() else muted)

    clear_lbl.bind("<Button-1>", _clear)
    clear_lbl.bind("<Enter>", _enter)
    clear_lbl.bind("<Leave>", _leave)
    textvariable.trace_add("write", lambda *_: _leave())
    _leave()
    return fr, entry, clear_lbl


def attach_clear_to_entry(
    entry: ttk.Entry | tk.Entry,
    textvariable: tk.StringVar,
    *,
    colors: dict[str, str],
    parent: tk.Misc | None = None,
) -> tk.Label | None:
    """Add a trailing × beside an already-packed Entry (same parent)."""
    host = parent or entry.master
    if host is None:
        return None
    accent = colors.get("accent") or "#6366f1"
    muted = colors.get("muted") or "#71717a"
    bg = colors.get("elevated") or colors.get("bg") or "#18181b"
    clear_lbl = tk.Label(
        host,
        text="\u00d7",
        fg=accent,
        bg=bg,
        cursor="hand2",
        font=ui_font(11, "bold"),
        padx=2,
    )
    try:
        clear_lbl.pack(side="right", before=entry)  # type: ignore[arg-type]
    except (tk.TclError, TypeError):
        clear_lbl.pack(side="right", padx=(2, 0))

    def _clear(_event: Any = None) -> None:
        textvariable.set("")
        try:
            entry.focus_set()
        except tk.TclError:
            pass

    clear_lbl.bind("<Button-1>", _clear)
    textvariable.trace_add(
        "write",
        lambda *_: clear_lbl.configure(
            fg=accent if (textvariable.get() or "").strip() else muted
        ),
    )
    clear_lbl.configure(fg=accent if (textvariable.get() or "").strip() else muted)
    return clear_lbl
