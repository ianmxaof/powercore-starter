"""Local Vault passcode — salted hash under PowerCore home."""

from __future__ import annotations

import hashlib
import json
import os
import secrets
from pathlib import Path
from typing import Any

from vault.paths import ensure_dirs, powercore_root

# OWASP 2023+ guidance for PBKDF2-HMAC-SHA256. Older files keep their stored count and are
# re-hashed at this count on the next successful unlock (see verify_passcode).
_ITERATIONS = 600_000
_SALT_BYTES = 16


def passcode_file() -> Path:
    override = (os.getenv("POWERCORE_PASSCODE_FILE") or "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return powercore_root() / "security" / "passcode.json"


def is_enabled(*, path: Path | None = None) -> bool:
    p = path or passcode_file()
    if not p.is_file():
        return False
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return False
    return bool(isinstance(data, dict) and data.get("hash") and data.get("salt"))


def set_passcode(passcode: str, confirm: str, *, path: Path | None = None) -> dict[str, Any]:
    """Set or replace passcode. Returns {ok, error?}."""
    a = (passcode or "").strip()
    b = (confirm or "").strip()
    if not a:
        return {"ok": False, "error": "Passcode required"}
    if a != b:
        return {"ok": False, "error": "Passcodes do not match"}
    if len(a) < 4:
        return {"ok": False, "error": "Use at least 4 characters"}
    salt = secrets.token_bytes(_SALT_BYTES)
    digest = _hash(a, salt)
    ensure_dirs()
    dest = path or passcode_file()
    dest.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": 1,
        "algo": "pbkdf2_sha256",
        "iterations": _ITERATIONS,
        "salt": salt.hex(),
        "hash": digest.hex(),
    }
    dest.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return {"ok": True}


def verify_passcode(passcode: str, *, path: Path | None = None) -> bool:
    p = path or passcode_file()
    if not is_enabled(path=p):
        return False
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return False
    try:
        salt = bytes.fromhex(str(data.get("salt") or ""))
        expected = bytes.fromhex(str(data.get("hash") or ""))
        iterations = int(data.get("iterations") or _ITERATIONS)
    except Exception:
        return False
    got = hashlib.pbkdf2_hmac(
        "sha256",
        (passcode or "").encode("utf-8"),
        salt,
        iterations,
    )
    ok = secrets.compare_digest(got, expected)
    if ok and iterations < _ITERATIONS:
        _upgrade_hash(passcode or "", p, data)
    return ok


def _upgrade_hash(passcode: str, dest: Path, data: dict[str, Any]) -> None:
    """Transparent re-hash at the current iteration count; atomic so a crash never locks the user out."""
    try:
        salt = secrets.token_bytes(_SALT_BYTES)
        payload = dict(data)
        payload.update(
            {
                "algo": "pbkdf2_sha256",
                "iterations": _ITERATIONS,
                "salt": salt.hex(),
                "hash": _hash(passcode, salt).hex(),
            }
        )
        tmp = dest.with_name(dest.name + ".tmp")
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        os.replace(tmp, dest)
    except OSError:
        pass  # keep the old (still valid) hash


def remove_passcode(current: str, *, path: Path | None = None) -> dict[str, Any]:
    if not is_enabled(path=path):
        return {"ok": True}
    if not verify_passcode(current, path=path):
        return {"ok": False, "error": "Incorrect passcode"}
    dest = path or passcode_file()
    try:
        if dest.is_file():
            dest.unlink()
    except OSError as e:
        return {"ok": False, "error": str(e)}
    return {"ok": True}


def _hash(passcode: str, salt: bytes, iterations: int = _ITERATIONS) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", passcode.encode("utf-8"), salt, iterations)


def secrets_need_unlock(*, enabled: bool, unlocked: bool) -> bool:
    return bool(enabled) and not bool(unlocked)


def may_access_secret_bodies(*, enabled: bool, unlocked: bool) -> bool:
    """Tray gate: False when a passcode is set and this session is still locked."""
    return not secrets_need_unlock(enabled=enabled, unlocked=unlocked)
