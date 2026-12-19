"""PowerCore Chrome widgets — rounded panels + Cursor/ChatGPT-style scrollbars.

Native ttk Scrollbar / sharp Frames read as old Windows chrome. Every PowerCore
desktop shell should use these primitives instead.
"""

from __future__ import annotations

from typing import Any, Callable

try:
    import tkinter as tk
except ImportError as e:  # pragma: no cover
    raise SystemExit(f"tkinter required: {e}") from e

from tray.powercore_chrome import (
    PC as _PC_DEFAULT,
    PANEL_H_CONVERSATION,
    PANEL_H_LIST,
    PANEL_H_MESSAGE,
    RADIUS_CONTROL,
    RADIUS_PANEL,
    SCROLLBAR_WIDTH,
    ui_font,
)


def _pc_merge(colors: dict[str, str] | None) -> dict[str, str]:
    out = dict(_PC_DEFAULT)
    if colors:
        out.update(colors)
    return out


def _rounded_rect(
    canvas: tk.Canvas,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    radius: int,
    **kwargs: Any,
) -> int:
    """Draw a rounded rectangle on ``canvas`` (sharp corners if radius too large)."""
    r = max(0, min(int(radius), int((x2 - x1) / 2), int((y2 - y1) / 2)))
    if r <= 0:
        return canvas.create_rectangle(x1, y1, x2, y2, **kwargs)
    points = [
        x1 + r,
        y1,
        x2 - r,
        y1,
        x2,
        y1,
        x2,
        y1 + r,
        x2,
        y2 - r,
        x2,
        y2,
        x2 - r,
        y2,
        x1 + r,
        y2,
        x1,
        y2,
        x1,
        y2 - r,
        x1,
        y1 + r,
        x1,
        y1,
    ]
    return canvas.create_polygon(points, smooth=True, **kwargs)


def clamp_scroll_first(first: float, span: float) -> float:
    """Clamp yview ``moveto`` first so the thumb can reach the true end (PX-038)."""
    sp = max(0.0, min(1.0, float(span)))
    if sp >= 1.0:
        return 0.0
    return max(0.0, min(1.0 - sp, float(first)))


def thumb_span_px(
    first: float,
    last: float,
    track_len: int,
    min_thumb: int,
) -> tuple[int, int]:
    """Pixel (start, end) for a thumb on a track of ``track_len`` (PX-038)."""
    span = max(0.0, min(1.0, float(last) - float(first)))
    if span >= 0.999:
        return 0, max(1, int(track_len))
    tl = max(1, int(track_len))
    thumb_len = max(int(min_thumb), int(round(tl * span)))
    thumb_len = min(tl, thumb_len)
    movable = max(0, tl - thumb_len)
    denom = max(1e-9, 1.0 - span)
    t = max(0.0, min(1.0, float(first) / denom))
    start = int(round(movable * t))
    return start, start + thumb_len


def pack_reserved_vertical_scrollbar(
    parent: tk.Misc,
    *,
    command: Callable[..., Any] | None = None,
    colors: dict[str, str] | None = None,
    width: int | None = None,
    padx: tuple[int, int] = (2, 2),
    pady: int | tuple[int, int] = 2,
) -> PowerCoreChromeScrollbar:
    """Pack a fixed-width scrollbar gutter first so Treeview cannot crush it.

    Call **before** packing the scrollable sibling (``side=\"left\", expand=True``).
    At Vault's default ~720px width, wide Treeview columns otherwise steal every
    pixel and the chrome scrollbar disappears until the window is widened.
    """
    pc = _pc_merge(colors)
    bar_w = int(width if width is not None else SCROLLBAR_WIDTH)
    gutter = max(bar_w + 4, 14)
    host = tk.Frame(
        parent,
        width=gutter,
        highlightthickness=0,
        bd=0,
        bg=pc.get("scroll_track", pc["elevated"]),
    )
    host.pack(side="right", fill="y", padx=padx, pady=pady)
    host.pack_propagate(False)
    sb = PowerCoreChromeScrollbar(host, command=command, colors=colors, width=bar_w)
    sb.pack(fill="both", expand=True)
    return sb


