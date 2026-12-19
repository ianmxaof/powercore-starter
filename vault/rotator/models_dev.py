"""Overlay metadata from models.dev (MIT) onto Rotator model rows.

Live GET /models stays source of truth for what is callable. This fills gaps:
context length, input/output $/MTok, tool_call / reasoning flags, display name.

Catalog: https://models.dev/api.json  ·  source: https://github.com/anomalyco/models.dev
"""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from vault.paths import rotator_dir

logger = logging.getLogger(__name__)

DEFAULT_URL = "https://models.dev/api.json?type=all"
CACHE_NAME = "models_dev_api.json"
META_NAME = "models_dev_meta.json"
STALE_AFTER_DAYS = 7

# Rotator classify provider → models.dev provider id
_PROVIDER_ALIASES: dict[str, str] = {
    "gemini": "google",
    "google": "google",
    "zai": "zhipuai",
    "zlm": "zhipuai",
    "moonshot": "moonshotai",
    "xiaomi_mimo": "xiaomi",
    "cloudflare": "cloudflare-workers-ai",
    "together": "togetherai",
    "fireworks": "fireworks-ai",
    "github": "github-models",
    "azure": "azure",
    "bedrock": "amazon-bedrock",
    "vertex": "google-vertex",
}

_CACHE_DOC: dict[str, Any] | None = None
_INDEX: dict[str, dict[str, Any]] | None = None


def cache_path() -> Path:
    return rotator_dir() / CACHE_NAME


def meta_path() -> Path:
    return rotator_dir() / META_NAME


