"""PowerCore Chrome dropdown — Hub-tray-matched popover (never OS-white lists).

ttk.Combobox on Windows always paints a system ListBox popdown. Every PowerCore
product must use this widget (or an equivalent styled to the same tokens) for
select menus instead.

Visual contract (matches Hub ContextMenuStrip / PowerCoreMenuRendererV4):
  - surface ``elevated`` (#121214), 1px ``chrome`` border
  - item text ``fg``, hover ``menu_hover`` + accent text
  - Brand UI font 9 (Inter-class), sharp corners, no system chrome
"""

from __future__ import annotations

from typing import Any, Callable, Sequence

try:
    import tkinter as tk
    from tkinter import ttk
except ImportError as e:  # pragma: no cover
    raise SystemExit(f"tkinter required: {e}") from e

from tray.powercore_chrome import PC as _PC_DEFAULT, ui_font
from tray.powercore_chrome_widgets import PowerCoreChromeScrollbar

_MAX_VISIBLE = 12
_ROW_H = 26


class PowerCoreChromeDropdown(ttk.Frame):
    """Combobox-shaped field that opens a Hub-styled popup list."""

    def __init__(
        self,
        master: tk.Misc,
        *,
        textvariable: tk.Variable | None = None,
        values: Sequence[str] | None = None,
        width: int = 20,
        colors: dict[str, str] | None = None,
        state: str = "readonly",
        style: str = "PC.TFrame",  # noqa: ARG002 — accepted for Combobox API compat
        **_kwargs: Any,
    ) -> None:
        super().__init__(master, style=style if style.endswith(".TFrame") else "PC.TFrame")
        self._pc = dict(_PC_DEFAULT)
        if colors:
            self._pc.update(colors)
        self._values: list[str] = [str(v) for v in (values or [])]
        self._var = textvariable if textvariable is not None else tk.StringVar(value="")
        self._state = "readonly"
        self._popup: tk.Toplevel | None = None
        self._listbox: tk.Listbox | None = None
        self._select_handlers: list[Callable[[tk.Event | None], Any]] = []
        self._width_chars = max(4, int(width))

        shell = tk.Frame(
            self,
            bg=self._pc["elevated"],
            highlightthickness=1,
            highlightbackground=self._pc["chrome"],
            highlightcolor=self._pc["accent"],
            bd=0,
        )
        shell.pack(fill="both", expand=True)
        self._shell = shell

        self._entry = tk.Entry(
            shell,
            textvariable=self._var,
            bg=self._pc["elevated"],
            fg=self._pc["fg"],
            insertbackground=self._pc["fg"],
            relief="flat",
            bd=0,
            font=ui_font(9),
            highlightthickness=0,
            width=self._width_chars,
        )
        self._entry.pack(side="left", fill="both", expand=True, padx=(6, 0), pady=3)

        self._arrow = tk.Label(
            shell,
            text="▾",
            bg=self._pc["elevated"],
            fg=self._pc["muted"],
            font=ui_font(9),
            padx=6,
            cursor="hand2",
        )
        self._arrow.pack(side="right", fill="y")

        self._arrow.bind("<Button-1>", self._on_toggle)
        self._entry.bind("<Button-1>", self._on_entry_click)
        self._entry.bind("<Down>", self._on_toggle)
        self._entry.bind("<Alt-Down>", self._on_toggle)
        self._entry.bind("<Escape>", lambda _e: self._close_popup())
        self._entry.bind("<Return>", self._on_entry_return)
        self._entry.bind("<FocusIn>", lambda _e: self._shell.configure(highlightbackground=self._pc["accent"]))
        self._entry.bind("<FocusOut>", self._on_entry_focus_out)

        self.configure(state=state)

    # --- Combobox-compatible surface -------------------------------------------------

    def configure(self, cnf: Any = None, **kw: Any) -> Any:  # type: ignore[override]
        if cnf and isinstance(cnf, dict):
            kw = {**cnf, **kw}
        if "values" in kw:
            self._values = [str(v) for v in (kw.pop("values") or [])]
            if self._popup and self._listbox:
                self._fill_listbox(self._listbox)
        if "state" in kw:
            self._apply_state(str(kw.pop("state")))
        if "textvariable" in kw:
            self._var = kw.pop("textvariable")
            self._entry.configure(textvariable=self._var)
        if "width" in kw:
            self._width_chars = max(4, int(kw.pop("width")))
            self._entry.configure(width=self._width_chars)
        if kw or cnf is not None:
            return super().configure(cnf, **kw)
        return None

    config = configure  # noqa: A003 — ttk alias

    def bind(self, sequence: str | None = None, func: Any = None, add: Any = None) -> Any:  # type: ignore[override]
        if sequence == "<<ComboboxSelected>>" and func is not None:
            self._select_handlers.append(func)
            return None
        # Forward field events to the inner Entry (Combobox-compatible).
        if sequence in (
            "<FocusOut>",
            "<FocusIn>",
            "<Key>",
            "<KeyRelease>",
            "<Return>",
            "<Escape>",
        ):
            return self._entry.bind(sequence, func, add)
        return super().bind(sequence, func, add)

    def get(self) -> str:
        return str(self._var.get())

    def set(self, value: str) -> None:
        self._var.set(value)

    def cget(self, key: str) -> Any:  # type: ignore[override]
        if key == "values":
            return tuple(self._values)
        if key == "state":
            return self._state
        if key == "textvariable":
            return self._var
        return super().cget(key)

    # --- internals -------------------------------------------------------------------

    def _apply_state(self, state: str) -> None:
        st = (state or "readonly").strip().lower()
        if st not in ("readonly", "disabled", "normal"):
            st = "readonly"
        self._state = st
        if st == "disabled":
            self._entry.configure(state="disabled", disabledbackground=self._pc["elevated"], disabledforeground=self._pc["subtle"])
            self._arrow.configure(fg=self._pc["subtle"], cursor="arrow")
            self._close_popup()
        elif st == "readonly":
            self._entry.configure(state="readonly", readonlybackground=self._pc["elevated"], fg=self._pc["fg"])
            self._arrow.configure(fg=self._pc["muted"], cursor="hand2")
        else:
            self._entry.configure(state="normal", fg=self._pc["fg"])
            self._arrow.configure(fg=self._pc["muted"], cursor="hand2")

    def _on_entry_click(self, event: tk.Event) -> str | None:
        if self._state == "disabled":
            return "break"
        if self._state == "readonly":
            self._on_toggle(event)
            return "break"
        return None

    def _on_entry_return(self, _event: tk.Event | None = None) -> str | None:
        if self._popup:
            self._commit_list_selection()
            return "break"
        return None

    def _on_entry_focus_out(self, _event: tk.Event | None = None) -> None:
        self._shell.configure(highlightbackground=self._pc["chrome"])
        # Delay so listbox click can register before dismiss.
        self.after(150, self._maybe_close_on_focus_loss)

    def _maybe_close_on_focus_loss(self) -> None:
        if not self._popup:
            return
        try:
            focus = self.focus_get()
        except tk.TclError:
            focus = None
        if focus is None:
            self._close_popup()
            return
        if focus == self._entry or focus == self._listbox or focus == self._popup:
            return
        if self._popup and str(focus).startswith(str(self._popup)):
            return
        self._close_popup()

    def _on_toggle(self, _event: tk.Event | None = None) -> str | None:
        if self._state == "disabled":
            return "break"
        if self._popup:
            self._close_popup()
        else:
            self._open_popup()
        return "break"

    def _fill_listbox(self, lb: tk.Listbox) -> None:
        lb.delete(0, tk.END)
        current = str(self._var.get())
        sel_idx = 0
        for i, label in enumerate(self._values):
            lb.insert(tk.END, label)
            if label == current:
                sel_idx = i
        if self._values:
            lb.selection_clear(0, tk.END)
            lb.selection_set(sel_idx)
            lb.activate(sel_idx)
            lb.see(sel_idx)

    def _open_popup(self) -> None:
        if self._popup is not None:
            return
        if not self._values:
            return

        pop = tk.Toplevel(self)
        pop.withdraw()
        pop.overrideredirect(True)
        try:
            pop.attributes("-topmost", True)
        except tk.TclError:
            pass
        pop.configure(bg=self._pc["chrome"])

        outer = tk.Frame(
            pop,
            bg=self._pc["elevated"],
            highlightthickness=1,
            highlightbackground=self._pc["chrome"],
            bd=0,
        )
        outer.pack(fill="both", expand=True, padx=1, pady=1)

        visible = min(_MAX_VISIBLE, max(1, len(self._values)))
        lb = tk.Listbox(
            outer,
            bg=self._pc["elevated"],
            fg=self._pc["fg"],
            selectbackground=self._pc.get("menu_hover", self._pc["overlay"]),
            selectforeground=self._pc["accent"],
            activestyle="none",
            highlightthickness=0,
            bd=0,
            relief="flat",
            font=ui_font(9),
            exportselection=False,
            height=visible,
            width=max(self._width_chars, 12),
        )
        lb.pack(side="left", fill="both", expand=True)

        if len(self._values) > _MAX_VISIBLE:
            scroll = PowerCoreChromeScrollbar(
                outer, command=lb.yview, colors=self._pc
            )
            scroll.pack(side="right", fill="y", padx=(2, 2), pady=2)
            lb.configure(yscrollcommand=scroll.set)

        self._fill_listbox(lb)
        lb.bind("<ButtonRelease-1>", lambda _e: self._commit_list_selection())
        lb.bind("<Return>", lambda _e: self._commit_list_selection())
        lb.bind("<Escape>", lambda _e: self._close_popup())
        lb.bind("<Motion>", self._on_list_motion)

        self.update_idletasks()
        x = self.winfo_rootx()
        y = self.winfo_rooty() + self.winfo_height()
        width = max(self.winfo_width(), 120)
        height = visible * _ROW_H + 4
        pop.geometry(f"{width}x{height}+{x}+{y}")
        pop.deiconify()
        pop.lift()
        try:
            lb.focus_set()
        except tk.TclError:
            pass

        pop.bind("<FocusOut>", lambda _e: self.after(120, self._maybe_close_on_focus_loss))
        self._popup = pop
        self._listbox = lb
        # Dismiss when parent window moves / clicks elsewhere
        self.winfo_toplevel().bind("<Configure>", self._on_parent_configure, add="+")

    def _on_parent_configure(self, _event: tk.Event | None = None) -> None:
        if self._popup:
            self._close_popup()

    def _on_list_motion(self, event: tk.Event) -> None:
        if not self._listbox:
            return
        idx = self._listbox.nearest(event.y)
        if idx >= 0:
            self._listbox.selection_clear(0, tk.END)
            self._listbox.selection_set(idx)
            self._listbox.activate(idx)

    def _commit_list_selection(self) -> None:
        if not self._listbox:
            self._close_popup()
            return
        sel = self._listbox.curselection()
        if not sel:
            self._close_popup()
            return
        value = self._listbox.get(sel[0])
        self._var.set(value)
        self._close_popup()
        for handler in list(self._select_handlers):
            try:
                handler(None)
            except TypeError:
                handler()  # type: ignore[call-arg]

    def _close_popup(self) -> None:
        pop = self._popup
        self._popup = None
        self._listbox = None
        if pop is not None:
            try:
                pop.destroy()
            except tk.TclError:
                pass
