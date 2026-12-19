"""Build Settings shelf payload: primary Products list (+ legacy installed/expand)."""

from __future__ import annotations

from typing import Any

from vault import entitlements
from vault import product_presence as presence
from vault import store_catalog
from vault.install_registry import resolve_local_installer

# Re-export for callers / tests that import from shelf.
HUB_PREINSTALLS = presence.HUB_PREINSTALLS


def _row(
    product_id: str,
    *,
    owned: bool,
    installed: bool,
    name: str | None = None,
    tagline: str | None = None,
    price_usd: float | None = None,
    checkout_ready: bool = False,
    store_url: str | None = None,
    featured: bool = False,
    has_artifact: bool = False,
    installer_path: str | None = None,
) -> dict[str, Any]:
    pid = product_id.strip()
    operator = entitlements.dev_mode()
    actions = presence.derive_row_actions(
        owned=owned,
        installed=installed,
        product_id=pid,
        operator_mode=operator,
    )
    primary = actions[0] if actions else presence.derive_action(
        owned=owned, installed=installed, operator_mode=operator
    )
    return {
        "product_id": pid,
        "owned": owned,
        "installed": installed,
        "label": name or presence.friendly_label(pid),
        "tagline": tagline or "",
        "price_usd": price_usd,
        "checkout_ready": checkout_ready,
        "store_url": store_url or presence.store_url(pid),
        "action": primary,
        "actions": actions,
        "can_uninstall": presence.can_uninstall(pid, installed=installed),
        "featured": featured,
        "has_artifact": has_artifact,
        "installer_path": installer_path,
        "operator_mode": operator,
    }


def _products_sort_key(r: dict[str, Any]) -> tuple:
    owned = bool(r.get("owned"))
    owned_rank = 0 if owned else 1
    featured_rank = 0 if (not owned and r.get("featured")) else (0 if owned else 1)
    label = str(r.get("label") or "").lower()
    return (owned_rank, featured_rank, label)


def build_shelf(*, use_network: bool = True) -> dict[str, Any]:
    snap = entitlements.load_entitlements()
    owned_ids = set(snap.list_owned())
    catalog = store_catalog.fetch_catalog(use_network=use_network)
    by_id: dict[str, dict[str, Any]] = {}
    for p in catalog:
        pid = str(p.get("id") or p.get("slug") or "").strip()
        if pid:
            by_id[pid] = p

    detector_ids = set(presence.known_detector_ids())
    detected_ids = set(presence.list_installed(sorted(detector_ids | owned_ids | set(by_id))))

    def enrich(pid: str, *, owned: bool, installed: bool) -> dict[str, Any]:
        cat = by_id.get(pid) or {}
        price = cat.get("priceUsd")
        try:
            price_f = float(price) if price is not None else None
        except (TypeError, ValueError):
            price_f = None
        art = cat.get("artifact") if isinstance(cat.get("artifact"), dict) else {}
        has_artifact = bool(str(art.get("r2Key") or "").strip())
        catalog_installer = (
            str(cat.get("installerPath") or cat.get("installer_path") or "").strip() or None
        )
        local = resolve_local_installer(pid)
        installer_path = str(local) if local is not None else catalog_installer
        return _row(
            pid,
            owned=owned,
            installed=installed,
            name=str(cat.get("name") or "") or None,
            tagline=str(cat.get("tagline") or cat.get("description") or "") or None,
            price_usd=price_f,
            checkout_ready=store_catalog.product_checkout_ready(cat) if cat else False,
            store_url=store_catalog.product_store_url(cat) if cat else None,
            featured=bool(cat.get("featured")),
            has_artifact=has_artifact,
            installer_path=installer_path,
        )

    # Legacy Installed list: licensed ∪ detected. Hub modules count as installed when owned.
    primary_ids = owned_ids | detected_ids
    installed_rows: list[dict[str, Any]] = []
    for pid in sorted(primary_ids):
        owned = pid in owned_ids
        on_disk = pid in detected_ids or (owned and pid in HUB_PREINSTALLS)
        # Owned hub products are Open-able from Settings even if detector missed them.
        installed_flag = on_disk or owned
        installed_rows.append(enrich(pid, owned=owned, installed=installed_flag))

    licensed_rows = [r for r in installed_rows if r["owned"]]

    expand_src = store_catalog.expand_candidates(catalog, owned_ids=owned_ids)
    expand_rows: list[dict[str, Any]] = []
    for cat in expand_src:
        pid = str(cat.get("id") or cat.get("slug") or "").strip()
        if not pid:
            continue
        expand_rows.append(enrich(pid, owned=False, installed=pid in detected_ids))

    # Primary Products list: catalog ∪ owned ∪ detected (truthful installed for Install).
    product_ids = owned_ids | detected_ids | set(by_id)
    product_rows: list[dict[str, Any]] = []
    for pid in product_ids:
        owned = pid in owned_ids
        on_disk = pid in detected_ids or (owned and pid in HUB_PREINSTALLS)
        product_rows.append(enrich(pid, owned=owned, installed=on_disk))
    product_rows.sort(key=_products_sort_key)

    return {
        "store_url": store_catalog.STORE_ORIGIN,
        "products": product_rows,
        "installed": installed_rows,
        "licensed": licensed_rows,
        "expand": expand_rows,
        "catalog_count": len(catalog),
        "offline": len(catalog) == 0,
    }


def reconcile_shelf_presence(shelf: dict[str, Any]) -> dict[str, Any]:
    """Overwrite installed/actions from local presence (daemon shelf can lag).

    Vault hard rule: Installed vs Available must reflect on-disk truth after
    Install/Uninstall and on every Products paint — never trust a stale daemon
    `installed: false` when the MSI payload is already under PowerCore\\bin.
    """
    if not isinstance(shelf, dict):
        return shelf
    from vault.install_registry import resolve_local_installer

    for key in ("products", "installed", "licensed", "expand"):
        rows = shelf.get(key)
        if not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, dict):
                continue
            pid = str(row.get("product_id") or "").strip()
            if not pid:
                continue
            on_disk = presence.is_installed(pid)
            owned = bool(row.get("owned"))
            operator = bool(row.get("operator_mode"))
            actions = presence.derive_row_actions(
                owned=owned,
                installed=on_disk,
                product_id=pid,
                operator_mode=operator,
            )
            row["installed"] = on_disk
            row["actions"] = actions
            row["action"] = actions[0] if actions else presence.derive_action(
                owned=owned, installed=on_disk, operator_mode=operator
            )
            row["can_uninstall"] = presence.can_uninstall(pid, installed=on_disk)
            if not str(row.get("installer_path") or "").strip():
                local = resolve_local_installer(pid)
                if local is not None:
                    row["installer_path"] = str(local)
    return shelf
