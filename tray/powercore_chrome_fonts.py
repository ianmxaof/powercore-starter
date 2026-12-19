"""PowerCore Chrome — typography (Inter-class default).

Locked UI stack: Inter → DM Sans → Roboto → system-ui.
Locked mono: Cascadia Code → JetBrains Mono → Consolas.

All PowerCore branded products use this Inter-class UI stack.
"""

from __future__ import annotations

# CSS / web stack (order = preference).
FONT_UI_CSS = '"Inter", "DM Sans", "Roboto", system-ui, sans-serif'
FONT_MONO_CSS = '"Cascadia Code", "JetBrains Mono", "IBM Plex Mono", "Consolas", monospace'

# Tk / WinForms family names to try (first installed wins).
_UI_CANDIDATES = (
    "Inter",
    "DM Sans",
    "Roboto",
    "Segoe UI",  # last-resort OS face if Inter-class not installed
)
_MONO_CANDIDATES = (
    "Cascadia Code",
    "JetBrains Mono",
    "Consolas",
    "IBM Plex Mono",
)

# Preferred Inter-class families (for docs / tests).
INTER_CLASS = frozenset({"inter", "dm sans", "roboto"})

_resolved_ui: str | None = None
_resolved_mono: str | None = None


def _installed_families() -> set[str]:
    try:
        import tkinter as tk
        import tkinter.font as tkfont

        root = tk._default_root  # type: ignore[attr-defined]
        owned = False
        if root is None:
            root = tk.Tk()
            root.withdraw()
            owned = True
        try:
            return {str(n) for n in tkfont.families(root)}
        finally:
            if owned:
                root.destroy()
    except Exception:
        pass
    try:
        from System.Drawing.Text import InstalledFontCollection  # type: ignore

        return {f.Name for f in InstalledFontCollection().Families}
    except Exception:
        return set()


def resolve_ui_font() -> str:
    """Return an installed UI family, preferring Inter-class."""
    global _resolved_ui
    if _resolved_ui:
        return _resolved_ui
    installed = {n.lower(): n for n in _installed_families()}
    for name in _UI_CANDIDATES:
        hit = installed.get(name.lower())
        if hit:
            _resolved_ui = hit
            return hit
    _resolved_ui = "Inter"
    return _resolved_ui


def resolve_mono_font() -> str:
    global _resolved_mono
    if _resolved_mono:
        return _resolved_mono
    installed = {n.lower(): n for n in _installed_families()}
    for name in _MONO_CANDIDATES:
        hit = installed.get(name.lower())
        if hit:
            _resolved_mono = hit
            return hit
    _resolved_mono = "Consolas"
    return _resolved_mono


def ui_font(size: int = 9, weight: str = "normal") -> tuple:
    """Tk font tuple: (family, size) or (family, size, weight)."""
    family = resolve_ui_font()
    w = (weight or "normal").lower()
    if w in ("bold", "italic", "bold italic", "underline"):
        return (family, int(size), w)
    return (family, int(size))


def mono_font(size: int = 9, weight: str = "normal") -> tuple:
    family = resolve_mono_font()
    w = (weight or "normal").lower()
    if w in ("bold", "italic", "bold italic", "underline"):
        return (family, int(size), w)
    return (family, int(size))
