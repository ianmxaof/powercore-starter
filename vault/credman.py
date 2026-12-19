"""Vault secret bodies in Windows Credential Manager (<prefix>/<project>/<KEY>, prefix default "PowerCore").

No plaintext copies: values too large for Credential Manager, or every value when
POWERCORE_VAULT_FILE_STORE=1, go to DPAPI-encrypted files under the vault folder.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

from vault import wincred
from vault.paths import vault_dir

logger = logging.getLogger(__name__)

# Sibling encrypted body on the same catalog row (e.g. sk_* next to pk_*).
# Never create a catalog key_name with this suffix — CredMan-only companion slot.
PAIRED_SECRET_SUFFIX = "::secret"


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
    """Persist a secret body: Credential Manager, or a DPAPI-encrypted file when too large."""
    if not key or not value:
        return False
    target = credman_target(project, key)
    if not wincred.available():
        logger.warning("vault secrets need Windows (Credential Manager / DPAPI); nothing stored")
        return False
    if not _force_file_store() and wincred.cred_write(target, value):
        _sealed_path(target).unlink(missing_ok=True)
        return True
    return _sealed_put(target, value)


def get_secret(project: str, key: str) -> str | None:
    if not wincred.available():
        return None
    target = credman_target(project, key)
    if not _force_file_store():
        body = wincred.cred_read(target)
        if body is not None:
            return body
    return _sealed_get(target)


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
    """Remove the Credential Manager entry and any sealed file for this key."""
    if not wincred.available():
        return True
    target = credman_target(project, key)
    ok = True
    if not _force_file_store():
        try:
            ok = wincred.cred_delete(target)
        except OSError as e:
            logger.warning("credential delete failed: %s", e)
            ok = False
    try:
        _sealed_path(target).unlink(missing_ok=True)
    except OSError as e:
        logger.warning("sealed file delete failed: %s", e)
        ok = False
    return ok


def _force_file_store() -> bool:
    return (os.getenv("POWERCORE_VAULT_FILE_STORE") or "").strip() in ("1", "true", "yes")


def _sealed_dir() -> Path:
    d = vault_dir() / "sealed"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _safe_name(target: str) -> str:
    # Windows forbids ':' in filenames; paired keys use '::secret' in the target.
    return (
        target.replace("/", "__")
        .replace("\\", "__")
        .replace(":", "_")
    )


def _sealed_path(target: str) -> Path:
    return _sealed_dir() / f"{_safe_name(target)}.dpapi"


def _sealed_put(target: str, value: str) -> bool:
    try:
        _sealed_path(target).write_bytes(wincred.dpapi_protect(value.encode("utf-8")))
        return True
    except OSError as e:
        logger.warning("sealed write failed: %s", e)
        return False


def _sealed_get(target: str) -> str | None:
    path = _sealed_path(target)
    if not path.is_file():
        return None
    try:
        return wincred.dpapi_unprotect(path.read_bytes()).decode("utf-8")
    except OSError as e:
        logger.warning("sealed read failed: %s", e)
        return None
