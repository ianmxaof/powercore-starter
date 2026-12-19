"""Local model-row cache + hop refresh (OpenAI-compatible GET /models)."""

from __future__ import annotations

import sqlite3
import threading
from contextlib import closing
from datetime import datetime, timedelta, timezone
from typing import Any, Callable
from urllib.parse import urlparse

from vault.paths import ensure_dirs, rotator_index_db_path
from vault.rotator.activation import model_activation_state

# Featherless (Cloudflare) returns 404 "Gone." for non-browser User-Agents.
# Copied from notes-app openaiCompatible.ts BROWSER_LIKE_USER_AGENT.
_BROWSER_LIKE_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36 PowerCore-Vault/0.1"
)

# Serialize SQLite writes when refresh_hop runs in parallel.
_INDEX_LOCK = threading.Lock()

FetchModels = Callable[[str, str], list[str]]


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


_SCHEMA_READY: set[str] = set()


def _connect() -> sqlite3.Connection:
    ensure_dirs()
    path = rotator_index_db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=10.0)
    conn.row_factory = sqlite3.Row
    key = str(path)
    if key in _SCHEMA_READY and path.exists():
        return conn  # the ask hot path reads/writes the health ledger on every call: skip the DDL
    conn.execute("PRAGMA journal_mode=WAL")
    _ensure_schema(conn)
    _SCHEMA_READY.add(key)
    return conn


