"""Vault update channel — anonymous latest.json poll (≤1/day) + Settings check."""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from vault.paths import ensure_dirs, powercore_root

DEFAULT_LATEST_URL = "https://powercore.app/data/vault-latest.json"
VAULT_APP_VERSION = "0.1.0-dev"
_CHECK_COOLDOWN_S = 24 * 60 * 60


def _state_path() -> Path:
    ensure_dirs()
    return powercore_root() / "vault" / "update_state.json"


def _load_state() -> dict[str, Any]:
    p = _state_path()
    if not p.is_file():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_state(data: dict[str, Any]) -> None:
    p = _state_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, indent=2), encoding="utf-8")


def fetch_latest(*, url: str | None = None, timeout: float = 8.0) -> dict[str, Any]:
    target = (url or DEFAULT_LATEST_URL).strip()
    req = urllib.request.Request(target, headers={"User-Agent": f"PowerCoreVault/{VAULT_APP_VERSION}"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("latest.json must be an object")
    return data


def _version_tuple(v: str) -> tuple:
    parts: list[Any] = []
    for chunk in str(v or "").replace("-", ".").split("."):
        if chunk.isdigit():
            parts.append(int(chunk))
        elif chunk:
            parts.append(chunk)
    return tuple(parts)


def is_newer(remote: str, local: str = VAULT_APP_VERSION) -> bool:
    try:
        return _version_tuple(remote) > _version_tuple(local)
    except Exception:
        return (remote or "").strip() != (local or "").strip() and bool(remote)


def check_for_updates(
    *,
    force: bool = False,
    url: str | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Return update status. Skips network when last check < 24h unless force=True."""
    ts = float(now if now is not None else time.time())
    state = _load_state()
    last = float(state.get("last_check_unix") or 0)
    if not force and last and (ts - last) < _CHECK_COOLDOWN_S and state.get("last_payload"):
        payload = state["last_payload"]
        return {
            "ok": True,
            "cached": True,
            "current_version": VAULT_APP_VERSION,
            "latest": payload,
            "update_available": bool(state.get("update_available")),
        }

    try:
        payload = fetch_latest(url=url)
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, ValueError, OSError) as exc:
        return {
            "ok": False,
            "cached": False,
            "current_version": VAULT_APP_VERSION,
            "error": str(exc),
            "update_available": False,
        }

    remote_ver = str(payload.get("version") or "").strip()
    available = is_newer(remote_ver) and bool(payload.get("download_ready") or payload.get("download_url"))
    state.update(
        last_check_unix=ts,
        last_payload=payload,
        update_available=available,
    )
    _save_state(state)
    return {
        "ok": True,
        "cached": False,
        "current_version": VAULT_APP_VERSION,
        "latest": payload,
        "update_available": available,
        "store_url": str(payload.get("notes_url") or "https://powercore.app/#vault-free"),
        "download_url": str(payload.get("download_url") or ""),
        "message": str(payload.get("message") or ""),
    }


def startup_notice(*, url: str | None = None, now: float | None = None) -> dict[str, str] | None:
    """Background check at tray start: a notice once per new version, else None.

    Shares the 24h cooldown with the Settings check. Set POWERCORE_UPDATE_CHECK=0 to opt out.
    """
    if os.environ.get("POWERCORE_UPDATE_CHECK", "").strip().lower() in ("0", "false", "off", "no"):
        return None
    result = check_for_updates(url=url, now=now)
    if not (result.get("ok") and result.get("update_available")):
        return None
    latest = result.get("latest") or {}
    version = str(latest.get("version") or "").strip()
    state = _load_state()
    if not version or state.get("notified_version") == version:
        return None
    state["notified_version"] = version
    _save_state(state)
    return {
        "version": version,
        "message": str(latest.get("message") or ""),
        "url": str(latest.get("notes_url") or latest.get("download_url") or "https://powercore.app/free/"),
    }
