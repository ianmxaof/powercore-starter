"""Buyer vs operator runtime defaults for Vault processes."""

from __future__ import annotations

import sys


def is_frozen_buyer_runtime() -> bool:
    """True for PyInstaller (or similar) frozen binaries — treat as buyer install."""
    return bool(getattr(sys, "frozen", False))


def apply_dev_entitlement_default() -> None:
    """No automatic unlock in PowerCore Starter.

    Free features need no entitlement. Developers can export ``POWERCORE_ENTITLEMENT_DEV=1``
    explicitly; it is never set on their behalf.
    """
    return