def _ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS models (
            provider TEXT NOT NULL,
            model_id TEXT NOT NULL,
            stale INTEGER NOT NULL DEFAULT 0,
            fetched_at TEXT NOT NULL,
            PRIMARY KEY (provider, model_id)
        );
        CREATE TABLE IF NOT EXISTS provider_state (
            provider TEXT PRIMARY KEY,
            models_endpoint_ok INTEGER,
            models_error TEXT,
            exhausted INTEGER NOT NULL DEFAULT 0,
            usage_remaining REAL,
            last_refreshed_at TEXT
        );
        CREATE TABLE IF NOT EXISTS hop_health (
            provider TEXT NOT NULL,
            model_id TEXT NOT NULL DEFAULT '',
            last_ok_at TEXT,
            last_fail_at TEXT,
            last_error_class TEXT,
            consecutive_fails INTEGER NOT NULL DEFAULT 0,
            ok_count INTEGER NOT NULL DEFAULT 0,
            fail_count INTEGER NOT NULL DEFAULT 0,
            ema_latency_ms REAL,
            cooldown_until TEXT,
            learned_concurrency INTEGER,
            rate_limit_hits INTEGER NOT NULL DEFAULT 0,
            ok_streak INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (provider, model_id)
        );
        """
    )
    # Phase 9: columns added to tables that live databases already have.
    for table, col, ddl in (
        ("models", "context_length", "INTEGER"),
        ("models", "owned_by", "TEXT"),
        ("provider_state", "usage_limit", "REAL"),
        ("provider_state", "usage_note", "TEXT"),
    ):
        have = {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        if col not in have:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")
    conn.commit()


def _is_featherless_host(endpoint: str) -> bool:
    try:
        host = (urlparse((endpoint or "").strip()).hostname or "").lower()
    except Exception:
        return False
    return "featherless.ai" in host


_CTX_KEYS = ("context_length", "context_window", "max_context_length", "max_model_len", "max_context_window")


def _num(val: Any) -> int | None:
    try:
        n = int(val)
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


def _model_row(raw: Any) -> dict[str, Any] | None:
    """{id, context_length, owned_by} from a /models entry (a bare string or an object)."""
    if isinstance(raw, str):
        mid, obj = raw.strip(), {}
    elif isinstance(raw, dict):
        mid, obj = str(raw.get("id") or "").strip(), raw
    else:
        return None
    if not mid:
        return None
    ctx = next((n for n in (_num(obj.get(k)) for k in _CTX_KEYS) if n), None)
    owner = obj.get("owned_by") or obj.get("organization") or obj.get("owner") or obj.get("author")
    return {"id": mid, "context_length": ctx, "owned_by": str(owner).strip()[:80] if owner else None}


def default_fetch_model_rows(endpoint: str, api_key: str, *, timeout: float = 12.0) -> list[dict[str, Any]]:
    """Live GET {endpoint}/models with Bearer; one ``{id, context_length, owned_by}`` per model.

    Featherless gets a browser UA. Context length / owner are stored only when the API returns them."""
    import httpx

    base = (endpoint or "").rstrip("/")
    if not base:
        raise ValueError("endpoint required")
    url = f"{base}/models"
    headers: dict[str, str] = {
        "Authorization": f"Bearer {api_key or ''}",
        "Accept": "application/json",
        "Content-Type": "application/json",
    }
    if _is_featherless_host(base):
        headers["User-Agent"] = _BROWSER_LIKE_UA
        headers["HTTP-Referer"] = "https://powercore.app"
        headers["X-Title"] = "PowerCore Vault"
    r = httpx.get(url, headers=headers, timeout=timeout)
    r.raise_for_status()
    data = r.json()
    rows = data.get("data") if isinstance(data, dict) else data
    if not isinstance(rows, list):
        return []
    return [r for r in (_model_row(x) for x in rows) if r]


def default_fetch_models(endpoint: str, api_key: str, *, timeout: float = 12.0) -> list[str]:
    """Model ids only (kept for callers that predate the richer rows)."""
    return [r["id"] for r in default_fetch_model_rows(endpoint, api_key, timeout=timeout)]


def _resolve_api_key(hop: dict[str, Any]) -> str:
    """Best-effort key for live fetch — never returned to callers."""
    key_name = (hop.get("key_name") or "").strip()
    if not key_name:
        return ""
    project = (hop.get("project") or "default").strip() or "default"
    secret_id = hop.get("secret_id")
    if secret_id:
        try:
            from vault import catalog

            meta = catalog.get_by_id(str(secret_id))
            if meta:
                project = (meta.get("project") or project).strip() or "default"
                key_name = (meta.get("key_name") or key_name).strip() or key_name
        except Exception:
            pass
    try:
        from vault import credman

        body = credman.get_secret(project, key_name)
        return body or ""
    except Exception:
        return ""


def _provider_id(hop: dict[str, Any]) -> str:
    p = hop.get("provider")
    if p:
        return str(p)
    key = (hop.get("key_name") or "").strip()
    return key or "unknown"


def refresh_hop(
    hop: dict[str, Any],
    *,
    fetch_models: FetchModels | None = None,
) -> dict[str, Any]:
    """Refresh model ids for one hop into the local index.

    `fetch_models(endpoint, api_key) -> list[str]` is injectable for tests.
    Default hits live GET {endpoint}/models (never used in unit tests).
    """
    provider = _provider_id(hop)
    endpoint = (hop.get("endpoint") or "").strip()
    now = _now_iso()
    fetcher = fetch_models if fetch_models is not None else default_fetch_model_rows
    if hop.get("kind") == "cli" and fetch_models is None:  # local CLI: a fixed model list, no /models call
        from vault.rotator import cli_agents

        fetcher = lambda _e, _k: list(cli_agents.PROVIDERS.get(provider, {}).get("models") or [])  # noqa: E731
    api_key = "" if hop.get("kind") == "cli" else _resolve_api_key(hop)

    result: dict[str, Any] = {"provider": provider, "ok": False}
    try:
        raw_rows = fetcher(endpoint, api_key)
        if not isinstance(raw_rows, list):
            raw_rows = []
        model_rows = [r for r in (_model_row(x) for x in raw_rows) if r]
        model_ids = [r["id"] for r in model_rows]
        with _INDEX_LOCK:
            with closing(_connect()) as conn:
                for r in model_rows:
                    conn.execute(
                        "INSERT INTO models (provider, model_id, stale, fetched_at, context_length, owned_by) "
                        "VALUES (?, ?, 0, ?, ?, ?) "
                        "ON CONFLICT(provider, model_id) DO UPDATE SET stale=0, fetched_at=excluded.fetched_at, "
                        "context_length=excluded.context_length, owned_by=excluded.owned_by",
                        (provider, r["id"], now, r["context_length"], r["owned_by"]),
                    )
                # Rows that vanished from the latest listing are stale (kept 30 days so the tab can say so).
                if model_ids:
                    conn.execute(
                        f"UPDATE models SET stale=1 WHERE provider=? AND model_id NOT IN ({','.join('?' * len(model_ids))})",
                        (provider, *model_ids),
                    )
                else:
                    conn.execute("UPDATE models SET stale=1 WHERE provider=?", (provider,))
                cutoff = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
                conn.execute("DELETE FROM models WHERE provider=? AND stale=1 AND fetched_at < ?", (provider, cutoff))
                conn.execute(
                    "INSERT INTO provider_state "
                    "(provider, models_endpoint_ok, models_error, exhausted, "
                    "usage_remaining, last_refreshed_at) "
                    "VALUES (?, 1, NULL, 0, NULL, ?) "
                    "ON CONFLICT(provider) DO UPDATE SET "
                    "models_endpoint_ok=1, models_error=NULL, last_refreshed_at=excluded.last_refreshed_at",
                    (provider, now),
                )
                conn.commit()
        result.update(ok=True, model_count=len(model_ids))
    except Exception as e:  # noqa: BLE001 — isolate one hop from the refresh loop
        err = str(e)[:300]
        with _INDEX_LOCK:
            with closing(_connect()) as conn:
                conn.execute(
                    "INSERT INTO provider_state "
                    "(provider, models_endpoint_ok, models_error, exhausted, "
                    "usage_remaining, last_refreshed_at) "
                    "VALUES (?, 0, ?, 0, NULL, ?) "
                    "ON CONFLICT(provider) DO UPDATE SET "
                    "models_endpoint_ok=0, models_error=excluded.models_error, "
                    "last_refreshed_at=excluded.last_refreshed_at",
                    (provider, err, now),
                )
                conn.commit()
        result.update(ok=False, error=err)
    return result


def refresh_all_hops(
    hops: list[dict[str, Any]],
    *,
    fetch_models: FetchModels | None = None,
    max_workers: int = 8,
) -> list[dict[str, Any]]:
    """Refresh hops in parallel (network) with serialized index writes."""
    from concurrent.futures import ThreadPoolExecutor, as_completed

    if not hops:
        return []
    workers = max(1, min(max_workers, len(hops)))
    results: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = [
            pool.submit(refresh_hop, hop, fetch_models=fetch_models) for hop in hops
        ]
        for fut in as_completed(futs):
            results.append(fut.result())
    try:
        from vault.rotator import models_dev

        models_dev.sync_catalog(force=False)
    except Exception:  # noqa: BLE001
        pass
    return results


def list_model_rows(*, now: datetime | None = None) -> list[dict[str, Any]]:
    """Cached models joined with provider state, activation state and the health ledger.

    ``health_status`` is *chat*-based (``ok`` answered within 24 h, ``bad`` failing / cooling / stale /
    non-chat / exhausted, ``untested``), distinct from ``activation_status`` which only says the
    ``/models`` listing worked. Healthy rows come first.
    """
    from vault.rotator import health

    with closing(_connect()) as conn:
        rows = conn.execute(
            "SELECT * FROM models ORDER BY provider, model_id"
        ).fetchall()
        state_rows = {
            r["provider"]: dict(r)
            for r in conn.execute("SELECT * FROM provider_state").fetchall()
        }
    snap = health.snapshot()
    when = now or datetime.now(timezone.utc)

    out: list[dict[str, Any]] = []
    for row in rows:
        st = state_rows.get(row["provider"], {})
        item: dict[str, Any] = {
            "provider": row["provider"],
            "model_id": row["model_id"],
            "stale": bool(row["stale"]),
            "fetched_at": row["fetched_at"],
            "context_length": row["context_length"],
            "owned_by": row["owned_by"],
            "exhausted": bool(st.get("exhausted") or 0),
            "usage_remaining": st.get("usage_remaining"),
            "usage_limit": st.get("usage_limit"),
            "usage_note": st.get("usage_note"),
            "models_endpoint_ok": st.get("models_endpoint_ok"),
        }
        item.update(model_activation_state(item))
        item.update(health.row_health(snap, item, when))
        out.append(item)
    out.sort(key=lambda r: (health.HEALTH_ORDER.get(r["health_status"], 1), r["provider"], r["model_id"]))
    try:
        from vault.rotator import models_dev

        out = models_dev.enrich_rows(out)
    except Exception:  # noqa: BLE001 - catalog overlay must never break Models
        pass
    return out
