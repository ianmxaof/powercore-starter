"""First-class .env → Vault import.

Scans dotenv text for API keys, tokens, secrets, client ids, etc.
Skips on/off flags (0/1/true/false), ports, paths, and plain config.
Only extracted secret bodies are stored (CredMan / mirror) — the .env file
itself is never persisted in the catalog.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from vault.rotator.classify import classify_secret
from vault.rotator.endpoints import resolve_hop_endpoint
from vault.snippet_parse import mask_secret
from vault.suggest import looks_like_secret, normalize_key, suggest_project

# Values that are almost never secrets (feature flags, toggles, empties).
_SKIP_VALUES = frozenset(
    {
        "",
        "0",
        "1",
        "-1",
        "true",
        "false",
        "yes",
        "no",
        "on",
        "off",
        "none",
        "null",
        "nil",
        "undefined",
        "changeme",
        "xxx",
        "TODO",
        "todo",
        "default",
        "production",
        "development",
        "staging",
        "test",
        "debug",
        "info",
        "warning",
        "error",
        "utf-8",
        "utf8",
    }
)

_PLACEHOLDER_RE = re.compile(
    r"(?i)("
    r"changeme|example|placeholder|xxx+|<.*>|\$\{|TODO|"
    r"your[_-]?.{0,24}?key|your[_-]?.{0,24}?token|"
    r"api[_-]?key[_-]?here|insert[_-]?key"
    r")",
)

# Key names that look like secrets / credentials worth vaulting.
_KEEP_KEY_RE = re.compile(
    r"(?i)("
    r"API[_-]?KEY|API[_-]?TOKEN|ACCESS[_-]?TOKEN|REFRESH[_-]?TOKEN|"
    # SECRET but not SECRETARY (prompt / bot-role names).
    r"SECRET(?!ARY)|PASSWORD|PASSWD|PRIVATE[_-]?KEY|CREDENTIAL|"
    r"CLIENT[_-]?SECRET|CLIENT[_-]?ID|"
    r"AUTH[_-]?KEY|AUTH[_-]?TOKEN|BEARER|"
    r"WEBHOOK[_-]?SECRET|SIGNING[_-]?SECRET|"
    r"BOT[_-]?TOKEN|APP[_-]?TOKEN|"
    r"ACCESS[_-]?KEY|SECRET[_-]?KEY|"
    r"API[_-]?HASH|API[_-]?ID|"  # app-id / hash style
    r"_TOKEN$|_SECRET$|_PASSWORD$|_CREDENTIALS?$"
    r")",
)

# Key names that are almost always non-secret config.
_SKIP_KEY_RE = re.compile(
    r"(?i)("
    r"^(DEBUG|VERBOSE|DRY[_-]?RUN|ENABLED?|DISABLED?|FEATURE_|"
    r"LOG[_-]?LEVEL|NODE[_-]?ENV|ENVIRONMENT|ENV|MODE|PORT|"
    r"HOST|HOSTNAME|WORKDIR|HOME|PATH|PYTHONPATH|TZ|LANG|"
    r"COLOR|THEME|TIMEOUT|INTERVAL|RETRIES|MAX_|MIN_|COUNT|"
    r"LIMIT|BATCH|WORKERS|THREADS|CONCURRENCY|"
    r"ENABLE_|DISABLE_|USE_|ALLOW_|SKIP_|FORCE_)"
    r"|_ENABLED$|_DISABLED$|_FLAG$|_MODE$|_LEVEL$|_PORT$|"
    r"_HOST$|_PATH$|_DIR$|_DIRECTORY$|_FILE$|_URL$|_URI$|"
    r"_BASE_URL$|_ENDPOINT$|_TIMEOUT$|_INTERVAL$|"
    r"_DEBUG$|_VERBOSE$|"
    r"_USERNAME$|_USER$|_EMAIL$|_CHAT[_-]?ID$|_CHANNEL[_-]?ID$|"
    r"_HANDLE$|_SLUG$|_NAME$"  # display names, not credentials
    r")",
)

# Companion URL keys → attach as endpoint on a related secret key.
_URL_SUFFIXES = (
    "_BASE_URL",
    "_API_BASE",
    "_API_URL",
    "_ENDPOINT",
    "_URL",
)


@dataclass
class EnvCandidate:
    key: str
    value: str
    keep: bool
    skip_reason: str | None = None
    secret_type: str = "api_key"
    suggested_project: str = "default"
    endpoint: str | None = None
    tags: list[str] = field(default_factory=list)
    is_llm: bool = False
    # Dedupe against existing Vault (filled when with_dedupe=True)
    dedupe: str = "new"  # new | identical | update | value_twin
    existing: dict[str, Any] | None = None
    value_twins: list[dict[str, Any]] = field(default_factory=list)
    default_selected: bool = True

    def to_public(self) -> dict[str, Any]:
        """Safe for API/UI — never includes the raw secret body."""
        return {
            "key": self.key,
            "keep": self.keep,
            "skip_reason": self.skip_reason,
            "secret_type": self.secret_type,
            "suggested_project": self.suggested_project,
            "endpoint": self.endpoint,
            "tags": list(self.tags),
            "is_llm": self.is_llm,
            "preview": mask_secret(self.value) if self.keep else None,
            "chars": len(self.value) if self.keep else 0,
            "dedupe": self.dedupe,
            "existing": self.existing,
            "value_twins": list(self.value_twins),
            "default_selected": self.default_selected,
        }


def parse_env_text(text: str) -> dict[str, str]:
    """Parse dotenv text → {KEY: value}. Last assignment wins. No expansion."""
    out: dict[str, str] = {}
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip()
        if not k:
            continue
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
            v = v[1:-1]
        out[k] = v
    return out


def parse_env_file(path: Path | str) -> dict[str, str]:
    return parse_env_text(Path(path).read_text(encoding="utf-8", errors="replace"))


def scan_env_text(
    text: str,
    *,
    default_project: str = "default",
    with_dedupe: bool = True,
    vault_kind: str | None = None,
) -> list[EnvCandidate]:
    """Classify every assignment as keep or skip (with reason).

    When ``with_dedupe`` is True, keepers are compared to the live Vault catalog
    (same project+key and identical value bodies elsewhere).
    """
    env = parse_env_text(text)
    url_map = _companion_urls(env)
    rows: list[EnvCandidate] = []
    for key, value in sorted(env.items()):
        rows.append(
            _classify_entry(
                key,
                value,
                env=env,
                url_map=url_map,
                default_project=default_project,
            )
        )
    if vault_kind:
        rows = _filter_by_vault_kind(rows, vault_kind)
    # Operator-selected vault name wins for routing + dedupe target.
    target = (default_project or "default").strip() or "default"
    if target != "default":
        for r in rows:
            if r.keep:
                r.suggested_project = target
    if with_dedupe:
        _attach_dedupe(rows, default_project=target)
    return rows


def scan_env_file(
    path: Path | str,
    *,
    default_project: str = "default",
    with_dedupe: bool = True,
    vault_kind: str | None = None,
) -> list[EnvCandidate]:
    return scan_env_text(
        Path(path).read_text(encoding="utf-8", errors="replace"),
        default_project=default_project,
        with_dedupe=with_dedupe,
        vault_kind=vault_kind,
    )

def keepers(candidates: list[EnvCandidate]) -> list[EnvCandidate]:
    return [c for c in candidates if c.keep]


def import_env_text(
    text: str,
    *,
    project: str | None = None,
    keys: list[str] | None = None,
    overwrite: bool = True,
    allow_value_duplicate: bool = True,
    dry_run: bool = False,
    source_label: str = ".env",
    skip_identical: bool = True,
    vault_kind: str | None = None,
) -> dict[str, Any]:
    """Import keepers from dotenv text into Vault. Never stores the file body.

    Runs a dedupe pass first. Identical project+key+value rows are skipped when
    ``skip_identical`` is True. Same-key different values overwrite only if
    ``overwrite`` is True.
    """
    from vault import catalog
    from vault.service import capture_secret

    default_project = (project or "default").strip() or "default"
    if project:
        catalog.upsert_vault(default_project)
    candidates = keepers(
        scan_env_text(
            text,
            default_project=default_project,
            with_dedupe=True,
            vault_kind=vault_kind,
        )
    )
    if keys is not None:
        wanted = {normalize_key(k) for k in keys}
        candidates = [c for c in candidates if normalize_key(c.key) in wanted]

    planned = []
    results = []
    skipped_identical = 0
    for c in candidates:
        proj = default_project if project else c.suggested_project
        catalog.upsert_vault(proj)
        item = {
            "key": c.key,
            "project": proj,
            "endpoint": c.endpoint,
            "tags": c.tags,
            "is_llm": c.is_llm,
            "preview": mask_secret(c.value),
            "dedupe": c.dedupe,
        }
        planned.append(item)
        if skip_identical and c.dedupe == "identical":
            skipped_identical += 1
            results.append({**item, "ok": True, "action": "skipped_identical"})
            continue
        if dry_run:
            results.append({**item, "ok": True, "action": "dry_run"})
            continue
        # Value twins: still allow unless operator refused duplicates
        allow_dup = allow_value_duplicate or c.dedupe != "value_twin"
        r = capture_secret(
            value=c.value,
            key=c.key,
            project=proj,
            secret_type=c.secret_type,
            description=f"Imported from {source_label}",
            endpoint=c.endpoint,
            tags=c.tags or None,
            page_url=f"file://{source_label}",
            require_looks_like=False,
            overwrite=overwrite,
            allow_value_duplicate=allow_dup,
            auto_project=False,
        )
        action = "upsert" if r.get("ok") else "fail"
        if r.get("ok") and r.get("overwrote"):
            action = "updated"
        elif r.get("ok"):
            action = "created"
        results.append(
            {
                **item,
                "ok": bool(r.get("ok")),
                "id": r.get("id"),
                "error": r.get("error"),
                "overwrote": r.get("overwrote"),
                "action": action,
            }
        )

    ok_n = sum(1 for r in results if r.get("ok") and r.get("action") not in ("skipped_identical",))
    fail_n = sum(1 for r in results if not r.get("ok"))
    return {
        "ok": fail_n == 0,
        "dry_run": dry_run,
        "source": source_label,
        "scanned": len(parse_env_text(text)),
        "keepers": len(candidates),
        "imported": ok_n,
        "failed": fail_n,
        "skipped_identical": skipped_identical,
        "results": results,
    }

def import_env_file(
    path: Path | str,
    *,
    project: str | None = None,
    keys: list[str] | None = None,
    overwrite: bool = True,
    allow_value_duplicate: bool = True,
    dry_run: bool = False,
    skip_identical: bool = True,
    vault_kind: str | None = None,
) -> dict[str, Any]:
    p = Path(path)
    return import_env_text(
        p.read_text(encoding="utf-8", errors="replace"),
        project=project,
        keys=keys,
        overwrite=overwrite,
        allow_value_duplicate=allow_value_duplicate,
        dry_run=dry_run,
        source_label=p.name,
        skip_identical=skip_identical,
        vault_kind=vault_kind,
    )


def _is_client_id_key(key: str, secret_type: str) -> bool:
    if secret_type == "public":
        return True
    return bool(
        re.search(r"(?i)CLIENT[_-]?ID|API[_-]?ID|API[_-]?HASH", key)
        and not re.search(r"(?i)SECRET|TOKEN|API[_-]?KEY", key)
    )


def _filter_by_vault_kind(rows: list[EnvCandidate], kind: str) -> list[EnvCandidate]:
    k = (kind or "general").strip().lower()
    if k in ("", "general"):
        return rows
    out: list[EnvCandidate] = []
    for r in rows:
        if not r.keep:
            out.append(r)
            continue
        match = True
        if k == "llm":
            match = r.is_llm
        elif k == "client_ids":
            match = _is_client_id_key(r.key, r.secret_type)
        elif k == "api_keys":
            match = not _is_client_id_key(r.key, r.secret_type)
        if match:
            out.append(r)
        else:
            out.append(
                EnvCandidate(
                    r.key,
                    r.value,
                    False,
                    skip_reason="vault_kind_filter",
                    secret_type=r.secret_type,
                )
            )
    return out


def _attach_dedupe(rows: list[EnvCandidate], *, default_project: str) -> None:
    """Annotate keepers with existing same-key / value-twin status."""
    try:
        from vault import catalog, credman
    except Exception:
        return

    # One pass over catalog bodies for value twin index
    by_value: dict[str, list[dict[str, Any]]] = {}
    by_proj_key: dict[tuple[str, str], dict[str, Any]] = {}
    for meta in catalog.list_secrets():
        proj = (meta.get("project") or "default").strip() or "default"
        kn = (meta.get("key_name") or "").strip()
        brief = {
            "id": meta.get("id"),
            "project": proj,
            "key_name": kn,
            "description": meta.get("description"),
            "endpoint": meta.get("endpoint"),
        }
        by_proj_key[(proj, kn)] = brief
        body = credman.get_secret(proj, kn)
        if body is not None and body.strip():
            by_value.setdefault(body.strip(), []).append(brief)

    for c in rows:
        if not c.keep:
            continue
        proj = (c.suggested_project or default_project or "default").strip() or "default"
        # When operator forces a vault later, dedupe still useful against suggested proj
        existing = by_proj_key.get((proj, c.key))
        # Also check default_project if different
        if existing is None and default_project and default_project != proj:
            existing = by_proj_key.get((default_project, c.key))
        twins = [t for t in by_value.get(c.value.strip(), []) if t.get("key_name") != c.key]
        # Same key+value elsewhere under different project still counts as twin for status
        same_key_same_value = False
        if existing:
            body = credman.get_secret(
                existing.get("project") or proj, existing.get("key_name") or c.key
            )
            if body is not None and body.strip() == c.value.strip():
                same_key_same_value = True

        c.existing = existing
        c.value_twins = twins
        if existing and same_key_same_value:
            c.dedupe = "identical"
            c.default_selected = False
        elif existing:
            c.dedupe = "update"
            c.default_selected = True
        elif twins:
            c.dedupe = "value_twin"
            c.default_selected = False
        else:
            c.dedupe = "new"
            c.default_selected = True


def _companion_urls(env: dict[str, str]) -> dict[str, str]:
    """Map normalized secret stem → URL from companion *_BASE_URL / *_URL keys."""
    out: dict[str, str] = {}
    for k, v in env.items():
        if not _is_http_url(v):
            continue
        upper = k.upper()
        for suf in _URL_SUFFIXES:
            if upper.endswith(suf):
                stem = upper[: -len(suf)].rstrip("_")
                if stem:
                    out[stem] = v.rstrip("/")
                break
    return out


def _endpoint_for(key: str, url_map: dict[str, str], is_llm: bool, provider: str | None) -> str | None:
    upper = key.upper()
    # Strip common secret suffixes to find stem
    for suf in (
        "_API_KEY",
        "_API_TOKEN",
        "_ACCESS_TOKEN",
        "_SECRET_KEY",
        "_CLIENT_SECRET",
        "_BOT_TOKEN",
        "_TOKEN",
        "_SECRET",
        "_KEY",
        "_API",
    ):
        if upper.endswith(suf):
            stem = upper[: -len(suf)].rstrip("_")
            if stem in url_map:
                return url_map[stem]
            break
    if is_llm and provider:
        return resolve_hop_endpoint(provider=provider, endpoint=None)
    return None


def _classify_entry(
    key: str,
    value: str,
    *,
    env: dict[str, str],
    url_map: dict[str, str],
    default_project: str,
) -> EnvCandidate:
    val = (value or "").strip()
    nk = normalize_key(key) or key

    if val.lower() in _SKIP_VALUES or val in _SKIP_VALUES:
        return EnvCandidate(nk, val, False, skip_reason="toggle_or_empty")

    if _PLACEHOLDER_RE.search(val):
        return EnvCandidate(nk, val, False, skip_reason="placeholder")

    if _SKIP_KEY_RE.search(key) and not _KEEP_KEY_RE.search(key):
        # BASE_URL / PORT / ENABLE_* etc.
        return EnvCandidate(nk, val, False, skip_reason="config_key")

    if _is_http_url(val) and not _KEEP_KEY_RE.search(key):
        return EnvCandidate(nk, val, False, skip_reason="public_url")

    if _looks_like_path(val):
        return EnvCandidate(nk, val, False, skip_reason="path")

    if _is_plain_number(val) and not _KEEP_KEY_RE.search(key):
        return EnvCandidate(nk, val, False, skip_reason="number")

    keep_by_name = bool(_KEEP_KEY_RE.search(key))
    keep_by_value = looks_like_secret(val, secret_type="api_key") and not _is_http_url(val)
    keep_client_id = bool(re.search(r"(?i)CLIENT[_-]?ID|API[_-]?ID|API[_-]?HASH", key)) and _looks_like_id(
        val
    )

    if not (keep_by_name or keep_by_value or keep_client_id):
        return EnvCandidate(nk, val, False, skip_reason="not_secret_shaped")

    # Name matched but value is a toggle/number — still skip
    if keep_by_name and (val.lower() in _SKIP_VALUES or _is_plain_number(val)):
        if not keep_client_id and not (keep_by_value and len(val) >= 16):
            return EnvCandidate(nk, val, False, skip_reason="non_secret_value")

    if len(val) < 8:
        return EnvCandidate(nk, val, False, skip_reason="too_short")

    if re.search(r"\s", val) and not keep_client_id:
        return EnvCandidate(nk, val, False, skip_reason="whitespace")

    secret_type = "api_key"
    if re.search(r"(?i)CLIENT[_-]?ID|API[_-]?ID", key) and not re.search(
        r"(?i)SECRET|TOKEN|KEY$", key
    ):
        secret_type = "public"

    llm = classify_secret(key_name=nk, endpoint=None, value=val)
    tags: list[str] = []
    if llm.get("is_llm"):
        tags.extend(llm.get("tags") or ["llm"])

    endpoint = _endpoint_for(
        nk, url_map, bool(llm.get("is_llm")), llm.get("provider_hint")
    )

    proj = default_project
    if default_project == "default":
        proj = suggest_project(
            value=val,
            key_name=nk,
            endpoint=endpoint or "",
        )

    return EnvCandidate(
        key=nk,
        value=val,
        keep=True,
        secret_type=secret_type,
        suggested_project=proj,
        endpoint=endpoint,
        tags=tags,
        is_llm=bool(llm.get("is_llm")),
    )


def _is_http_url(value: str) -> bool:
    v = (value or "").strip()
    if not re.match(r"(?i)^https?://", v):
        return False
    try:
        p = urlparse(v)
        return bool(p.scheme and p.netloc)
    except Exception:
        return False


def _looks_like_path(value: str) -> bool:
    v = (value or "").strip()
    if re.match(r"^[A-Za-z]:[\\/]", v):
        return True
    if v.startswith(("/", "./", "../", "~/", "~/")):
        return True
    if "\\" in v and "/" not in v and len(v) > 3:
        return True
    return False


def _is_plain_number(value: str) -> bool:
    v = (value or "").strip()
    return bool(re.fullmatch(r"-?\d+(\.\d+)?", v))


def _looks_like_id(value: str) -> bool:
    v = (value or "").strip()
    if len(v) < 8 or len(v) > 200:
        return False
    if re.search(r"\s", v):
        return False
    # Some api_id values are numeric — allow when long enough digits
    if v.isdigit() and len(v) >= 5:
        return True
    return bool(re.fullmatch(r"[A-Za-z0-9._\-+/=]+", v))
