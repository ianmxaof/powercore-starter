"""Windows Credential Manager primary store for Vault (<prefix>/<project>/<KEY>, prefix default "PowerCore")."""

from __future__ import annotations

import logging
import os
import subprocess
from pathlib import Path
from typing import Any

from vault.paths import vault_dir

logger = logging.getLogger(__name__)

# Sibling encrypted body on the same catalog row (e.g. sk_* next to pk_*).
# Never create a catalog key_name with this suffix — CredMan-only companion slot.
PAIRED_SECRET_SUFFIX = "::secret"


def _cmdkey_run_kwargs() -> dict[str, Any]:
    """Always hide the console host (PX-055 / A12).

    Without CREATE_NO_WINDOW a console window flashes on every save.
    """
    kwargs: dict[str, Any] = {
        "capture_output": True,
        "text": True,
        "timeout": 15,
        "check": False,
    }
    if os.name == "nt":
        flags = int(getattr(subprocess, "CREATE_NO_WINDOW", 0) or 0)
        if flags:
            kwargs["creationflags"] = flags
    return kwargs


def paired_key_name(key: str) -> str:
    k = (key or "").strip()
    if not k:
        return ""
    if k.endswith(PAIRED_SECRET_SUFFIX):
        return k
    return f"{k}{PAIRED_SECRET_SUFFIX}"


def credman_prefix() -> str:
    """Credential Manager target root; tests set POWERCORE_CREDMAN_PREFIX to a throwaway value."""
    raw = (os.getenv("POWERCORE_CREDMAN_PREFIX") or "").strip().strip("/")
    return raw or "PowerCore"


def credman_target(project: str, key: str) -> str:
    proj = (project or "default").strip() or "default"
    k = (key or "").strip()
    return f"{credman_prefix()}/{proj}/{k}"


def put_secret(project: str, key: str, value: str) -> bool:
    """Persist secret body. CredMan on Windows; file fallback elsewhere / when forced."""
    if not key or not value:
        return False
    if os.name == "nt" and not _force_file_store():
        return _cmdkey_put(credman_target(project, key), value)
    return _file_put(project, key, value)


def get_secret(project: str, key: str) -> str | None:
    if os.name == "nt" and not _force_file_store():
        # cmdkey has no reliable get; use file mirror when present, else None.
        # Phase-1 spike: always mirror to file store for reveal on Windows too.
        pass
    return _file_get(project, key)


def put_paired_secret(project: str, key: str, value: str) -> bool:
    """Store the sibling `secret` body for an existing catalog key."""
    return put_secret(project, paired_key_name(key), value)


def get_paired_secret(project: str, key: str) -> str | None:
    return get_secret(project, paired_key_name(key))


def delete_paired_secret(project: str, key: str) -> bool:
    return delete_secret(project, paired_key_name(key))


# Extra "Add secret" rows beyond the first: ``KEY::secret2``, ``KEY::secret3``, …
# Slot N maps to the N-th secret row on the card (row 1 = the paired ``::secret``).
MAX_EXTRA_SECRETS = 16


def extra_secret_key_name(key: str, slot: int) -> str:
    base = paired_key_name(key)
    return f"{base}{int(slot)}" if base else ""


def get_extra_secrets(project: str, key: str) -> list[str]:
    """Bodies for secret rows 2..N in order ("" for a gap); trailing gaps trimmed."""
    out: list[str] = []
    for slot in range(2, MAX_EXTRA_SECRETS + 2):
        body = get_secret(project, extra_secret_key_name(key, slot))
        out.append(body or "")
    while out and not out[-1]:
        out.pop()
    return out


def set_extra_secrets(project: str, key: str, values: list[str]) -> None:
    """Make slots 2..N exactly match ``values`` (empty → delete); drop stale slots."""
    vals = [str(v or "").strip() for v in (values or [])][:MAX_EXTRA_SECRETS]
    for idx in range(MAX_EXTRA_SECRETS):
        slot = idx + 2
        name = extra_secret_key_name(key, slot)
        body = vals[idx] if idx < len(vals) else ""
        if body:
            put_secret(project, name, body)
        elif get_secret(project, name) is not None:
            delete_secret(project, name)


def delete_extra_secrets(project: str, key: str) -> None:
    set_extra_secrets(project, key, [])


def delete_secret(project: str, key: str) -> bool:
    """Remove CredMan entry (best-effort) and local mirror file."""
    target = credman_target(project, key)
    ok = True
    if os.name == "nt" and not _force_file_store():
        try:
            proc = subprocess.run(
                ["cmdkey", f"/delete:{target}"],
                **_cmdkey_run_kwargs(),
            )
            ok = proc.returncode == 0 or "cannot find" in (proc.stderr or "").lower()
        except Exception as e:
            logger.warning("cmdkey delete failed: %s", e)
            ok = False
    path = _secrets_dir() / f"{_safe_name(target)}.secret"
    try:
        if path.is_file():
            path.unlink()
    except OSError as e:
        logger.warning("mirror delete failed: %s", e)
        ok = False
    return ok


def _force_file_store() -> bool:
    return (os.getenv("POWERCORE_VAULT_FILE_STORE") or "").strip() in ("1", "true", "yes")


def _cmdkey_put(target: str, value: str) -> bool:
    try:
        proc = subprocess.run(
            ["cmdkey", f"/generic:{target}", "/user:powercore", f"/pass:{value}"],
            **_cmdkey_run_kwargs(),
        )
        ok = proc.returncode == 0
        if not ok:
            logger.warning("cmdkey failed rc=%s stderr=%s", proc.returncode, proc.stderr)
        # Mirror for reveal (cmdkey cannot read back easily)
        _file_put_target(target, value)
        return ok
    except Exception as e:
        logger.warning("cmdkey put failed: %s", e)
        return _file_put_target(target, value)


def _secrets_dir() -> Path:
    d = vault_dir() / "secrets-mirror"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _safe_name(target: str) -> str:
    # Windows forbids ':' in filenames; paired keys use '::secret' in the target.
    return (
        target.replace("/", "__")
        .replace("\\", "__")
        .replace(":", "_")
    )


def _file_put(project: str, key: str, value: str) -> bool:
    return _file_put_target(credman_target(project, key), value)


def _file_put_target(target: str, value: str) -> bool:
    path = _secrets_dir() / f"{_safe_name(target)}.secret"
    path.write_text(value, encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return True


def _file_get(project: str, key: str) -> str | None:
    path = _secrets_dir() / f"{_safe_name(credman_target(project, key))}.secret"
    if not path.is_file():
        return None
    return path.read_text(encoding="utf-8")
