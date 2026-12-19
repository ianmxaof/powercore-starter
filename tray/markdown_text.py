"""Apply ``parse_markdown_subset`` segments onto a ``tk.Text`` widget."""

from __future__ import annotations

import webbrowser

try:
    import tkinter as tk
except ImportError as e:  # pragma: no cover
    raise SystemExit(f"tkinter required for markdown_text: {e}") from e

from chat_contract.markdown_subset import parse_markdown_subset
from tray.powercore_chrome import mono_font, ui_font

# Role tags that may wrap markdown segments (caller-owned styling).
_BASE_TAGS = frozenset({"assistant", "user", "error", "meta", "hop", "placeholder"})


def configure_markdown_tags(text: tk.Text, colors: dict[str, str]) -> None:
    """Register markdown subset tags on ``text`` using PowerCore Chrome colors."""
    fg = colors.get("fg", "#f4f4f5")
    muted = colors.get("muted", "#a1a1aa")
    accent = colors.get("accent", "#22d3ee")
    overlay = colors.get("overlay", "#1a1a1e")
    violet = colors.get("violet", "#a78bfa")
    h3 = colors.get("h3", "#67e8f9")

    text.tag_configure("md_text", foreground=fg, font=ui_font(9))
    text.tag_configure("md_h1", foreground=accent, font=ui_font(12, "bold"))
    text.tag_configure("md_h2", foreground=violet, font=ui_font(11, "bold"))
    text.tag_configure("md_h3", foreground=h3, font=ui_font(10, "bold"))
    text.tag_configure("md_bold", foreground=fg, font=ui_font(9, "bold"))
    text.tag_configure("md_italic", foreground=fg, font=ui_font(9, "italic"))
    text.tag_configure(
        "md_code",
        foreground=accent,
        background=overlay,
        font=mono_font(9),
    )
    text.tag_configure(
        "md_code_block",
        foreground=accent,
        background=overlay,
        font=mono_font(8),
        lmargin1=12,
        lmargin2=12,
    )
    text.tag_configure(
        "md_quote",
        foreground=muted,
        font=ui_font(9, "italic"),
        lmargin1=12,
        lmargin2=12,
    )
    text.tag_configure("md_list", foreground=fg, font=ui_font(9), lmargin1=14, lmargin2=14)
    text.tag_configure("md_olist", foreground=fg, font=ui_font(9), lmargin1=14, lmargin2=14)
    text.tag_configure(
        "md_table",
        foreground=fg,
        background=overlay,
        font=mono_font(8),
        lmargin1=8,
        lmargin2=8,
    )
    text.tag_configure("md_plain", foreground=fg, font=ui_font(9))
    text.tag_configure("md_link", foreground=accent, font=ui_font(9, "underline"), underline=True)


def _md_tag_name(segment_tag: str) -> str:
    if segment_tag == "text":
        return "md_plain"
    return f"md_{segment_tag}"


def _open_url(url: str) -> None:
    try:
        webbrowser.open(url, new=2)
    except Exception:  # noqa: BLE001 - never break the transcript on a bad open
        pass


def insert_markdown(
    text: tk.Text,
    md: str,
    *,
    base_tag: str = "assistant",
) -> None:
    """Parse ``md`` and insert tagged segments at the end of ``text``.

    ``text`` must already be in ``state="normal"``. Does not toggle widget state.
    http(s) link segments are clickable (opens in the default browser).
    """
    tags_base: tuple[str, ...] = (base_tag,) if base_tag in _BASE_TAGS or base_tag else ()
    link_i = 0
    for seg in parse_markdown_subset(md):
        if not seg:
            continue
        seg_tag = str(seg[0])
        chunk = str(seg[1]) if len(seg) > 1 else ""
        if not chunk and seg_tag != "link":
            continue
        md_tag = _md_tag_name(seg_tag)
        tags: tuple[str, ...] = (*tags_base, md_tag) if tags_base else (md_tag,)
        if seg_tag == "link":
            href = str(seg[2]) if len(seg) > 2 else ""
            if not href:
                text.insert(tk.END, chunk, tags if tags_base else ("md_plain",))
                continue
            link_i += 1
            link_tag = f"md_link_{link_i}"
            text.tag_configure(link_tag, foreground=text.tag_cget("md_link", "foreground") or "#22d3ee", underline=True)
            text.tag_bind(link_tag, "<Button-1>", lambda _e, u=href: _open_url(u))
            text.tag_bind(link_tag, "<Enter>", lambda _e: text.configure(cursor="hand2"))
            text.tag_bind(link_tag, "<Leave>", lambda _e: text.configure(cursor=""))
            text.insert(tk.END, chunk, (*tags, link_tag))
            continue
        text.insert(tk.END, chunk, tags)


def apply_markdown_to_text(
    text: tk.Text,
    md: str,
    *,
    colors: dict[str, str] | None = None,
    base_tag: str = "assistant",
    clear: bool = False,
) -> None:
    """Convenience: optionally clear, configure tags, insert markdown, leave disabled."""
    was = str(text.cget("state"))
    text.configure(state="normal")
    if clear:
        text.delete("1.0", tk.END)
    if colors:
        configure_markdown_tags(text, colors)
    insert_markdown(text, md, base_tag=base_tag)
    if was == "disabled":
        text.configure(state="disabled")
