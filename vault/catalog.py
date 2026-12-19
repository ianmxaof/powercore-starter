"""SQLite secret catalog — metadata only; bodies live in CredMan/mirror."""

from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime, timezone
from typing import Any

from vault.paths import catalog_db_path, ensure_dirs


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _connect() -> sqlite3.Connection:
    ensure_dirs()
    path = catalog_db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    _ensure_schema(conn)
    return conn


_VAULT_KINDS = frozenset({"general", "api_keys", "client_ids", "llm"})


def _ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS secrets (
            id TEXT PRIMARY KEY,
            project TEXT NOT NULL DEFAULT 'default',
            key_name TEXT NOT NULL,
            secret_type TEXT NOT NULL DEFAULT 'api_key',
            tags TEXT NOT NULL DEFAULT '[]',
            page_url TEXT,
            description TEXT,
            endpoint TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(project, key_name)
        );
        CREATE TABLE IF NOT EXISTS vaults (
            name TEXT PRIMARY KEY,
            label TEXT,
            kind TEXT NOT NULL DEFAULT 'general',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        """
    )
    cols = {r[1] for r in conn.execute("PRAGMA table_info(secrets)").fetchall()}
    if "description" not in cols:
        conn.execute("ALTER TABLE secrets ADD COLUMN description TEXT")
    if "endpoint" not in cols:
        conn.execute("ALTER TABLE secrets ADD COLUMN endpoint TEXT")
    if "has_secret" not in cols:
        conn.execute(
            "ALTER TABLE secrets ADD COLUMN has_secret INTEGER NOT NULL DEFAULT 0"
        )
    if "fields_json" not in cols:
        conn.execute("ALTER TABLE secrets ADD COLUMN fields_json TEXT")
    if "model" not in cols:
        conn.execute("ALTER TABLE secrets ADD COLUMN model TEXT")
    if "card_image" not in cols:
        conn.execute("ALTER TABLE secrets ADD COLUMN card_image TEXT")
    if "last_used_at" not in cols:
        conn.execute("ALTER TABLE secrets ADD COLUMN last_used_at TEXT")
    # Ensure named vaults exist for every project already holding secrets.
    now = _now()
    for row in conn.execute("SELECT DISTINCT project FROM secrets").fetchall():
        name = (row["project"] or "default").strip() or "default"
        conn.execute(
            """
            INSERT OR IGNORE INTO vaults (name, label, kind, created_at, updated_at)
            VALUES (?, ?, 'general', ?, ?)
            """,
            (name, name, now, now),
        )
    conn.execute(
        """
        INSERT OR IGNORE INTO vaults (name, label, kind, created_at, updated_at)
        VALUES ('default', 'default', 'general', ?, ?)
        """,
        (now, now),
    )
    conn.commit()


def _row_dict(r: sqlite3.Row) -> dict[str, Any]:
    from vault.secret_fields import legacy_to_fields, normalize_fields

    has_secret = 0
    if "has_secret" in r.keys():
        try:
            has_secret = int(r["has_secret"] or 0)
        except (TypeError, ValueError):
            has_secret = 0
    endpoint = r["endpoint"] if "endpoint" in r.keys() else None
    raw_fields = r["fields_json"] if "fields_json" in r.keys() else None
    fields = normalize_fields(raw_fields)
    if not fields and not (raw_fields or "").strip():
        # Only cards that never stored fields_json fall back to legacy columns;
        # a stored "[]" means the operator removed every row.
        fields = legacy_to_fields(endpoint=endpoint, has_secret=bool(has_secret))
    model = None
    if "model" in r.keys():
        model = (r["model"] or "").strip() or None
    card_image = None
    if "card_image" in r.keys():
        card_image = (r["card_image"] or "").strip() or None
    return {
        "id": r["id"],
        "project": r["project"],
        "key_name": r["key_name"],
        "secret_type": r["secret_type"],
        "tags": json.loads(r["tags"] or "[]"),
        "page_url": r["page_url"],
        "description": r["description"] if "description" in r.keys() else None,
        "endpoint": endpoint,
        "fields": fields,
        "model": model,
        "card_image": card_image,
        "has_secret": bool(has_secret),
        "created_at": r["created_at"],
        "updated_at": r["updated_at"],
        "last_used_at": (
            (r["last_used_at"] or None)
            if "last_used_at" in r.keys()
            else None
        ),
    }


def upsert_secret(
    *,
    project: str,
    key_name: str,
    secret_type: str = "api_key",
    tags: list[str] | None = None,
    page_url: str | None = None,
    description: str | None = None,
    endpoint: str | None = None,
    has_secret: bool | None = None,
    fields: list[dict[str, Any]] | None = None,
    model: str | None = None,
    card_image: str | None = None,
) -> dict[str, Any]:
    from vault.secret_fields import normalize_fields

    project = (project or "default").strip() or "default"
    key_name = (key_name or "").strip()
    if not key_name:
        raise ValueError("key_name required")
    now = _now()
    tags_json = json.dumps(tags or [])
    desc = (description or "").strip() or None
    ep = (endpoint or "").strip() or None
    fields_n = normalize_fields(fields) if fields is not None else None
    fields_json = json.dumps(fields_n) if fields_n is not None else None
    with closing(_connect()) as conn:
        row = conn.execute(
            "SELECT id, has_secret, fields_json, model, card_image FROM secrets WHERE project = ? AND key_name = ?",
            (project, key_name),
        ).fetchone()
        if row:
            sid = row["id"]
            flag = (
                1
                if has_secret is True
                else 0
                if has_secret is False
                else int(row["has_secret"] or 0)
            )
            keep_fields = (
                fields_json
                if fields_json is not None
                else (row["fields_json"] if "fields_json" in row.keys() else None)
            )
            if model is not None:
                keep_model = (model.strip() or None)
            else:
                keep_model = row["model"] if "model" in row.keys() else None
            if card_image is not None:
                keep_card = (card_image.strip() or None)
            else:
                keep_card = row["card_image"] if "card_image" in row.keys() else None
            conn.execute(
                """
                UPDATE secrets
                SET secret_type = ?, tags = ?, page_url = ?, description = ?,
                    endpoint = ?, has_secret = ?, fields_json = ?, model = ?,
                    card_image = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    secret_type,
                    tags_json,
                    page_url,
                    desc,
                    ep,
                    flag,
                    keep_fields,
                    keep_model,
                    keep_card,
                    now,
                    sid,
                ),
            )
        else:
            sid = str(uuid.uuid4())
            flag = 1 if has_secret else 0
            model_n = (model or "").strip() or None if model is not None else None
            card_n = (card_image or "").strip() or None if card_image is not None else None
            conn.execute(
                """
                INSERT INTO secrets (
                    id, project, key_name, secret_type, tags, page_url,
                    description, endpoint, has_secret, fields_json, model,
                    card_image, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sid,
                    project,
                    key_name,
                    secret_type,
                    tags_json,
                    page_url,
                    desc,
                    ep,
                    flag,
                    fields_json,
                    model_n,
                    card_n,
                    now,
                    now,
                ),
            )
        conn.commit()
        return get_by_id(sid) or {"id": sid, "project": project, "key_name": key_name}


def update_secret_meta(
    secret_id: str,
    *,
    key_name: str | None = None,
    project: str | None = None,
    secret_type: str | None = None,
    tags: list[str] | None = None,
    page_url: str | None = None,
    description: str | None = None,
    endpoint: str | None = None,
    has_secret: bool | None = None,
    fields: list[dict[str, Any]] | None = None,
    model: str | None = None,
    card_image: str | None = None,
) -> dict[str, Any] | None:
    """Update catalog fields. Renaming key_name updates UNIQUE slot; caller moves CredMan."""
    from vault.secret_fields import normalize_fields

    with closing(_connect()) as conn:
        row = conn.execute("SELECT * FROM secrets WHERE id = ?", (secret_id,)).fetchone()
        if not row:
            return None
        new_key = (key_name if key_name is not None else row["key_name"]).strip()
        new_proj = (project if project is not None else row["project"]).strip() or "default"
        new_type = secret_type if secret_type is not None else row["secret_type"]
        new_tags = json.dumps(tags if tags is not None else json.loads(row["tags"] or "[]"))
        new_url = page_url if page_url is not None else row["page_url"]
        new_desc = (
            (description.strip() or None)
            if description is not None
            else (row["description"] if "description" in row.keys() else None)
        )
        new_ep = (
            (endpoint.strip() or None)
            if endpoint is not None
            else (row["endpoint"] if "endpoint" in row.keys() else None)
        )
        if has_secret is None:
            new_has = int(row["has_secret"] or 0) if "has_secret" in row.keys() else 0
        else:
            new_has = 1 if has_secret else 0
        if fields is not None:
            new_fields = json.dumps(normalize_fields(fields))
        elif "fields_json" in row.keys():
            new_fields = row["fields_json"]
        else:
            new_fields = None
        if model is not None:
            new_model = (model.strip() or None) if isinstance(model, str) else None
        elif "model" in row.keys():
            new_model = row["model"]
        else:
            new_model = None
        if card_image is not None:
            new_card = (card_image.strip() or None) if isinstance(card_image, str) else None
        elif "card_image" in row.keys():
            new_card = row["card_image"]
        else:
            new_card = None
        now = _now()
        conn.execute(
            """
            UPDATE secrets
            SET project = ?, key_name = ?, secret_type = ?, tags = ?, page_url = ?,
                description = ?, endpoint = ?, has_secret = ?, fields_json = ?,
                model = ?, card_image = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                new_proj,
                new_key,
                new_type,
                new_tags,
                new_url,
                new_desc,
                new_ep,
                new_has,
                new_fields,
                new_model,
                new_card,
                now,
                secret_id,
            ),
        )
        conn.commit()
    return get_by_id(secret_id)


