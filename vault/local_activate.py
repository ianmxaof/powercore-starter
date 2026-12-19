"""Pre-store products that Activate grants locally (no store checkout yet)."""

from __future__ import annotations

from vault.entitlements import EntitlementSnapshot, grant_product_owned

# Separate extension SKUs not yet store-listed — Activate writes a local license row.
PRESTORE_LOCAL_ACTIVATE = frozenset({"threat-monitor", "text-expander", "search-answer"})


def can_local_activate(product_id: str) -> bool:
    return (product_id or "").strip() in PRESTORE_LOCAL_ACTIVATE


def try_local_activate(product_id: str) -> EntitlementSnapshot | None:
    """Grant ownership when product_id is a pre-store local Activate SKU."""
    pid = (product_id or "").strip()
    if not can_local_activate(pid):
        return None
    return grant_product_owned(pid, source="direct")
