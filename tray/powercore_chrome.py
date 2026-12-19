"""PowerCore Chrome — shared surface tokens for tray / desktop shells.

Source of truth for hex values: ``design/powercore-chrome.tokens.css``.

Rules (locked):
- Dropdown / menu popovers MUST match the Hub tray context menu.
- Panels MUST use rounded corners; scrollbars MUST be thin dark thumbs
  (Cursor / ChatGPT style) — never OS-native white / arrow-button bars.
- Panels use a fixed default height until the operator expands them —
  never fight for space or overlap siblings.
- Typography defaults to Inter-class — see ``powercore_chrome_fonts``.
"""

from __future__ import annotations

from tray.powercore_chrome_fonts import (  # noqa: F401 — re-export for callers
    FONT_MONO_CSS,
    FONT_UI_CSS,
    mono_font,
    resolve_mono_font,
    resolve_ui_font,
    ui_font,
)

# Mirrors design/powercore-chrome.tokens.css (+ Hub menu renderer).
PC: dict[str, str] = {
    "bg": "#0a0a0b",
    "elevated": "#121214",
    "overlay": "#1a1a1e",
    "menu_hover": "#1a1f35",
    "chrome": "#2a2a30",
    "chrome_strong": "#3d3d46",
    "fg": "#f4f4f5",
    "muted": "#a1a1aa",
    "subtle": "#71717a",
    "accent": "#22d3ee",
    "violet": "#a78bfa",
    "ok": "#34d399",
    "warn": "#fbbf24",
    "danger": "#fb7185",
    # Scrollbars (Cursor / ChatGPT). Track must contrast on both bg and elevated
    # panels — never equal elevated, or only the short thumb is visible.
    "scroll_track": "#1a1a1e",
    "scroll_thumb": "#3f3f46",
    "scroll_thumb_hover": "#52525b",
}

# Geometry (px) — keep in sync with --pc-radius-* tokens.
RADIUS_PANEL = 10
RADIUS_CONTROL = 8
# Wide enough to read at Vault's default ~720px width (don't crush under Treeview).
SCROLLBAR_WIDTH = 10

# Fixed default panel heights (px). Expand is opt-in — no overlap.
# Vincent: slim composer footer + tall chat (ChatGPT-like ratio).
PANEL_H_MESSAGE = 56
PANEL_H_CONVERSATION = 220
PANEL_H_LIST = 220

# Treeview cell ellipsis (PX-034) — leave a visible gap between columns.
TREE_CELL_CHAR_PX = 7
TREE_CELL_PAD_PX = 28  # padding + gutter so text does not run into the next column
ELLIPSIS = "..."


def tree_column_char_budget(width_px: int, *, char_px: int = TREE_CELL_CHAR_PX, pad_px: int = TREE_CELL_PAD_PX) -> int:
    """Max display characters that fit a Treeview column width with gutter.

    Pad scales down on narrow columns so short labels (``watch``, ``pending``)
    still fit; wide title/URL columns keep a larger gutter.
    """
    w = max(1, int(width_px))
    pad = min(int(pad_px), max(8, w // 4))
    return max(6, (w - pad) // max(1, int(char_px)))


def ellipsis_text(text: object, max_chars: int) -> str:
    """Truncate with a trailing ``...`` when longer than ``max_chars``."""
    s = str(text if text is not None else "")
    n = int(max_chars)
    if n < 1:
        return ""
    if len(s) <= n:
        return s
    if n <= len(ELLIPSIS):
        return s[:n]
    return s[: n - len(ELLIPSIS)].rstrip() + ELLIPSIS


def ellipsis_for_column(text: object, *, width_px: int) -> str:
    """Truncate a cell to the column's pixel width (PX-034)."""
    return ellipsis_text(text, tree_column_char_budget(width_px))


def ellipsis_cells(
    values: list[object] | tuple[object, ...],
    widths_px: list[int] | tuple[int, ...],
) -> tuple[str, ...]:
    """Apply ``ellipsis_for_column`` across a row of Treeview values."""
    out: list[str] = []
    for i, val in enumerate(values):
        w = int(widths_px[i]) if i < len(widths_px) else 120
        out.append(ellipsis_for_column(val, width_px=w))
    return tuple(out)


def configure_tree_columns(
    tree: object,
    specs: list[tuple[str, str, int]] | tuple[tuple[str, str, int], ...],
    *,
    stretch_last: bool = False,
) -> None:
    """Set heading + width + ``stretch=False`` (last may stretch) for PC trees."""
    specs_list = list(specs)
    for i, (cid, heading, width) in enumerate(specs_list):
        tree.heading(cid, text=heading)  # type: ignore[attr-defined]
        stretch = bool(stretch_last and i == len(specs_list) - 1)
        tree.column(  # type: ignore[attr-defined]
            cid,
            width=int(width),
            minwidth=max(24, int(width) // 3),
            stretch=stretch,
            anchor="w",
        )


def configure_pc_ttk_fields(style: object, *, colors: dict[str, str] | None = None) -> None:
    """Style ``PC.TEntry`` / ``PC.TCombobox`` without clam's white corner dots.

    clam ``FieldElement`` draws a smooth border that skips the four outer corner
    pixels; those stay the widget window background (system white unless set).
    Always set ``background`` to the field fill so corners match the fill.
    """
    pc = dict(PC)
    if colors:
        pc.update(colors)
    elevated = pc["elevated"]
    fg = pc["fg"]
    accent = pc["accent"]
    muted = pc["muted"]
    # ttk.Style methods are duck-typed (avoid importing tkinter at module import).
    style.configure(  # type: ignore[attr-defined]
        "PC.TEntry",
        background=elevated,
        fieldbackground=elevated,
        foreground=fg,
        insertcolor=fg,
        bordercolor=elevated,
        lightcolor=elevated,
        darkcolor=elevated,
        padding=6,
        relief="flat",
        borderwidth=0,
    )
    style.map(  # type: ignore[attr-defined]
        "PC.TEntry",
        background=[("focus", elevated)],
        fieldbackground=[("focus", elevated)],
        bordercolor=[("focus", accent)],
        lightcolor=[("focus", accent)],
        darkcolor=[("focus", accent)],
    )
    style.configure(  # type: ignore[attr-defined]
        "PC.TCombobox",
        background=elevated,
        fieldbackground=elevated,
        foreground=fg,
        arrowcolor=muted,
        bordercolor=elevated,
        lightcolor=elevated,
        darkcolor=elevated,
        padding=4,
        relief="flat",
        borderwidth=0,
    )
    style.map(  # type: ignore[attr-defined]
        "PC.TCombobox",
        background=[("readonly", elevated), ("focus", elevated)],
        fieldbackground=[("readonly", elevated), ("focus", elevated)],
        foreground=[("readonly", fg)],
        bordercolor=[("focus", accent)],
        lightcolor=[("focus", accent)],
        darkcolor=[("focus", accent)],
    )
