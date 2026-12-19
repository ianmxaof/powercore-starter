"""In-process last scannable Hub tab URL for MCP URL prep."""

from __future__ import annotations

import re

_URL = ""

_BAD = re.compile(r"^(chrome|chrome-extension|edge|about|devtools):", re.I)


def clear_active_tab_url() -> None:
    global _URL
    _URL = ""


def set_active_tab_url(url: str) -> None:
    global _URL
    _URL = str(url or "").strip()


def get_active_tab_url() -> str:
    return _URL


def is_scannable_tab_url(url: str) -> bool:
    u = str(url or "").strip()
    if not u or _BAD.match(u):
        return False
    low = u.lower()
    return low.startswith("http://") or low.startswith("https://")