class PowerCoreChromeScrollbar(tk.Canvas):
    """Thin dark thumb, no arrow buttons — Cursor / ChatGPT style."""

    def __init__(
        self,
        master: tk.Misc,
        *,
        command: Callable[..., Any] | None = None,
        colors: dict[str, str] | None = None,
        orient: str = "vertical",
        width: int | None = None,
        **kwargs: Any,
    ) -> None:
        self._pc = _pc_merge(colors)
        self._command = command
        self._orient = "horizontal" if str(orient).lower().startswith("h") else "vertical"
        self._bar_w = int(width if width is not None else SCROLLBAR_WIDTH)
        self._first = 0.0
        self._last = 1.0
        self._thumb_id: int | None = None
        self._drag_start: float | None = None
        self._drag_first = 0.0
        track = self._pc.get("scroll_track", self._pc["elevated"])
        size = (
            {"width": self._bar_w, "height": 40}
            if self._orient == "vertical"
            else {"width": 40, "height": self._bar_w}
        )
        super().__init__(
            master,
            bg=track,
            highlightthickness=0,
            bd=0,
            relief="flat",
            cursor="arrow",
            **size,
            **kwargs,
        )
        self.bind("<Configure>", lambda _e: self._redraw())
        self.bind("<Button-1>", self._on_press)
        self.bind("<B1-Motion>", self._on_drag)
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<Enter>", lambda _e: self._redraw(hover=True))
        self.bind("<Leave>", lambda _e: self._redraw(hover=False))
        self._hover = False

    def set(self, first: float | str, last: float | str) -> None:
        try:
            self._first = max(0.0, min(1.0, float(first)))
            self._last = max(0.0, min(1.0, float(last)))
        except (TypeError, ValueError):
            self._first, self._last = 0.0, 1.0
        if self._last < self._first:
            self._first, self._last = self._last, self._first
        self._redraw()

    def get(self) -> tuple[float, float]:
        return self._first, self._last

    def _thumb_color(self) -> str:
        if self._hover or self._drag_start is not None:
            return self._pc.get("scroll_thumb_hover", self._pc["chrome_strong"])
        return self._pc.get("scroll_thumb", self._pc["chrome_strong"])

    def _redraw(self, hover: bool | None = None) -> None:
        if hover is not None:
            self._hover = hover
        self.delete("all")
        try:
            cfg_w = int(self.cget("width"))
            cfg_h = int(self.cget("height"))
        except (tk.TclError, TypeError, ValueError):
            cfg_w, cfg_h = self._bar_w, self._bar_w
        w = max(self.winfo_width(), cfg_w, self._bar_w)
        h = max(self.winfo_height(), cfg_h, self._bar_w)
        pad = 2
        track_fill = self._pc.get("scroll_track", self._pc["elevated"])
        # Always paint a full-span gutter so the bar reads as the full window
        # height (thumb alone looked like a stub when track == panel fill).
        tk.Canvas.configure(self, bg=track_fill)
        gutter_r = max(2, self._bar_w // 2)
        if self._orient == "vertical":
            _rounded_rect(
                self, 0.5, pad, w - 0.5, h - pad, gutter_r, fill=track_fill, outline=""
            )
        else:
            _rounded_rect(
                self, pad, 0.5, w - pad, h - 0.5, gutter_r, fill=track_fill, outline=""
            )

        span = self._visible_span()
        # Fully visible → track only (no DOS-style full-height thumb).
        if span >= 0.999:
            self._thumb_id = None
            return
        thumb_r = max(3, self._bar_w // 2)
        min_thumb = self._bar_w + 4
        if self._orient == "vertical":
            track_len = max(1, h - pad * 2)
            y1, y2 = self._thumb_span_px(track_len, min_thumb)
            x1, x2 = pad, w - pad
            self._thumb_id = _rounded_rect(
                self, x1, pad + y1, x2, pad + y2, thumb_r, fill=self._thumb_color(), outline=""
            )
        else:
            track_len = max(1, w - pad * 2)
            x1, x2 = self._thumb_span_px(track_len, min_thumb)
            y1, y2 = pad, h - pad
            self._thumb_id = _rounded_rect(
                self, pad + x1, y1, pad + x2, y2, thumb_r, fill=self._thumb_color(), outline=""
            )

    def _visible_span(self) -> float:
        """Fraction of content currently visible (never invent a fake floor)."""
        return max(0.0, min(1.0, self._last - self._first))

    def _thumb_span_px(self, track_len: int, min_thumb: int) -> tuple[int, int]:
        """Map first/last onto the track using a movable range (Tk-accurate)."""
        return thumb_span_px(self._first, self._last, track_len, min_thumb)

    def _frac_at(self, event: tk.Event) -> float:
        pad = 2
        if self._orient == "vertical":
            h = max(1, self.winfo_height() - pad * 2)
            return max(0.0, min(1.0, (event.y - pad) / h))
        w = max(1, self.winfo_width() - pad * 2)
        return max(0.0, min(1.0, (event.x - pad) / w))

    def _on_press(self, event: tk.Event) -> None:
        pos = self._frac_at(event)
        span = self._visible_span()
        # Click in track (outside the content window) jumps; use real span (PX-038).
        if span < 0.999 and (pos < self._first or pos > self._last):
            new_first = max(0.0, min(1.0 - span, pos - span / 2.0))
            self._move_to(new_first)
            self._drag_start = pos
            self._drag_first = new_first
        else:
            self._drag_start = pos
            self._drag_first = self._first
        self._redraw()

    def _on_drag(self, event: tk.Event) -> None:
        if self._drag_start is None:
            return
        # Never floor span at 0.05 — that left the bottom of long lists unreachable.
        span = self._visible_span()
        if span >= 0.999:
            return
        delta = self._frac_at(event) - self._drag_start
        self._move_to(max(0.0, min(1.0 - span, self._drag_first + delta)))

    def _on_release(self, _event: tk.Event) -> None:
        self._drag_start = None
        self._redraw()

    def _move_to(self, first: float) -> None:
        if self._command is None:
            return
        clamped = clamp_scroll_first(first, self._visible_span())
        try:
            self._command("moveto", clamped)
        except tk.TclError:
            pass


class PowerCoreChromePanel(tk.Frame):
    """Elevated rounded surface; children go on ``.body``.

    Canvas-hosted children do not propagate a natural height, so panels MUST
    pass ``height=`` (fixed default). They do not expand/overlap siblings unless
    ``set_expanded(True)`` is called (fills leftover space via pack expand).
    """

    def __init__(
        self,
        master: tk.Misc,
        *,
        colors: dict[str, str] | None = None,
        radius: int | None = None,
        fill: str | None = None,
        pad: int = 0,
        height: int | None = None,
        **kwargs: Any,
    ) -> None:
        self._pc = _pc_merge(colors)
        self._radius = int(radius if radius is not None else RADIUS_PANEL)
        self._fill = fill or self._pc["elevated"]
        self._pad = max(0, int(pad))
        # Fixed default — Canvas windows never give pack a real minsize.
        self._default_height = int(height if height is not None else PANEL_H_LIST)
        self._expanded = False
        self._syncing = False
        outer_bg = self._pc["bg"]
        super().__init__(master, bg=outer_bg, highlightthickness=0, bd=0, **kwargs)
        self.configure(height=self._default_height)
        self.pack_propagate(False)

        self._canvas = tk.Canvas(self, bg=outer_bg, highlightthickness=0, bd=0)
        self._canvas.pack(fill="both", expand=True)
        self.body = tk.Frame(self._canvas, bg=self._fill, highlightthickness=0, bd=0)
        self._win = self._canvas.create_window(self._radius, self._radius, anchor="nw", window=self.body)
        self._shape: int | None = None
        self.bind("<Configure>", self._sync)
        self.body.bind("<Configure>", self._sync)

    @property
    def default_height(self) -> int:
        return self._default_height

    @property
    def expanded(self) -> bool:
        return self._expanded

    def set_default_height(self, height: int) -> None:
        """Change the fixed (non-expanded) height, e.g. a card that lost a row of controls."""
        self._default_height = max(1, int(height))
        if not self._expanded:
            self.configure(height=self._default_height)

    def set_expanded(self, expanded: bool) -> None:
        """When True, absorb leftover space (pack expand, or grid sticky=nsew)."""
        self._expanded = bool(expanded)
        if not self._expanded:
            self.configure(height=self._default_height)
            self.pack_propagate(False)
        # Re-apply pack options if already packed (no-op when grid-managed).
        try:
            info = self.pack_info()
        except tk.TclError:
            return
        self.pack_configure(
            expand=self._expanded,
            fill="both" if self._expanded else info.get("fill", "x"),
        )

    def _sync(self, _event: tk.Event | None = None) -> None:
        if self._syncing:
            return
        self._syncing = True
        try:
            w = max(self.winfo_width(), 2)
            h = max(self.winfo_height(), 2)
            if not self._expanded:
                # Lock to default so siblings cannot be crushed / overlapped.
                target = self._default_height
                if abs(h - target) > 1:
                    self.configure(height=target)
                    h = target
            r = min(self._radius, w // 2, h // 2)
            if self._shape is not None:
                self._canvas.delete(self._shape)
            # Fill only — Tk smooth-polygon outlines read as fractured dashes on dark UI.
            self._shape = _rounded_rect(
                self._canvas,
                0,
                0,
                w,
                h,
                r,
                fill=self._fill,
                outline="",
            )
            inset = max(r // 2, self._pad) if self._pad else max(1, r // 3)
            inset = max(inset, 4 if r >= 8 else 2)
            self._canvas.coords(self._win, inset, inset)
            self._canvas.itemconfigure(
                self._win,
                width=max(1, w - inset * 2),
                height=max(1, h - inset * 2),
            )
        finally:
            self._syncing = False


class PowerCoreChromeButton(tk.Canvas):
    """Rounded flat button (accent, quiet, or ghost icon) — no ttk square chrome."""

    def __init__(
        self,
        master: tk.Misc,
        *,
        text: str,
        command: Callable[[], Any] | None = None,
        colors: dict[str, str] | None = None,
        accent: bool = False,
        ghost: bool = False,
        surface: str | None = None,
        padx: int = 14,
        pady: int = 6,
        **kwargs: Any,
    ) -> None:
        self._pc = _pc_merge(colors)
        self._command = command
        self._text = text
        self._accent = accent
        self._ghost = bool(ghost)
        self._padx = padx
        self._pady = pady
        self._radius = RADIUS_CONTROL
        self._disabled = False
        self._surface = surface or self._pc["bg"]
        bg = self._surface
        super().__init__(master, bg=bg, highlightthickness=0, bd=0, cursor="hand2", **kwargs)
        self.bind("<Button-1>", self._on_click)
        self.bind("<Enter>", lambda _e: self._paint(hover=True))
        self.bind("<Leave>", lambda _e: self._paint(hover=False))
        self._paint()

    def configure(self, cnf: Any = None, **kw: Any) -> Any:  # type: ignore[override]
        if cnf and isinstance(cnf, dict):
            kw = {**cnf, **kw}
        if "text" in kw:
            self._text = str(kw.pop("text"))
        if "command" in kw:
            self._command = kw.pop("command")
        if "state" in kw:
            st = str(kw.pop("state")).lower()
            self._disabled = st == "disabled"
            tk.Canvas.configure(self, cursor="arrow" if self._disabled else "hand2")
        self._paint()
        if kw:
            return super().configure(**kw)
        return None

    config = configure  # noqa: A003

    def _fill_fg(self, hover: bool) -> tuple[str | None, str]:
        if self._ghost:
            # Idle: no tile (canvas bg = surface). Hover: soft overlay only.
            fill: str | None = self._pc["overlay"] if hover and not self._disabled else None
            fg = self._pc["fg"] if hover else self._pc["muted"]
            if self._disabled:
                fill = None
                fg = self._pc["subtle"]
            return fill, fg
        if self._accent:
            fill = "#67e8f9" if hover else self._pc["accent"]
            fg = self._pc["bg"]
        else:
            # Overlay base so quiet buttons still read on elevated panels.
            fill = self._pc["chrome"] if hover else self._pc["overlay"]
            fg = self._pc["fg"]
        if self._disabled:
            fill = self._pc["chrome"]
            fg = self._pc["subtle"]
        return fill, fg

    def _paint(self, hover: bool = False) -> None:
        self.delete("all")
        fill, fg = self._fill_fg(hover)
        # Measure text
        weight = "bold" if self._accent and not self._ghost else "normal"
        font = ui_font(10 if self._ghost else 9, weight)
        tmp = self.create_text(0, 0, text=self._text, font=font)
        bbox = self.bbox(tmp) or (0, 0, 40, 12)
        self.delete(tmp)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        w = tw + self._padx * 2
        h = th + self._pady * 2
        tk.Canvas.configure(self, width=w, height=h, bg=self._surface)
        if fill is not None:
            _rounded_rect(self, 0.5, 0.5, w - 0.5, h - 0.5, self._radius, fill=fill, outline="")
        self.create_text(w / 2, h / 2, text=self._text, fill=fg, font=font)

    def _on_click(self, _event: tk.Event) -> None:
        if self._disabled or self._command is None:
            return
        self._command()


class PowerCoreChromeCheck(tk.Frame):
    """Modern checkbox — accent fill when on (no classic Windows X box)."""

    def __init__(
        self,
        master: tk.Misc,
        *,
        text: str,
        variable: tk.BooleanVar,
        command: Callable[[], Any] | None = None,
        colors: dict[str, str] | None = None,
        **kwargs: Any,
    ) -> None:
        self._pc = _pc_merge(colors)
        super().__init__(master, bg=self._pc["bg"], highlightthickness=0, bd=0, **kwargs)
        self._var = variable
        self._command = command
        self._box = tk.Canvas(self, width=16, height=16, bg=self._pc["bg"], highlightthickness=0, bd=0, cursor="hand2")
        self._box.pack(side="left", padx=(0, 6))
        self._label = tk.Label(
            self,
            text=text,
            bg=self._pc["bg"],
            fg=self._pc["muted"],
            font=ui_font(9),
            cursor="hand2",
        )
        self._label.pack(side="left")
        for w in (self._box, self._label):
            w.bind("<Button-1>", self._toggle)
        self._var.trace_add("write", lambda *_: self._paint())
        self._paint()

    def configure(self, cnf: Any = None, **kw: Any) -> Any:  # type: ignore[override]
        if cnf and isinstance(cnf, dict):
            kw = {**cnf, **kw}
        if "state" in kw:
            st = str(kw.pop("state")).lower()
            cursor = "arrow" if st == "disabled" else "hand2"
            self._box.configure(cursor=cursor)
            self._label.configure(cursor=cursor)
            self._disabled = st == "disabled"
        if "text" in kw:
            self._label.configure(text=str(kw.pop("text")))
        if kw:
            return super().configure(**kw)
        return None

    config = configure  # noqa: A003

    _disabled = False

    def _toggle(self, _event: tk.Event | None = None) -> None:
        if self._disabled:
            return
        self._var.set(not bool(self._var.get()))
        if self._command:
            self._command()

    def _paint(self) -> None:
        self._box.delete("all")
        on = bool(self._var.get())
        fill = self._pc["accent"] if on else self._pc["elevated"]
        outline = self._pc["accent"] if on else self._pc["chrome"]
        _rounded_rect(self._box, 1, 1, 15, 15, 4, fill=fill, outline=outline, width=1)
        if on:
            self._box.create_line(4, 8, 7, 11, 12, 5, fill=self._pc["bg"], width=2, capstyle=tk.ROUND, joinstyle=tk.ROUND)
        self._label.configure(fg=self._pc["fg"] if on else self._pc["muted"])


class PowerCoreChromeRadio(tk.Frame):
    """Modern radio — accent ring/dot when selected (no OS-native white circle)."""

    def __init__(
        self,
        master: tk.Misc,
        *,
        text: str,
        variable: tk.Variable,
        value: str,
        command: Callable[[], Any] | None = None,
        colors: dict[str, str] | None = None,
        **kwargs: Any,
    ) -> None:
        self._pc = _pc_merge(colors)
        super().__init__(master, bg=self._pc["bg"], highlightthickness=0, bd=0, **kwargs)
        self._var = variable
        self._value = str(value)
        self._command = command
        self._box = tk.Canvas(
            self, width=16, height=16, bg=self._pc["bg"], highlightthickness=0, bd=0, cursor="hand2"
        )
        self._box.pack(side="left", padx=(0, 6))
        self._label = tk.Label(
            self,
            text=text,
            bg=self._pc["bg"],
            fg=self._pc["muted"],
            font=ui_font(9),
            cursor="hand2",
        )
        self._label.pack(side="left")
        for w in (self._box, self._label):
            w.bind("<Button-1>", self._select)
        self._var.trace_add("write", lambda *_: self._paint())
        self._paint()

    def configure(self, cnf: Any = None, **kw: Any) -> Any:  # type: ignore[override]
        if cnf and isinstance(cnf, dict):
            kw = {**cnf, **kw}
        if "state" in kw:
            st = str(kw.pop("state")).lower()
            cursor = "arrow" if st == "disabled" else "hand2"
            self._box.configure(cursor=cursor)
            self._label.configure(cursor=cursor)
            self._disabled = st == "disabled"
        if "text" in kw:
            self._label.configure(text=str(kw.pop("text")))
        if kw:
            return super().configure(**kw)
        return None

    config = configure  # noqa: A003

    _disabled = False

    def _select(self, _event: tk.Event | None = None) -> None:
        if self._disabled:
            return
        self._var.set(self._value)
        if self._command:
            self._command()

    def _paint(self) -> None:
        self._box.delete("all")
        on = str(self._var.get()) == self._value
        outline = self._pc["accent"] if on else self._pc["chrome"]
        self._box.create_oval(1, 1, 15, 15, outline=outline, width=2, fill=self._pc["elevated"])
        if on:
            self._box.create_oval(5, 5, 11, 11, outline="", fill=self._pc["accent"])
        self._label.configure(fg=self._pc["fg"] if on else self._pc["muted"])


def ask_yes_no(
    parent: tk.Misc,
    title: str,
    message: str,
    *,
    colors: dict[str, str] | None = None,
    yes_label: str = "Yes",
    no_label: str = "No",
) -> bool:
    """Modal dark Yes/No confirm — use instead of ``messagebox.askyesno``.

    Native ``messagebox`` on Windows is a light system dialog and sits outside
    Tk's widget tree, so Vault glass mode sees no focus and withdraws the app.
    This dialog is a child ``Toplevel`` with grab, so the shell stays open and
    matches PowerCore Chrome.
    """
    pc = _pc_merge(colors)
    top = parent.winfo_toplevel()
    begin = getattr(top, "begin_chrome_modal", None)
    end = getattr(top, "end_chrome_modal", None)
    if callable(begin):
        try:
            begin()
        except Exception:
            pass

    dlg = tk.Toplevel(top)
    dlg.title(title)
    dlg.configure(bg=pc["bg"])
    dlg.resizable(False, False)
    dlg.transient(top)
    # A topmost parent (e.g. Vault settings) would sit above a plain child on Windows: the grab
    # then lands on an invisible dialog and every button in the app looks dead. Inherit topmost.
    try:
        if bool(top.attributes("-topmost")):
            dlg.attributes("-topmost", True)
    except tk.TclError:
        pass
    result = {"ok": False}

    try:
        from tray.win_dark_titlebar import apply_dark_titlebar

        apply_dark_titlebar(dlg)
    except Exception:
        pass

    body = tk.Frame(dlg, bg=pc["bg"], padx=18, pady=16)
    body.pack(fill="both", expand=True)
    tk.Label(
        body,
        text=message,
        bg=pc["bg"],
        fg=pc["fg"],
        font=ui_font(10),
        wraplength=360,
        justify="left",
        anchor="w",
    ).pack(fill="x", anchor="w")

    btns = tk.Frame(dlg, bg=pc["overlay"], padx=14, pady=12)
    btns.pack(fill="x", side="bottom")

    def _yes() -> None:
        result["ok"] = True
        dlg.destroy()

    def _no() -> None:
        result["ok"] = False
        dlg.destroy()

    # No on the right + default focus — safer for destructive confirms.
    no_btn = PowerCoreChromeButton(
        btns,
        text=no_label,
        command=_no,
        colors=pc,
        surface=pc["overlay"],
        padx=16,
        pady=5,
    )
    no_btn.pack(side="right", padx=(6, 0))
    PowerCoreChromeButton(
        btns,
        text=yes_label,
        command=_yes,
        colors=pc,
        surface=pc["overlay"],
        padx=16,
        pady=5,
    ).pack(side="right")

    dlg.protocol("WM_DELETE_WINDOW", _no)
    dlg.bind("<Escape>", lambda _e: _no())

    dlg.update_idletasks()
    try:
        tw = max(dlg.winfo_reqwidth(), 320)
        th = dlg.winfo_reqheight()
        px = top.winfo_rootx() + max(0, (top.winfo_width() - tw) // 2)
        py = top.winfo_rooty() + max(0, (top.winfo_height() - th) // 3)
        dlg.geometry(f"{tw}x{th}+{px}+{py}")
    except tk.TclError:
        pass

    try:
        dlg.lift(top)
        dlg.grab_set()
        dlg.focus_force()
        no_btn.focus_set()
    except tk.TclError:
        pass
    try:
        dlg.wait_window()
    finally:
        if callable(end):
            try:
                end()
            except Exception:
                pass
    return bool(result["ok"])


class PowerCoreChromeTooltip:
    """Short dark hover tip for icon chrome (Copy, Export, …).

    One tip window per root; delayed show; hides on leave / destroy.
    """

    _registry: dict[int, "PowerCoreChromeTooltip"] = {}

    def __init__(self, root: tk.Misc, *, colors: dict[str, str] | None = None) -> None:
        self._pc = _pc_merge(colors)
        self._root = root.winfo_toplevel()
        self._tip: tk.Toplevel | None = None
        self._after_id: str | None = None
        self._text = ""

    @classmethod
    def for_widget(cls, widget: tk.Misc, *, colors: dict[str, str] | None = None) -> "PowerCoreChromeTooltip":
        root = widget.winfo_toplevel()
        key = int(root.winfo_id())
        tip = cls._registry.get(key)
        if tip is None:
            tip = cls(root, colors=colors)
            cls._registry[key] = tip
        elif colors:
            tip._pc = _pc_merge(colors)
        return tip

    def schedule(self, widget: tk.Misc, text: str, *, delay_ms: int = 380) -> None:
        self.cancel()
        self._text = (text or "").strip()
        if not self._text:
            return
        try:
            self._after_id = widget.after(delay_ms, lambda w=widget: self._show(w))
        except tk.TclError:
            self._after_id = None

    def schedule_at(
        self,
        widget: tk.Misc,
        text: str,
        *,
        x_root: int,
        y_root: int,
        delay_ms: int = 280,
    ) -> None:
        """Show near pointer (Text tag hovers)."""
        self.cancel()
        self._text = (text or "").strip()
        if not self._text:
            return
        try:
            self._after_id = widget.after(
                delay_ms,
                lambda xr=int(x_root), yr=int(y_root): self._show_xy(xr, yr),
            )
        except tk.TclError:
            self._after_id = None

    def cancel(self) -> None:
        if self._after_id is not None:
            try:
                self._root.after_cancel(self._after_id)
            except (tk.TclError, ValueError):
                pass
            self._after_id = None
        self._hide()

    def _show(self, widget: tk.Misc) -> None:
        self._after_id = None
        if not self._text:
            return
        try:
            if not widget.winfo_exists():
                return
            x = int(widget.winfo_rootx()) + 8
            y = int(widget.winfo_rooty()) + int(widget.winfo_height()) + 6
        except tk.TclError:
            return
        self._show_xy(x, y)

    def _show_xy(self, x: int, y: int) -> None:
        self._after_id = None
        if not self._text:
            return
        self._hide()
        tip = tk.Toplevel(self._root)
        tip.wm_overrideredirect(True)
        tip.configure(bg=self._pc["chrome"])
        try:
            tip.attributes("-topmost", True)
        except tk.TclError:
            pass
        lbl = tk.Label(
            tip,
            text=self._text,
            bg=self._pc["chrome"],
            fg=self._pc["fg"],
            font=ui_font(8),
            padx=8,
            pady=3,
            justify="left",
        )
        lbl.pack()
        tip.update_idletasks()
        tip.geometry(f"+{int(x) + 12}+{int(y) + 14}")
        self._tip = tip

    def _hide(self) -> None:
        tip = self._tip
        self._tip = None
        if tip is not None:
            try:
                tip.destroy()
            except tk.TclError:
                pass


def bind_chrome_tooltip(
    widget: tk.Misc,
    text: str,
    *,
    colors: dict[str, str] | None = None,
    delay_ms: int = 380,
) -> None:
    """Attach a micro hover tooltip (e.g. ``Export``, ``Copy``) to an icon widget."""
    tip_text = (text or "").strip()
    if not tip_text:
        return
    manager = PowerCoreChromeTooltip.for_widget(widget, colors=colors)

    def _enter(_event: object | None = None) -> None:
        manager.schedule(widget, tip_text, delay_ms=delay_ms)

    def _leave(_event: object | None = None) -> None:
        manager.cancel()

    widget.bind("<Enter>", _enter, add="+")
    widget.bind("<Leave>", _leave, add="+")
    widget.bind("<ButtonPress>", _leave, add="+")
    widget.bind("<Destroy>", lambda _e: manager.cancel(), add="+")
