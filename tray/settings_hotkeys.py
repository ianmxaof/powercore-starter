"""Vault Settings → Hotkeys page."""

from __future__ import annotations

from typing import Any, Callable

try:
    import tkinter as tk
    from tkinter import ttk
except ImportError as e:  # pragma: no cover
    raise SystemExit(f"tkinter required: {e}") from e

from tray.powercore_chrome import ui_font
from vault.hotkeys_status import read_hotkeys_status
from vault.hotkeys_store import (
    ACTION_CATALOG,
    binding_conflict,
    empty_hotkeys,
    format_binding,
    load_hotkeys,
    save_hotkeys,
)


def build_hotkeys_page(
    parent: tk.Misc,
    *,
    colors: dict[str, str],
    on_changed: Callable[[], Any] | None = None,
) -> tk.Frame:
    pc = colors
    root = tk.Frame(parent, bg=pc["bg"], highlightthickness=0)

    tk.Label(
        root,
        text="Global hotkeys",
        bg=pc["bg"],
        fg=pc["fg"],
        font=ui_font(11, "bold"),
        anchor="w",
    ).pack(anchor="w", padx=8, pady=(8, 2))
    tk.Label(
        root,
        text="Hub registers Vincent (and Show Vault) combo keys from this file. "
        "If a chord is taken by Windows, record another, then restart PowerCore Hub. "
        "Win×2 and other listed actions are saved here for later; Hub does not bind them yet.",
        bg=pc["bg"],
        fg=pc["muted"],
        font=ui_font(8),
        wraplength=420,
        justify="left",
        anchor="w",
    ).pack(anchor="w", padx=8, pady=(0, 8))

    reg = read_hotkeys_status()
    if reg:
        ok = bool(reg.get("ok"))
        detail = str(reg.get("detail") or "").strip() or ("Registered." if ok else "Not registered.")
        reg_fg = pc.get("ok", "#4ade80") if ok else pc.get("danger", "#fb7185")
        tk.Label(
            root,
            text=f"Hub: {detail}",
            bg=pc["bg"],
            fg=reg_fg,
            font=ui_font(8, "bold"),
            wraplength=420,
            justify="left",
            anchor="w",
        ).pack(anchor="w", padx=8, pady=(0, 8))
    else:
        tk.Label(
            root,
            text="Hub: no register status yet — start PowerCore Hub to bind Alt+Space.",
            bg=pc["bg"],
            fg=pc["muted"],
            font=ui_font(8),
            wraplength=420,
            justify="left",
            anchor="w",
        ).pack(anchor="w", padx=8, pady=(0, 8))

    state = {"data": load_hotkeys(), "recording": None}

    rows = tk.Frame(root, bg=pc["bg"])
    rows.pack(fill="both", expand=True, padx=8, pady=4)
    status = tk.Label(root, text="", bg=pc["bg"], fg=pc["muted"], font=ui_font(8), anchor="w")
    status.pack(anchor="w", padx=8, pady=(4, 8))

    binding_labels: dict[str, tk.Label] = {}

    def _refresh_labels() -> None:
        bindings = state["data"].get("bindings") or {}
        for action_id, lab in binding_labels.items():
            lab.configure(text=format_binding(bindings.get(action_id)))

    def _persist() -> None:
        state["data"] = save_hotkeys(state["data"])
        _refresh_labels()
        if on_changed:
            on_changed()

    def _set_binding(action_id: str, binding: dict[str, Any] | None) -> None:
        bindings = dict(state["data"].get("bindings") or {})
        if binding is None:
            bindings.pop(action_id, None)
            if action_id == "quick_ask.focus":
                bindings[action_id] = empty_hotkeys()["bindings"]["quick_ask.focus"]
        else:
            conflict = binding_conflict(bindings, action_id, binding)
            if conflict:
                status.configure(
                    text=f"Conflicts with {conflict} — clear that first.",
                    fg=pc.get("danger", "#fb7185"),
                )
                return
            bindings[action_id] = binding
        state["data"] = {"version": 1, "bindings": bindings}
        status.configure(text="Saved.", fg=pc["ok"] if "ok" in pc else pc["muted"])
        _persist()

    def _start_record(action_id: str) -> None:
        state["recording"] = action_id
        status.configure(
            text=f"Recording for {action_id}… press a combo, or tap the same key twice. Esc cancels.",
            fg=pc["warn"] if "warn" in pc else pc["muted"],
        )
        root.focus_set()

    def _on_key(event: tk.Event) -> None:
        action_id = state.get("recording")
        if not action_id:
            return
        if event.keysym in ("Escape",):
            state["recording"] = None
            status.configure(text="Cancelled.", fg=pc["muted"])
            return
        key = (event.keysym or "").lower()
        if key in ("shift_l", "shift_r", "control_l", "control_r", "alt_l", "alt_r", "win_l", "win_r"):
            # Wait for a non-modifier key, unless double-tap Win
            if key in ("win_l", "win_r"):
                prev = state.get("_tap")
                now = event.time
                if prev and prev.get("key") == key and now - prev.get("t", 0) <= 350:
                    state["_tap"] = None
                    state["recording"] = None
                    _set_binding(action_id, {"kind": "double_tap", "key": "lwin", "window_ms": 350})
                    return
                state["_tap"] = {"key": key, "t": now}
            return
        mods = []
        if event.state & 0x4:
            mods.append("ctrl")
        if event.state & 0x20000 or event.state & 0x8:
            mods.append("alt")
        if event.state & 0x1:
            mods.append("shift")
        key_norm = "space" if key in ("space",) else key
        if len(key_norm) == 1:
            key_norm = key_norm.lower()
        state["recording"] = None
        state["_tap"] = None
        _set_binding(action_id, {"kind": "combo", "mods": mods, "key": key_norm})

    root.bind("<KeyPress>", _on_key)

    for action_id, label in ACTION_CATALOG:
        row = tk.Frame(rows, bg=pc["bg"])
        row.pack(fill="x", pady=3)
        tk.Label(
            row, text=label, bg=pc["bg"], fg=pc["fg"], font=ui_font(9), anchor="w", width=36
        ).pack(side="left")
        lab = tk.Label(
            row,
            text=format_binding((state["data"].get("bindings") or {}).get(action_id)),
            bg=pc["elevated"],
            fg=pc["accent"],
            font=ui_font(9, "bold"),
            padx=8,
            pady=2,
            width=14,
            anchor="w",
        )
        lab.pack(side="left", padx=(4, 8))
        binding_labels[action_id] = lab
        tk.Button(
            row,
            text="Record",
            command=lambda a=action_id: _start_record(a),
            bg=pc["overlay"],
            fg=pc["fg"],
            relief="flat",
            font=ui_font(8),
            cursor="hand2",
        ).pack(side="left", padx=2)
        tk.Button(
            row,
            text="Clear",
            command=lambda a=action_id: _set_binding(a, None),
            bg=pc["overlay"],
            fg=pc["muted"],
            relief="flat",
            font=ui_font(8),
            cursor="hand2",
        ).pack(side="left", padx=2)

    def _reset_all() -> None:
        state["data"] = empty_hotkeys()
        _persist()
        status.configure(text="Defaults restored.", fg=pc["muted"])

    tk.Button(
        root,
        text="Reset all to defaults",
        command=_reset_all,
        bg=pc["overlay"],
        fg=pc["fg"],
        relief="flat",
        font=ui_font(8, "bold"),
        cursor="hand2",
        padx=10,
        pady=4,
    ).pack(anchor="w", padx=8, pady=(8, 12))

    return root