def delete_secret(secret_id: str) -> dict[str, Any] | None:
    meta = get_by_id(secret_id)
    if not meta:
        return None
    with closing(_connect()) as conn:
        conn.execute("DELETE FROM secrets WHERE id = ?", (secret_id,))
        conn.commit()
    return meta


def list_secrets(project: str | None = None) -> list[dict[str, Any]]:
    with closing(_connect()) as conn:
        if project:
            rows = conn.execute(
                "SELECT * FROM secrets WHERE project = ? ORDER BY updated_at DESC",
                (project,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM secrets ORDER BY updated_at DESC"
            ).fetchall()
    return [_row_dict(r) for r in rows]


def get_by_id(secret_id: str) -> dict[str, Any] | None:
    with closing(_connect()) as conn:
        r = conn.execute("SELECT * FROM secrets WHERE id = ?", (secret_id,)).fetchone()
    if not r:
        return None
    return _row_dict(r)


def touch_secret_used(secret_id: str) -> dict[str, Any] | None:
    """Stamp last_used_at when a secret body is revealed or copied."""
    sid = (secret_id or "").strip()
    if not sid:
        return None
    now = _now()
    with closing(_connect()) as conn:
        cur = conn.execute(
            "UPDATE secrets SET last_used_at = ? WHERE id = ?",
            (now, sid),
        )
        if cur.rowcount < 1:
            return None
        conn.commit()
        r = conn.execute("SELECT * FROM secrets WHERE id = ?", (sid,)).fetchone()
    return _row_dict(r) if r else None


def get_by_project_key(project: str, key_name: str) -> dict[str, Any] | None:
    project = (project or "default").strip() or "default"
    key_name = (key_name or "").strip()
    if not key_name:
        return None
    with closing(_connect()) as conn:
        r = conn.execute(
            "SELECT * FROM secrets WHERE project = ? AND key_name = ?",
            (project, key_name),
        ).fetchone()
    if not r:
        return None
    return _row_dict(r)


def normalize_vault_name(name: str) -> str:
    n = (name or "").strip()
    n = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in n)
    n = "_".join(p for p in n.split("_") if p)
    return n[:64] or "default"


