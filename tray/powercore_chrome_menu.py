"""PowerCore Chrome context menu — Hub-tray-matched (never OS-native menus).

Visual contract matches Hub ContextMenuStrip / PowerCoreMenuRendererV4 and
``PowerCoreChromeDropdown``: elevated surface, chrome border, indigo hover,
cyan active/check text, sharp corners, Brand UI font.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Literal, Sequence

try:
    import tkinter as tk
except ImportError as e:  # pragma: no cover
    raise SystemExit(f"tkinter required: {e}") from e

from tray.powercore_chrome import PC as _PC_DEFAULT, ui_font

_ROW_H = 28
_MIN_W = 180
_PAD_X = 12


MenuKind = Literal["command", "check", "radio", "separator", "submenu"]


@dataclass
class MenuItem:
    id: str
    label: str
    kind: MenuKind = "command"
    checked: bool = False
    enabled: bool = True
    children: list["MenuItem"] = field(default_factory=list)
    command: Callable[[], Any] | None = None


class PowerCoreChromeContextMenu:
    """Screen-aware PowerCore context menu (checks, radios, nested submenus)."""

    def __init__(
        self,
        master: tk.Misc,
        *,
        colors: dict[str, str] | None = None,
        on_action: Callable[[str], None] | None = None,
    ) -> None:
        self._master = master
        self._pc = dict(_PC_DEFAULT)
        if colors:
            self._pc.update(colors)
        self._on_action = on_action
        self._popups: list[tk.Toplevel] = []
        self._hover_opens: dict[str, Any] = {}

    def close(self) -> None:
        for pop in list(self._popups):
            try:
                pop.destroy()
            except tk.TclError:
                pass
        self._popups.clear()
        self._hover_opens.clear()

    def popup(self, x: int, y: int, items: Sequence[MenuItem]) -> None:
        self.close()
        self._open_level(list(items), x, y, parent=None)

    def _open_level(
        self,
        items: list[MenuItem],
        x: int,
        y: int,
        *,
        parent: tk.Toplevel | None,
    ) -> tk.Toplevel:
        pop = tk.Toplevel(self._master)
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

        rows: list[tuple[MenuItem, tk.Frame]] = []
        max_label_w = 0
        for item in items:
            if item.kind == "separator":
                sep = tk.Frame(outer, bg=self._pc["chrome"], height=1)
                sep.pack(fill="x", padx=8, pady=4)
                continue
            row = tk.Frame(outer, bg=self._pc["elevated"], cursor="hand2" if item.enabled else "arrow")
            row.pack(fill="x", padx=0, pady=0)
            rows.append((item, row))

            left = ""
            if item.kind in ("check", "radio") and item.checked:
                left = "✓" if item.kind == "check" else "●"
            elif item.kind in ("check", "radio"):
                left = " "
            mark = tk.Label(
                row,
                text=left,
                width=2,
                bg=self._pc["elevated"],
                fg=self._pc["accent"] if item.checked else self._pc["muted"],
                font=ui_font(9),
                anchor="center",
            )
            mark.pack(side="left", padx=(6, 0))

            fg = self._pc["fg"] if item.enabled else self._pc["subtle"]
            lab = tk.Label(
                row,
                text=item.label,
                bg=self._pc["elevated"],
                fg=fg,
                font=ui_font(9),
                anchor="w",
            )
            lab.pack(side="left", fill="x", expand=True, padx=(4, _PAD_X), pady=5)
            max_label_w = max(max_label_w, len(item.label))

            if item.kind == "submenu":
                chev = tk.Label(
                    row,
                    text="›",
                    bg=self._pc["elevated"],
                    fg=self._pc["muted"],
                    font=ui_font(10),
                    padx=8,
                )
                chev.pack(side="right")
            else:
                tk.Label(row, text="", width=1, bg=self._pc["elevated"]).pack(side="right")

            widgets = (row, mark, lab)
            if item.kind == "submenu":
                widgets = (row, mark, lab, chev)  # type: ignore[assignment]

            if item.enabled:
                for w in widgets:
                    w.bind("<Enter>", lambda e, it=item, r=row: self._on_enter(it, r, pop))
                    w.bind("<Leave>", lambda e, r=row: self._on_leave_row(r))
                    w.bind("<Button-1>", lambda e, it=item: self._on_click(it))
            else:
                for w in widgets:
                    w.bind("<Button-1>", lambda _e: "break")

        # Measure
        pop.update_idletasks()
        width = max(_MIN_W, 24 + max_label_w * 8 + 40)
        height = max(_ROW_H, outer.winfo_reqheight() + 4)
        # Keep on-screen
        try:
            sw = pop.winfo_screenwidth()
            sh = pop.winfo_screenheight()
            if x + width > sw:
                x = max(0, sw - width - 4)
            if y + height > sh:
                y = max(0, sh - height - 4)
        except tk.TclError:
            pass
        pop.geometry(f"{width}x{height}+{x}+{y}")
        pop.deiconify()
        pop.lift()
        self._popups.append(pop)

        pop.bind("<FocusOut>", lambda _e: pop.after(160, self._maybe_close))
        pop.bind("<Escape>", lambda _e: self.close())
        try:
            pop.focus_set()
        except tk.TclError:
            pass
        return pop

    def _paint_row(self, row: tk.Frame, *, hover: bool) -> None:
        bg = self._pc.get("menu_hover", self._pc["overlay"]) if hover else self._pc["elevated"]
        fg = self._pc["accent"] if hover else self._pc["fg"]
        row.configure(bg=bg)
        for child in row.winfo_children():
            try:
                cur = str(child.cget("text") or "")
                if cur in ("✓", "●"):
                    child.configure(bg=bg, fg=self._pc["accent"])
                elif cur in (" ", "›", ""):
                    child.configure(bg=bg, fg=self._pc["muted"] if cur == "›" else self._pc["muted"])
                else:
                    child.configure(bg=bg, fg=fg)
            except tk.TclError:
                pass

    def _on_enter(self, item: MenuItem, row: tk.Frame, pop: tk.Toplevel) -> None:
        self._paint_row(row, hover=True)
        # Dismiss other nested menus opened from this level.
        for key, child in list(self._hover_opens.items()):
            if key != item.id:
                try:
                    if child in self._popups:
                        self._popups.remove(child)
                    child.destroy()
                except tk.TclError:
                    pass
                self._hover_opens.pop(key, None)
        if item.kind != "submenu":
            return
        key = item.id
        if key in self._hover_opens:
            return
        pop.update_idletasks()
        sx = pop.winfo_rootx() + pop.winfo_width() - 2
        sy = row.winfo_rooty()
        child = self._open_level(list(item.children), sx, sy, parent=pop)
        self._hover_opens[key] = child

    def _on_leave_row(self, row: tk.Frame) -> None:
        self._paint_row(row, hover=False)

    def _on_click(self, item: MenuItem) -> None:
        if not item.enabled or item.kind in ("separator", "submenu"):
            return
        if item.command:
            try:
                item.command()
            except Exception:
                pass
        if self._on_action:
            try:
                self._on_action(item.id)
            except Exception:
                pass
        # Checks/radios usually rebuild; close after action.
        self.close()

    def _maybe_close(self) -> None:
        # If focus moved into one of our popups, keep open.
        try:
            focus = self._master.focus_get()
        except tk.TclError:
            focus = None
        if focus is None:
            self.close()
            return
        for pop in self._popups:
            try:
                if str(focus).startswith(str(pop)) or focus == pop:
                    return
                # child of pop
                w: tk.Misc | None = focus
                while w is not None:
                    if w == pop:
                        return
                    w = w.master  # type: ignore[assignment]
            except tk.TclError:
                continue
        self.close()
