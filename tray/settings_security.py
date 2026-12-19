"""Security page for Vault Settings — local passcode."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Any, Callable

from tray.powercore_chrome import PC, ui_font


def build_security_page(
    parent: tk.Frame,
    *,
    wrap_labels: list[tk.Label],
    on_status: Callable[[str], None] | None = None,
    on_passcode_changed: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """Populate Security page. Returns widgets dict for refresh."""
    from vault import passcode as pc

    row = 0
    status_var = tk.StringVar(value="")

    def set_status(msg: str) -> None:
        status_var.set(msg)
        if callable(on_status):
            on_status(msg)

    def notify_changed() -> None:
        if callable(on_passcode_changed):
            on_passcode_changed()

    tk.Label(
        parent,
        text="Local passcode (optional)",
        bg=PC["bg"],
        fg=PC["fg"],
        font=ui_font(10, "bold"),
        anchor="w",
    ).grid(row=row, column=0, sticky="ew", padx=14, pady=(12, 2))
    row += 1
    pc_hint = tk.Label(
        parent,
        text="When set, the Secrets tab stays locked until you unlock this session.",
        bg=PC["bg"],
        fg=PC["muted"],
        font=ui_font(8),
        anchor="w",
        justify="left",
        wraplength=360,
    )
    pc_hint.grid(row=row, column=0, sticky="ew", padx=14, pady=(0, 6))
    wrap_labels.append(pc_hint)
    row += 1

    new_var = tk.StringVar()
    confirm_var = tk.StringVar()
    current_var = tk.StringVar()

    form = tk.Frame(parent, bg=PC["bg"])
    form.grid(row=row, column=0, sticky="ew", padx=14, pady=4)
    row += 1

    ttk.Label(form, text="New passcode", style="Muted.TLabel").grid(row=0, column=0, sticky="w")
    ttk.Entry(form, textvariable=new_var, show="•", style="PC.TEntry", width=28).grid(
        row=1, column=0, sticky="w", pady=(0, 6)
    )
    ttk.Label(form, text="Confirm", style="Muted.TLabel").grid(row=2, column=0, sticky="w")
    ttk.Entry(form, textvariable=confirm_var, show="•", style="PC.TEntry", width=28).grid(
        row=3, column=0, sticky="w", pady=(0, 6)
    )
    ttk.Label(form, text="Current (to change/remove)", style="Muted.TLabel").grid(
        row=4, column=0, sticky="w"
    )
    ttk.Entry(form, textvariable=current_var, show="•", style="PC.TEntry", width=28).grid(
        row=5, column=0, sticky="w", pady=(0, 6)
    )

    actions = tk.Frame(parent, bg=PC["bg"])
    actions.grid(row=row, column=0, sticky="w", padx=14, pady=(4, 8))
    row += 1

    state_lab = tk.Label(
        parent,
        text="",
        bg=PC["bg"],
        fg=PC["muted"],
        font=ui_font(8),
        anchor="w",
    )
    state_lab.grid(row=row, column=0, sticky="ew", padx=14, pady=(0, 4))
    row += 1

    def refresh_state() -> None:
        if pc.is_enabled():
            state_lab.configure(text="Passcode is set.")
        else:
            state_lab.configure(text="No passcode set.")

    def do_set() -> None:
        if pc.is_enabled() and not pc.verify_passcode(current_var.get()):
            set_status("Incorrect current passcode")
            return
        result = pc.set_passcode(new_var.get(), confirm_var.get())
        if not result.get("ok"):
            set_status(str(result.get("error") or "Could not set passcode"))
            return
        new_var.set("")
        confirm_var.set("")
        current_var.set("")
        set_status("Passcode set.")
        refresh_state()
        notify_changed()

    def do_remove() -> None:
        result = pc.remove_passcode(current_var.get())
        if not result.get("ok"):
            set_status(str(result.get("error") or "Could not remove passcode"))
            return
        current_var.set("")
        set_status("Passcode removed.")
        refresh_state()
        notify_changed()

    tk.Button(
        actions,
        text="Set passcode",
        command=do_set,
        bg=PC["overlay"],
        fg=PC["accent"],
        activebackground=PC["chrome_strong"],
        activeforeground=PC["accent"],
        relief="flat",
        borderwidth=0,
        font=ui_font(8, "bold"),
        padx=10,
        pady=4,
        cursor="hand2",
    ).pack(side="left", padx=(0, 6))
    tk.Button(
        actions,
        text="Remove passcode",
        command=do_remove,
        bg=PC["overlay"],
        fg=PC["fg"],
        activebackground=PC["chrome_strong"],
        activeforeground=PC["fg"],
        relief="flat",
        borderwidth=0,
        font=ui_font(8, "bold"),
        padx=10,
        pady=4,
        cursor="hand2",
    ).pack(side="left")

    status_lab = tk.Label(
        parent,
        textvariable=status_var,
        bg=PC["bg"],
        fg=PC["muted"],
        font=ui_font(8),
        anchor="w",
        justify="left",
        wraplength=360,
    )
    status_lab.grid(row=row, column=0, sticky="ew", padx=14, pady=(4, 8))
    wrap_labels.append(status_lab)
    row += 1

    # --- Auto-lock Secrets tab ---
    from vault.launch_prefs import load_launch_prefs, save_launch_prefs

    prefs = load_launch_prefs()
    auto_var = tk.BooleanVar(value=bool(prefs.get("secrets_auto_lock")))
    mins_var = tk.StringVar(value=str(int(prefs.get("secrets_auto_lock_minutes") or 15)))

    tk.Label(
        parent,
        text="Auto-lock Secrets",
        bg=PC["bg"],
        fg=PC["fg"],
        font=ui_font(10, "bold"),
        anchor="w",
    ).grid(row=row, column=0, sticky="ew", padx=14, pady=(12, 2))
    row += 1
    al_hint = tk.Label(
        parent,
        text="Opt-in. After idle minutes with Secrets unlocked, lock the tab again. Needs a passcode.",
        bg=PC["bg"],
        fg=PC["muted"],
        font=ui_font(8),
        anchor="w",
        justify="left",
        wraplength=360,
    )
    al_hint.grid(row=row, column=0, sticky="ew", padx=14, pady=(0, 6))
    wrap_labels.append(al_hint)
    row += 1

    al_row = tk.Frame(parent, bg=PC["bg"])
    al_row.grid(row=row, column=0, sticky="w", padx=14, pady=(0, 4))
    row += 1

    def _save_auto_lock(*_a: Any) -> None:
        try:
            mins = int((mins_var.get() or "15").strip())
        except ValueError:
            mins = 15
            mins_var.set("15")
        mins = max(1, min(120, mins))
        mins_var.set(str(mins))
        saved = save_launch_prefs(
            {
                **load_launch_prefs(),
                "secrets_auto_lock": bool(auto_var.get()),
                "secrets_auto_lock_minutes": mins,
            }
        )
        set_status(
            f"Auto-lock {'on' if saved.get('secrets_auto_lock') else 'off'}"
            f" · {saved.get('secrets_auto_lock_minutes')} min"
        )
        notify_changed()

    tk.Checkbutton(
        al_row,
        text="Lock Secrets after idle",
        variable=auto_var,
        command=_save_auto_lock,
        bg=PC["bg"],
        fg=PC["fg"],
        activebackground=PC["bg"],
        activeforeground=PC["fg"],
        selectcolor=PC["elevated"],
        font=ui_font(9),
        anchor="w",
    ).pack(side="left")
    tk.Label(al_row, text="Minutes", bg=PC["bg"], fg=PC["muted"], font=ui_font(8)).pack(
        side="left", padx=(16, 4)
    )
    mins_entry = ttk.Entry(al_row, textvariable=mins_var, width=5, style="PC.TEntry")
    mins_entry.pack(side="left")
    mins_entry.bind("<FocusOut>", _save_auto_lock)
    mins_entry.bind("<Return>", _save_auto_lock)

    more = tk.Label(
        parent,
        text="OpenRouter remote rotate needs OPENROUTER_MANAGEMENT_KEY in Vault.",
        bg=PC["bg"],
        fg=PC["muted"],
        font=ui_font(8),
        anchor="w",
        wraplength=360,
        justify="left",
    )
    more.grid(row=row, column=0, sticky="ew", padx=14, pady=(8, 16))
    wrap_labels.append(more)

    refresh_state()
    parent.columnconfigure(0, weight=1)
    return {"refresh_state": refresh_state, "status_var": status_var}
