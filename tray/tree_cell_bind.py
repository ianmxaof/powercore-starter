"""Live Treeview ellipsis + truncated-cell tooltips (PX-034 / PX-037).

Display text tracks the **current** column pixel width. When the window or
column grows enough for the full value, the ``...`` gutter disappears.
Hover shows the full cell text (especially when truncated).
"""

from __future__ import annotations

from typing import Any, Sequence

try:
    import tkinter as tk
    from tkinter import ttk
except ImportError as e:  # pragma: no cover
    raise SystemExit(f"tkinter required: {e}") from e

from tray.powercore_chrome import ellipsis_cells
from tray.powercore_chrome_widgets import PowerCoreChromeTooltip


def live_column_widths(tree: ttk.Treeview, column_ids: Sequence[str]) -> tuple[int, ...]:
    """Read current Treeview column widths (post-stretch / resize)."""
    out: list[int] = []
    for cid in column_ids:
        try:
            w = int(tree.column(cid, "width"))
        except (tk.TclError, TypeError, ValueError):
            w = 80
        out.append(max(24, w))
    return tuple(out)


def display_cells(
    full_values: Sequence[object],
    widths_px: Sequence[int],
) -> tuple[str, ...]:
    return ellipsis_cells(full_values, widths_px)


def cell_is_truncated(full: str, displayed: str) -> bool:
    f = str(full or "")
    d = str(displayed or "")
    return bool(f) and d != f


class TreeCellEllipsisBinder:
    """Bind a headings Treeview: store full values, paint live ellipsis, tip on hover."""

    def __init__(
        self,
        tree: ttk.Treeview,
        column_ids: Sequence[str],
        *,
        colors: dict[str, str] | None = None,
        tip_labels: Sequence[str] | None = None,
        debounce_ms: int = 60,
    ) -> None:
        self.tree = tree
        self.column_ids = tuple(column_ids)
        self._tip_labels = tuple(tip_labels) if tip_labels is not None else self.column_ids
        self._colors = colors
        self._debounce_ms = max(16, int(debounce_ms))
        self._full: dict[str, tuple[str, ...]] = {}
        self._after: str | None = None
        self._tip_key: tuple[str, int] | None = None
        self._tip = PowerCoreChromeTooltip.for_widget(tree, colors=colors)
        tree.bind("<Configure>", self._on_geometry, add="+")
        tree.bind("<ButtonRelease-1>", self._on_geometry, add="+")
        tree.bind("<Motion>", self._on_motion, add="+")
        tree.bind("<Leave>", self._on_leave, add="+")

    def clear(self) -> None:
        self._full.clear()
        self._tip_key = None
        self._tip.cancel()

    def live_widths(self) -> tuple[int, ...]:
        return live_column_widths(self.tree, self.column_ids)

    def insert(
        self,
        parent: str,
        index: str | int,
        *,
        iid: str,
        values: Sequence[object],
    ) -> str:
        full = tuple(str(v if v is not None else "") for v in values)
        key = str(iid)
        self._full[key] = full
        return self.tree.insert(parent, index, iid=key, values=display_cells(full, self.live_widths()))

    def set_values(self, iid: str, values: Sequence[object]) -> None:
        full = tuple(str(v if v is not None else "") for v in values)
        key = str(iid)
        self._full[key] = full
        if self.tree.exists(key):
            self.tree.item(key, values=display_cells(full, self.live_widths()))

    def refresh_display(self) -> None:
        widths = self.live_widths()
        for iid, full in self._full.items():
            if self.tree.exists(iid):
                self.tree.item(iid, values=display_cells(full, widths))

    def full_values(self, iid: str) -> tuple[str, ...] | None:
        return self._full.get(str(iid))

    def _on_geometry(self, _event: tk.Event | None = None) -> None:
        if self._after is not None:
            try:
                self.tree.after_cancel(self._after)
            except (tk.TclError, ValueError):
                pass
        try:
            self._after = self.tree.after(self._debounce_ms, self._flush_refresh)
        except tk.TclError:
            self._after = None

    def _flush_refresh(self) -> None:
        self._after = None
        self.refresh_display()

    def _on_leave(self, _event: tk.Event | None = None) -> None:
        self._tip_key = None
        self._tip.cancel()

    def _on_motion(self, event: tk.Event) -> None:
        row = self.tree.identify_row(event.y)
        col = self.tree.identify_column(event.x)
        if not row or not col or not col.startswith("#"):
            self._on_leave()
            return
        try:
            idx = int(col[1:]) - 1
        except ValueError:
            self._on_leave()
            return
        full_row = self._full.get(str(row))
        if full_row is None or idx < 0 or idx >= len(full_row):
            self._on_leave()
            return
        full = full_row[idx]
        if not full.strip():
            self._on_leave()
            return
        key = (str(row), idx)
        if key == self._tip_key:
            return
        self._tip_key = key
        displayed = ""
        try:
            vals = self.tree.item(row, "values") or ()
            if idx < len(vals):
                displayed = str(vals[idx])
        except tk.TclError:
            displayed = ""
        # Tip when truncated, or always for meaty cells (model / fetched / urls).
        if not cell_is_truncated(full, displayed) and len(full) <= 16:
            self._tip.cancel()
            return
        label = self._tip_labels[idx] if idx < len(self._tip_labels) else self.column_ids[idx]
        tip_text = f"{label}: {full}"
        self._tip.schedule_at(
            self.tree,
            tip_text,
            x_root=int(event.x_root),
            y_root=int(event.y_root),
            delay_ms=280,
        )


def bind_tree_cell_ellipsis(
    tree: ttk.Treeview,
    column_ids: Sequence[str],
    *,
    colors: dict[str, str] | None = None,
    tip_labels: Sequence[str] | None = None,
) -> TreeCellEllipsisBinder:
    """Attach live ellipsis + truncated-column tooltips to a PC Treeview."""
    return TreeCellEllipsisBinder(
        tree, column_ids, colors=colors, tip_labels=tip_labels
    )
