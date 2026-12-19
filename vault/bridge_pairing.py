"""Browser pairing: a browser client (Browser Hub) must be approved in the Vault window.

Flow: the browser POSTs a pair request and gets a short code; the Vault window (a local,
non-browser client) shows "Allow Browser Hub?" with that code; on Allow the browser's next
status poll receives a token exactly once. Later browser requests carry it in
``X-PowerCore-Pair``. Only a SHA-256 of each token is stored.

Mode (``mode()``): ``enforce`` (default when nothing is stored) refuses unpaired browser
requests with 401; ``warn`` lets them through and records which origins called; ``off``
skips the check. The env ``POWERCORE_HUB_PAIRING`` wins over the stored setting.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from vault.paths import powercore_root

HEADER = "x-powercore-pair"
MODES = ("off", "warn", "enforce")
DEFAULT_MODE = "enforce"
REQUEST_TTL_S = 300
MAX_PENDING = 8
MAX_SEEN = 50
CLIENT_MAX = 60

_lock = threading.Lock()
_pending: dict[str, dict[str, Any]] = {}
_seen_unpaired: dict[str, dict[str, Any]] = {}


def _store_path() -> Path:
    return powercore_root() / "Vault" / "bridge_pairing.json"


def _load() -> dict[str, Any]:
    p = _store_path()
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"clients": [], "mode": DEFAULT_MODE}
    if not isinstance(data, dict):
        return {"clients": [], "mode": DEFAULT_MODE}
    clients = [c for c in data.get("clients") or [] if isinstance(c, dict) and isinstance(c.get("hash"), str)]
    mode = data.get("mode") if data.get("mode") in MODES else DEFAULT_MODE
    return {"clients": clients, "mode": mode}


def _save(data: dict[str, Any]) -> None:
    p = _store_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    tmp.replace(p)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def mode() -> str:
    env = (os.getenv("POWERCORE_HUB_PAIRING") or "").strip().lower()
    return env if env in MODES else _load()["mode"]


def set_mode(value: str) -> str:
    if value not in MODES:
        raise ValueError(f"mode must be one of {MODES}")
    with _lock:
        data = _load()
        data["mode"] = value
        _save(data)
    return mode()


def _expire(now: float) -> None:
    for rid in [r for r, v in _pending.items() if now - v["created"] > REQUEST_TTL_S]:
        _pending[rid]["state"] = "expired"
        if now - _pending[rid]["created"] > REQUEST_TTL_S * 2:
            del _pending[rid]


def request_pairing(client: Any, origin: str = "") -> dict[str, Any]:
    """New pair request from a browser client. Returns the request id and the code to show."""
    name = " ".join(str(client or "Browser client").split())[:CLIENT_MAX] or "Browser client"
    now = time.monotonic()
    with _lock:
        _expire(now)
        live = [r for r, v in _pending.items() if v["state"] == "pending"]
        if len(live) >= MAX_PENDING:
            raise ValueError("too many pending pair requests")
        rid = secrets.token_urlsafe(16)
        code = f"{secrets.randbelow(1_000_000):06d}"
        _pending[rid] = {"client": name, "origin": str(origin or "")[:120], "code": code,
                         "created": now, "state": "pending", "token": None}
    return {"request_id": rid, "code": code}


def pending() -> list[dict[str, Any]]:
    """Requests waiting for a decision in the Vault window (no tokens)."""
    with _lock:
        _expire(time.monotonic())
        return [{"request_id": r, "client": v["client"], "origin": v["origin"], "code": v["code"]}
                for r, v in _pending.items() if v["state"] == "pending"]


def decide(request_id: str, allow: bool) -> bool:
    with _lock:
        _expire(time.monotonic())
        req = _pending.get(request_id)
        if not req or req["state"] != "pending":
            return False
        if not allow:
            req["state"] = "denied"
            return True
        token = secrets.token_urlsafe(32)
        data = _load()
        data["clients"].append({"hash": _hash(token), "client": req["client"],
                                "origin": req["origin"], "created_at": _now_iso()})
        _save(data)
        req.update(state="approved", token=token)
        return True


def status(request_id: str) -> dict[str, Any]:
    """Browser poll. The token is handed out once, then dropped from memory."""
    with _lock:
        _expire(time.monotonic())
        req = _pending.get(request_id)
        if not req:
            return {"state": "expired"}
        out: dict[str, Any] = {"state": req["state"]}
        if req["state"] == "approved" and req["token"]:
            out["token"] = req["token"]
            req["token"] = None
            del _pending[request_id]
        return out


def verify(token: Any) -> bool:
    if not isinstance(token, str) or not token.strip():
        return False
    h = _hash(token.strip())
    return any(secrets.compare_digest(h, c["hash"]) for c in _load()["clients"])


def note_unpaired(origin: str, path: str) -> None:
    with _lock:
        row = _seen_unpaired.setdefault(origin[:120], {"origin": origin[:120], "count": 0, "last_path": ""})
        row["count"] += 1
        row["last_path"] = path[:120]
        if len(_seen_unpaired) > MAX_SEEN:
            _seen_unpaired.pop(next(iter(_seen_unpaired)))


def summary() -> dict[str, Any]:
    data = _load()
    with _lock:
        seen = list(_seen_unpaired.values())
    return {"mode": mode(), "paired": [{k: c.get(k) for k in ("client", "origin", "created_at")} for c in data["clients"]],
            "unpaired_seen": seen}


def revoke_all() -> int:
    with _lock:
        data = _load()
        n = len(data["clients"])
        data["clients"] = []
        _save(data)
    return n


def guard_decision(origin: str, own_origins: tuple[str, ...]) -> bool:
    """Does a request with this Origin need a pairing token? Non-browser clients send no Origin."""
    o = (origin or "").strip().lower()
    if not o:
        return False
    return o not in own_origins  # extensions, other sites and "null" (sandboxed pages) all need it
