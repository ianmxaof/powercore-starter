"""Pure helpers for Settings Products row button actions."""

from __future__ import annotations

from typing import Any

OFFLINE_CATALOG_HINT = (
    "Store catalog didn't load — showing owned and installed only."
)

OPERATOR_HINT = (
    "Operator mode: Install and Uninstall do not need Activate. "
    "Open launches. Activate still buys a license when you want one."
)


def shelf_button_action(row: dict[str, Any]) -> str:
    """Trust API action; normalize unknown to activate/open/install safely."""
    action = str(row.get("action") or "").strip().lower()
    if action in {"open", "install", "activate", "uninstall"}:
        return action
    actions = row.get("actions")
    if isinstance(actions, list) and actions:
        first = str(actions[0] or "").strip().lower()
        if first in {"open", "install", "activate", "uninstall"}:
            return first
    if row.get("owned") and row.get("installed"):
        return "open"
    if row.get("owned"):
        return "install"
    if row.get("operator_mode") and not row.get("installed"):
        return "install"
    return "activate"


def shelf_row_actions(row: dict[str, Any]) -> list[str]:
    """Ordered buttons for a row; falls back to primary action only."""
    raw = row.get("actions")
    if isinstance(raw, list) and raw:
        out: list[str] = []
        for a in raw:
            s = str(a or "").strip().lower()
            if s in {"open", "install", "activate", "uninstall"} and s not in out:
                out.append(s)
        if out:
            return out
    return [shelf_button_action(row)]


def offline_catalog_hint(shelf: dict[str, Any]) -> str | None:
    """Short status when store catalog/cache is empty; operator hint otherwise."""
    if shelf.get("offline"):
        return OFFLINE_CATALOG_HINT
    products = shelf.get("products") or []
    if any(isinstance(r, dict) and r.get("operator_mode") for r in products):
        return OPERATOR_HINT
    return None