def normalize_vault_kind(kind: str | None) -> str:
    k = (kind or "general").strip().lower() or "general"
    return k if k in _VAULT_KINDS else "general"


def upsert_vault(
    name: str,
    *,
    label: str | None = None,
    kind: str = "general",
) -> dict[str, Any]:
    """Create or update a named vault (project bucket)."""
    nm = normalize_vault_name(name)
    kind_n = normalize_vault_kind(kind)
    lab = (label or nm).strip() or nm
    now = _now()
    with closing(_connect()) as conn:
        row = conn.execute("SELECT name FROM vaults WHERE name = ?", (nm,)).fetchone()
        if row:
            conn.execute(
                """
                UPDATE vaults SET label = ?, kind = ?, updated_at = ?
                WHERE name = ?
                """,
                (lab, kind_n, now, nm),
            )
        else:
            conn.execute(
                """
                INSERT INTO vaults (name, label, kind, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (nm, lab, kind_n, now, now),
            )
        conn.commit()
    return get_vault(nm) or {"name": nm, "label": lab, "kind": kind_n}


def get_vault(name: str) -> dict[str, Any] | None:
    nm = normalize_vault_name(name)
    with closing(_connect()) as conn:
        r = conn.execute("SELECT * FROM vaults WHERE name = ?", (nm,)).fetchone()
    if not r:
        return None
    return {
        "name": r["name"],
        "label": r["label"] or r["name"],
        "kind": r["kind"] or "general",
        "created_at": r["created_at"],
        "updated_at": r["updated_at"],
    }


def list_vaults() -> list[dict[str, Any]]:
    """Named vaults plus any project buckets that somehow lack a vault row."""
    with closing(_connect()) as conn:
        _ensure_schema(conn)
        rows = conn.execute(
            "SELECT * FROM vaults ORDER BY CASE name WHEN 'default' THEN 0 ELSE 1 END, name"
        ).fetchall()
        known = {r["name"] for r in rows}
        orphan = conn.execute("SELECT DISTINCT project FROM secrets").fetchall()
    out = [
        {
            "name": r["name"],
            "label": r["label"] or r["name"],
            "kind": r["kind"] or "general",
            "created_at": r["created_at"],
            "updated_at": r["updated_at"],
        }
        for r in rows
    ]
    for o in orphan:
        name = (o["project"] or "default").strip() or "default"
        if name not in known:
            out.append({"name": name, "label": name, "kind": "general"})
    # Stable: default first, then alpha
    out.sort(key=lambda v: (0 if v["name"] == "default" else 1, v["name"].lower()))
    return out


def delete_vault(name: str, *, force: bool = False) -> dict[str, Any]:
    """Remove an empty vault registration. Refuses if secrets remain (unless force)."""
    nm = normalize_vault_name(name)
    if nm == "default":
        return {"ok": False, "error": "cannot_delete_default"}
    secrets = list_secrets(project=nm)
    if secrets and not force:
        return {"ok": False, "error": "vault_not_empty", "count": len(secrets)}
    with closing(_connect()) as conn:
        conn.execute("DELETE FROM vaults WHERE name = ?", (nm,))
        conn.commit()
    return {"ok": True, "deleted": nm, "secrets_remaining": len(secrets)}


def count_secrets_by_vault() -> dict[str, int]:
    with closing(_connect()) as conn:
        rows = conn.execute(
            "SELECT project, COUNT(*) AS n FROM secrets GROUP BY project"
        ).fetchall()
    return {(r["project"] or "default"): int(r["n"]) for r in rows}