def clear_memory_cache() -> None:
    global _CACHE_DOC, _INDEX
    _CACHE_DOC = None
    _INDEX = None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_iso(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


def is_cache_stale(*, now: datetime | None = None, max_age_days: int = STALE_AFTER_DAYS) -> bool:
    meta = {}
    try:
        meta = json.loads(meta_path().read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        if not cache_path().is_file():
            return True
        # Cache file without meta → treat as stale so we refresh soon
        return True
    fetched = _parse_iso(meta.get("fetched_at"))
    if not fetched:
        return True
    return (_now() if now is None else now) - fetched > timedelta(days=max_age_days)


def fetch_catalog(*, url: str = DEFAULT_URL, timeout_s: float = 45.0) -> dict[str, Any]:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "PowerCore-Rotator/models-dev-sync", "Accept": "application/json"},
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:  # noqa: S310 - fixed HTTPS catalog
        raw = resp.read()
    doc = json.loads(raw.decode("utf-8"))
    if not isinstance(doc, dict):
        raise ValueError("models.dev api.json: expected object keyed by provider")
    return doc


def save_catalog(doc: dict[str, Any], *, fetched_at: datetime | None = None) -> Path:
    rotator_dir().mkdir(parents=True, exist_ok=True)
    path = cache_path()
    path.write_text(json.dumps(doc, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    meta = {
        "fetched_at": (fetched_at or _now()).isoformat().replace("+00:00", "Z"),
        "source": DEFAULT_URL,
        "github": "https://github.com/anomalyco/models.dev",
        "license": "MIT",
        "provider_count": len(doc),
    }
    meta_path().write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    clear_memory_cache()
    return path


def sync_catalog(
    *,
    force: bool = False,
    url: str = DEFAULT_URL,
    timeout_s: float = 45.0,
) -> dict[str, Any]:
    """Download catalog when missing/stale (or force). Returns {ok, fetched, path?, error?}."""
    if not force and not is_cache_stale() and cache_path().is_file():
        return {"ok": True, "fetched": False, "path": str(cache_path()), "stale": False}
    try:
        doc = fetch_catalog(url=url, timeout_s=timeout_s)
        path = save_catalog(doc)
        return {
            "ok": True,
            "fetched": True,
            "path": str(path),
            "provider_count": len(doc),
        }
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, ValueError, OSError) as e:
        logger.warning("models.dev sync failed: %s", e)
        return {"ok": False, "fetched": False, "error": str(e), "stale": is_cache_stale()}


def load_catalog() -> dict[str, Any]:
    global _CACHE_DOC
    if _CACHE_DOC is not None:
        return _CACHE_DOC
    path = cache_path()
    if not path.is_file():
        _CACHE_DOC = {}
        return _CACHE_DOC
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        _CACHE_DOC = doc if isinstance(doc, dict) else {}
    except Exception:  # noqa: BLE001
        _CACHE_DOC = {}
    return _CACHE_DOC


def _norm_model_key(model_id: str) -> str:
    mid = (model_id or "").strip()
    if "/" in mid:
        # openrouter-style org/name — keep full; also index bare leaf
        return mid.lower()
    return mid.lower()


def _build_index(doc: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Keys: ``provider_id::model_id_lower`` and ``provider_id::leaf``."""
    out: dict[str, dict[str, Any]] = {}
    for pid, pdata in doc.items():
        if not isinstance(pdata, dict):
            continue
        models = pdata.get("models") or {}
        if not isinstance(models, dict):
            continue
        for _key, m in models.items():
            if not isinstance(m, dict):
                continue
            mid = str(m.get("id") or _key or "").strip()
            if not mid:
                continue
            entry = _public_entry(pid, m, mid)
            out[f"{pid}::{mid.lower()}"] = entry
            leaf = mid.split("/")[-1].lower()
            out.setdefault(f"{pid}::{leaf}", entry)
    return out


def _public_entry(provider_id: str, m: dict[str, Any], mid: str) -> dict[str, Any]:
    cost = m.get("cost") if isinstance(m.get("cost"), dict) else {}
    limit = m.get("limit") if isinstance(m.get("limit"), dict) else {}
    ctx = limit.get("context")
    try:
        ctx_i = int(ctx) if ctx is not None else None
    except (TypeError, ValueError):
        ctx_i = None
    try:
        inp = float(cost["input"]) if cost.get("input") is not None else None
    except (TypeError, ValueError, KeyError):
        inp = None
    try:
        outp = float(cost["output"]) if cost.get("output") is not None else None
    except (TypeError, ValueError, KeyError):
        outp = None
    return {
        "source": "models.dev",
        "provider_id": provider_id,
        "model_id": mid,
        "name": m.get("name") or mid,
        "context_length": ctx_i,
        "output_limit": limit.get("output"),
        "cost_input": inp,
        "cost_output": outp,
        "tool_call": bool(m.get("tool_call")),
        "reasoning": bool(m.get("reasoning")),
        "attachment": bool(m.get("attachment")),
        "family": m.get("family"),
        "canonical_model_id": m.get("canonical_model_id"),
    }


def get_index() -> dict[str, dict[str, Any]]:
    global _INDEX
    if _INDEX is not None:
        return _INDEX
    _INDEX = _build_index(load_catalog())
    return _INDEX


def resolve_provider_id(provider: str) -> str:
    p = (provider or "").strip().lower()
    return _PROVIDER_ALIASES.get(p, p)


def lookup(provider: str | None, model_id: str | None) -> dict[str, Any] | None:
    """Return public metadata for a Rotator hop model, or None."""
    prov = resolve_provider_id(provider or "")
    mid = (model_id or "").strip()
    if not prov or not mid:
        return None
    idx = get_index()
    if not idx:
        return None
    key = f"{prov}::{mid.lower()}"
    if key in idx:
        return dict(idx[key])
    leaf = mid.split("/")[-1].lower()
    hit = idx.get(f"{prov}::{leaf}")
    return dict(hit) if hit else None


def enrich_row(row: dict[str, Any]) -> dict[str, Any]:
    """Attach models.dev fields; fill empty context_length from catalog."""
    meta = lookup(row.get("provider"), row.get("model_id"))
    if not meta:
        return row
    out = dict(row)
    out["models_dev"] = meta
    if out.get("context_length") in (None, "", 0) and meta.get("context_length"):
        out["context_length"] = meta["context_length"]
        out["context_length_source"] = "models.dev"
    elif out.get("context_length") and meta.get("context_length"):
        out["context_length_source"] = out.get("context_length_source") or "live"
    if meta.get("name"):
        out["display_name"] = meta["name"]
    if meta.get("cost_input") is not None or meta.get("cost_output") is not None:
        out["cost_input"] = meta.get("cost_input")
        out["cost_output"] = meta.get("cost_output")
    out["tool_call"] = meta.get("tool_call")
    out["reasoning"] = meta.get("reasoning")
    return out


def enrich_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not rows:
        return rows
    if not get_index():
        return rows
    return [enrich_row(r) for r in rows]


def pricing_entries_from_catalog(
    *,
    providers: list[str] | None = None,
    max_models: int = 400,
) -> dict[str, dict[str, float]]:
    """Build model_pricing.json ``models`` map from the cached catalog."""
    doc = load_catalog()
    want = {resolve_provider_id(p) for p in (providers or [])} if providers else None
    out: dict[str, dict[str, float]] = {}
    for pid, pdata in doc.items():
        if want is not None and pid not in want:
            continue
        if not isinstance(pdata, dict):
            continue
        models = pdata.get("models") or {}
        if not isinstance(models, dict):
            continue
        for _k, m in models.items():
            if not isinstance(m, dict):
                continue
            mid = str(m.get("id") or _k or "").strip()
            cost = m.get("cost") if isinstance(m.get("cost"), dict) else None
            if not mid or not cost:
                continue
            try:
                inp = float(cost.get("input", 0) or 0)
                outp = float(cost.get("output", 0) or 0)
            except (TypeError, ValueError):
                continue
            # Skip pure audio/whisper-ish zero-context noise if both zero and no chat tools
            out[f"{pid}/{mid}"] = {"input": inp, "output": outp}
            if len(out) >= max_models:
                return out
    return out


