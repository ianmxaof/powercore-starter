"""Fetch / cache the powercore.app product catalog for Vault Settings shelf."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from vault.paths import ensure_dirs, powercore_root

STORE_ORIGIN = (os.getenv("POWERCORE_STORE_ORIGIN") or "https://powercore.app").rstrip("/")
CATALOG_URL = f"{STORE_ORIGIN}/data/products.json"
DEFAULT_TIMEOUT = float((os.getenv("POWERCORE_STORE_CATALOG_TIMEOUT") or "4").strip() or "4")


def catalog_cache_path() -> Path:
    override = (os.getenv("POWERCORE_STORE_CATALOG_CACHE") or "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return powercore_root() / "cache" / "products.json"


def _write_cache(products: list[dict[str, Any]]) -> None:
    ensure_dirs()
    path = catalog_cache_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(products, indent=2), encoding="utf-8")


def _read_cache() -> list[dict[str, Any]]:
    path = catalog_cache_path()
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return []
    return [p for p in data if isinstance(p, dict)] if isinstance(data, list) else []


def _sibling_store_catalog_path() -> Path | None:
    """Local catalog file from POWERCORE_STORE_CATALOG_FILE (offline / testing)."""
    override = (os.getenv("POWERCORE_STORE_CATALOG_FILE") or "").strip()
    if not override:
        return None
    p = Path(override).expanduser()
    return p if p.is_file() else None


def _read_sibling_catalog() -> list[dict[str, Any]]:
    path = _sibling_store_catalog_path()
    if path is None:
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return []
    products = [p for p in data if isinstance(p, dict)] if isinstance(data, list) else []
    if products:
        try:
            _write_cache(products)
        except Exception:
            pass
    return products


def fetch_catalog(*, timeout: float | None = None, use_network: bool = True) -> list[dict[str, Any]]:
    """Load products.json from network (preferred), then cache, then POWERCORE_STORE_CATALOG_FILE."""
    offline = (os.getenv("POWERCORE_STORE_CATALOG_OFFLINE") or "").strip() in (
        "1",
        "true",
        "yes",
    )
    if use_network and not offline:
        try:
            req = urllib.request.Request(
                CATALOG_URL,
                headers={"Accept": "application/json", "User-Agent": "PowerCore-Vault/0.1"},
                method="GET",
            )
            with urllib.request.urlopen(req, timeout=timeout or DEFAULT_TIMEOUT) as resp:
                raw = resp.read().decode("utf-8")
            data = json.loads(raw)
            products = [p for p in data if isinstance(p, dict)] if isinstance(data, list) else []
            if products:
                try:
                    _write_cache(products)
                except Exception:
                    pass
                return products
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError, json.JSONDecodeError):
            pass
    cached = _read_cache()
    if cached:
        return cached
    return _read_sibling_catalog()


def has_stripe_price(product: dict[str, Any]) -> bool:
    return str(product.get("stripePriceId") or "").strip().startswith("price_")


def product_checkout_ready(product: dict[str, Any]) -> bool:
    """True when catalog row can accept a Stripe Buy (active + price id)."""
    if not product or product.get("active") is not True:
        return False
    return has_stripe_price(product)


def product_store_url(product: dict[str, Any]) -> str:
    """Canonical product page — matches store catalog.js productHref()."""
    slug = str(product.get("slug") or product.get("id") or "").strip()
    if slug:
        return f"{STORE_ORIGIN}/products/view/?slug={urllib.parse.quote(slug)}"
    return STORE_ORIGIN


def product_store_url_for_id(product_id: str) -> str:
    pid = (product_id or "").strip()
    if not pid:
        return STORE_ORIGIN
    return f"{STORE_ORIGIN}/products/view/?slug={urllib.parse.quote(pid)}"


def expand_candidates(
    products: list[dict[str, Any]],
    *,
    owned_ids: set[str],
) -> list[dict[str, Any]]:
    """Catalog rows not owned — featured first, then name."""
    rows: list[dict[str, Any]] = []
    for p in products:
        pid = str(p.get("id") or p.get("slug") or "").strip()
        if not pid or pid in owned_ids:
            continue
        rows.append(p)

    def sort_key(p: dict[str, Any]) -> tuple:
        featured = 0 if p.get("featured") else 1
        name = str(p.get("name") or p.get("id") or "").lower()
        return (featured, name)

    rows.sort(key=sort_key)
    return rows


def default_vault_success_url(order_id: str, product_id: str) -> str:
    """Stripe successUrl template that returns into Vault via deep link."""
    oid = urllib.parse.quote((order_id or "").strip() or "pending", safe="")
    pid = urllib.parse.quote((product_id or "").strip() or "unknown", safe="")
    return (
        "powercore://checkout/done?"
        f"order_id={oid}&session_id={{CHECKOUT_SESSION_ID}}&product_id={pid}"
    )


def start_stripe_checkout(
    product_id: str,
    *,
    success_url: str | None = None,
    cancel_url: str | None = None,
    timeout: float = 12.0,
) -> dict[str, Any]:
    """POST /api/checkout — returns {ok, url?, error?, orderId?}."""
    pid = (product_id or "").strip()
    if not pid:
        return {"ok": False, "error": "product_id required"}
    payload_body: dict[str, Any] = {"productId": pid, "method": "stripe"}
    if success_url:
        payload_body["successUrl"] = success_url
    if cancel_url:
        payload_body["cancelUrl"] = cancel_url
    body = json.dumps(payload_body).encode("utf-8")
    req = urllib.request.Request(
        f"{STORE_ORIGIN}/api/checkout",
        data=body,
        headers={
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": "PowerCore-Vault/0.1",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            payload = json.loads(raw) if raw else {}
        url = payload.get("url")
        if url:
            return {"ok": True, "url": str(url), "orderId": payload.get("orderId")}
        return {"ok": False, "error": str(payload.get("error") or "No checkout URL")}
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8")
        try:
            payload = json.loads(raw)
            err = str(payload.get("error") or raw)
        except Exception:
            err = raw or str(e)
        return {"ok": False, "error": err, "status": e.code}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def fetch_order_status(
    *,
    order_id: str | None = None,
    session_id: str | None = None,
    timeout: float = 8.0,
) -> dict[str, Any]:
    """GET /api/order — returns {ok, status?, productId?, paid?, error?}."""
    q: list[str] = []
    if order_id:
        q.append(f"order_id={urllib.parse.quote(str(order_id).strip())}")
    if session_id:
        q.append(f"session_id={urllib.parse.quote(str(session_id).strip())}")
    if not q:
        return {"ok": False, "error": "order_id or session_id required", "paid": False}
    req = urllib.request.Request(
        f"{STORE_ORIGIN}/api/order?{'&'.join(q)}",
        headers={"Accept": "application/json", "User-Agent": "PowerCore-Vault/0.1"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            payload = json.loads(raw) if raw else {}
        status = str(payload.get("status") or "")
        paid = status == "paid"
        return {
            "ok": True,
            "status": status,
            "productId": payload.get("productId"),
            "paid": paid,
            "id": payload.get("id"),
        }
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8")
        try:
            payload = json.loads(raw)
            err = str(payload.get("error") or raw)
        except Exception:
            err = raw or str(e)
        return {"ok": False, "error": err, "paid": False, "status": e.code}
    except Exception as e:
        return {"ok": False, "error": str(e), "paid": False}
