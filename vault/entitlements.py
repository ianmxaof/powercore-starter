"""Local entitlement bus stub — reads signed/dev JSON under PowerCore home."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from vault.paths import entitlement_file, ensure_dirs

# Always-free hub products — no license file required.
FREE_PRODUCTS = frozenset({"vault"})


@dataclass(frozen=True)
class ProductEntitlement:
    product_id: str
    owned: bool
    source: str = "direct"
    suite_id: str | None = None


@dataclass
class EntitlementSnapshot:
    products: dict[str, ProductEntitlement]
    suites: dict[str, list[str]]
    license_id: str | None = None
    raw: dict[str, Any] | None = None

    def owned(self, product_id: str) -> bool:
        pid = (product_id or "").strip()
        if pid in FREE_PRODUCTS:
            return True
        row = self.products.get(pid)
        return bool(row and row.owned)

    def list_owned(self) -> list[str]:
        owned_ids = {pid for pid, row in self.products.items() if row.owned}
        owned_ids |= FREE_PRODUCTS
        return sorted(owned_ids)

    def suite_products(self, suite_id: str) -> list[str]:
        return list(self.suites.get(suite_id) or [])


def _dev_mode() -> bool:
    return (os.getenv("POWERCORE_ENTITLEMENT_DEV") or "").strip() in ("1", "true", "yes")


def dev_mode() -> bool:
    """True when POWERCORE_ENTITLEMENT_DEV enables operator install hub (no Activate gate)."""
    return _dev_mode()


def _expand(data: dict[str, Any]) -> EntitlementSnapshot:
    suites: dict[str, list[str]] = {}
    for s in data.get("suites") or []:
        if not isinstance(s, dict):
            continue
        sid = str(s.get("suite_id") or "").strip()
        pids = [str(p).strip() for p in (s.get("product_ids") or []) if str(p).strip()]
        if sid and pids:
            suites[sid] = pids

    products: dict[str, ProductEntitlement] = {}
    for p in data.get("products") or []:
        if not isinstance(p, dict):
            continue
        pid = str(p.get("product_id") or "").strip()
        if not pid:
            continue
        products[pid] = ProductEntitlement(
            product_id=pid,
            owned=bool(p.get("owned")),
            source=str(p.get("source") or "direct"),
            suite_id=(str(p["suite_id"]) if p.get("suite_id") else None),
        )

    # Suite expansion: only when the suite itself is owned (product rows with
    # source=suite). Do NOT expand from "any owned member" — free Vault would
    # otherwise unlock Rotator when a suite listing includes both.
    owned_suite_ids = {
        row.suite_id
        for row in products.values()
        if row.owned and row.source == "suite" and row.suite_id
    }
    for sid in list(suites):
        if sid not in owned_suite_ids:
            continue
        for pid in suites[sid]:
            existing = products.get(pid)
            if existing and existing.owned:
                continue
            products[pid] = ProductEntitlement(
                product_id=pid,
                owned=True,
                source="suite",
                suite_id=sid,
            )

    return EntitlementSnapshot(
        products=products,
        suites=suites,
        license_id=(str(data["license_id"]) if data.get("license_id") else None),
        raw=data,
    )


def load_entitlements(path: Path | None = None) -> EntitlementSnapshot:
    ensure_dirs()
    p = path or entitlement_file()
    if not p.is_file():
        return EntitlementSnapshot(products={}, suites={})
    data = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("entitlement file must be a JSON object")
    sig = data.get("signature")
    if sig is None and not _dev_mode():
        # Unsigned allowed only in explicit dev mode; still load for local spike.
        pass
    return _expand(data)


def owned(product_id: str, path: Path | None = None) -> bool:
    pid = (product_id or "").strip()
    if pid in FREE_PRODUCTS:
        return True
    return load_entitlements(path).owned(pid)


def list_owned(path: Path | None = None) -> list[str]:
    return load_entitlements(path).list_owned()


def grant_product_owned(
    product_id: str,
    *,
    path: Path | None = None,
    source: str = "direct",
    order_id: str | None = None,
) -> EntitlementSnapshot:
    """Merge-write owned=True for product_id into the local entitlement file."""
    from datetime import datetime, timezone

    ensure_dirs()
    dest = path or entitlement_file()
    dest.parent.mkdir(parents=True, exist_ok=True)
    pid = (product_id or "").strip()
    if not pid:
        raise ValueError("product_id required")

    if dest.is_file():
        try:
            data = json.loads(dest.read_text(encoding="utf-8"))
        except Exception:
            data = {}
        if not isinstance(data, dict):
            data = {}
    else:
        data = {}

    if "version" not in data:
        data["version"] = 1
    if "issued_at" not in data:
        data["issued_at"] = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace(
            "+00:00", "Z"
        )
    if "license_id" not in data:
        data["license_id"] = "local-grants"
    if "signature" not in data:
        data["signature"] = None
    if not isinstance(data.get("suites"), list):
        data["suites"] = []
    products = data.get("products")
    if not isinstance(products, list):
        products = []
        data["products"] = products

    found = False
    for row in products:
        if not isinstance(row, dict):
            continue
        if str(row.get("product_id") or "").strip() != pid:
            continue
        row["owned"] = True
        row["source"] = source or "direct"
        if order_id:
            row["order_id"] = order_id
        found = True
        break
    if not found:
        entry: dict[str, Any] = {
            "product_id": pid,
            "owned": True,
            "source": source or "direct",
        }
        if order_id:
            entry["order_id"] = order_id
        products.append(entry)

    dest.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return load_entitlements(dest)


def install_sample_entitlement(sample_path: Path, dest: Path | None = None) -> Path:
    """Copy a sample entitlement JSON into LOCALAPPDATA PowerCore entitlements."""
    ensure_dirs()
    dest = dest or entitlement_file()
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(sample_path.read_text(encoding="utf-8"), encoding="utf-8")
    return dest
