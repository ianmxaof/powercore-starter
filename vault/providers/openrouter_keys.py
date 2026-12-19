"""OpenRouter Management API — create / list / delete API keys (not chat completions)."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

MANAGEMENT_KEY_NAMES = (
    "OPENROUTER_MANAGEMENT_KEY",
    "OPENROUTER_MGMT_KEY",
    "OPENROUTER_MANAGEMENT_API_KEY",
)

OR_HASH_TAG_PREFIX = "or:hash:"
BASE = "https://openrouter.ai/api/v1"


def is_openrouter_secret(*, key_name: str = "", value: str = "", endpoint: str = "") -> bool:
    kn = (key_name or "").upper()
    if "OPENROUTER" in kn and "MANAGEMENT" not in kn and "MGMT" not in kn:
        return True
    v = (value or "").strip()
    if v.startswith("sk-or-"):
        return True
    ep = (endpoint or "").lower()
    return "openrouter.ai" in ep


def hash_tag(tags: list[str] | None) -> str | None:
    for t in tags or []:
        s = str(t or "")
        if s.startswith(OR_HASH_TAG_PREFIX):
            h = s[len(OR_HASH_TAG_PREFIX) :].strip()
            if h:
                return h
    return None


def with_hash_tag(tags: list[str] | None, key_hash: str) -> list[str]:
    out = [t for t in (tags or []) if not str(t).startswith(OR_HASH_TAG_PREFIX)]
    h = (key_hash or "").strip()
    if h:
        out.append(f"{OR_HASH_TAG_PREFIX}{h}")
    return out


def _request(
    method: str,
    path: str,
    *,
    management_key: str,
    body: dict[str, Any] | None = None,
    timeout: float = 30.0,
) -> tuple[int, Any]:
    url = f"{BASE}{path}"
    data = None
    headers = {
        "Authorization": f"Bearer {(management_key or '').strip()}",
        "Content-Type": "application/json",
    }
    if body is not None:
        data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            code = int(resp.status)
            if not raw.strip():
                return code, {}
            try:
                return code, json.loads(raw)
            except json.JSONDecodeError:
                return code, {"raw": raw}
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        try:
            payload = json.loads(raw) if raw.strip() else {}
        except json.JSONDecodeError:
            payload = {"error": raw or str(e)}
        return int(e.code), payload
    except Exception as e:
        return 0, {"error": str(e)}


def list_keys(management_key: str, *, include_disabled: bool = False) -> dict[str, Any]:
    q = "?include_disabled=true" if include_disabled else ""
    code, data = _request("GET", f"/keys{q}", management_key=management_key)
    if code != 200:
        return {"ok": False, "status": code, "error": data}
    rows = data.get("data") if isinstance(data, dict) else None
    return {"ok": True, "keys": rows if isinstance(rows, list) else []}


def create_key(management_key: str, *, name: str) -> dict[str, Any]:
    code, data = _request(
        "POST",
        "/keys",
        management_key=management_key,
        body={"name": (name or "PowerCore Vault").strip() or "PowerCore Vault"},
    )
    if code not in (200, 201) or not isinstance(data, dict):
        return {"ok": False, "status": code, "error": data}
    # Response shapes vary: {data: {key, hash, ...}} or flat
    payload = data.get("data") if isinstance(data.get("data"), dict) else data
    key = (payload.get("key") or payload.get("api_key") or "").strip()
    key_hash = (payload.get("hash") or "").strip()
    if not key or not key_hash:
        return {"ok": False, "status": code, "error": "create_missing_key_or_hash", "raw": data}
    return {"ok": True, "key": key, "hash": key_hash, "raw": data}


def delete_key(management_key: str, key_hash: str) -> dict[str, Any]:
    h = (key_hash or "").strip()
    if not h:
        return {"ok": False, "error": "missing_hash"}
    code, data = _request("DELETE", f"/keys/{h}", management_key=management_key)
    if code not in (200, 204):
        return {"ok": False, "status": code, "error": data}
    return {"ok": True, "status": code, "raw": data}


def find_unique_hash_by_name(keys: list[Any], name: str) -> str | None:
    want = (name or "").strip().lower()
    if not want:
        return None
    hits: list[str] = []
    for row in keys:
        if not isinstance(row, dict):
            continue
        label = str(row.get("name") or row.get("label") or "").strip().lower()
        if label == want:
            h = str(row.get("hash") or "").strip()
            if h:
                hits.append(h)
    return hits[0] if len(hits) == 1 else None
