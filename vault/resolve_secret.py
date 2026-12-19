"""Shared Vault API-key resolution for every PowerCore product.

Products ask by intended name(s); we check env, then the secret catalog, matching
exact names and fingerprint-equivalent spellings (VIRUSTOTAL_API_KEY ↔ VIRUS_TOTAL_API).
Never log or return secret bodies from HTTP handlers — callers use the body locally.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Any, Iterable, Sequence


# Trailing tokens stripped when building a match fingerprint (order matters).
_FP_SUFFIXES = (
    "ACCESSKEY",
    "APIKEY",
    "SECRETKEY",
    "SECRET",
    "TOKEN",
    "ACCESS",
    "API",
    "KEY",
)


def normalize_secret_name(name: str) -> str:
    """Upper snake; collapse non-alnum to underscores (same spirit as suggest.normalize_key)."""
    k = re.sub(r"[^A-Za-z0-9]+", "_", (name or "").strip())
    return re.sub(r"_+", "_", k).strip("_").upper()


def key_fingerprint(name: str) -> str:
    """Alphanumeric core of a key name with common suffix tokens stripped.

    VIRUSTOTAL_API_KEY → VIRUSTOTAL
    VIRUS_TOTAL_API    → VIRUSTOTAL
    """
    n = re.sub(r"[^A-Za-z0-9]", "", (name or "").upper())
    changed = True
    while changed and len(n) > 4:
        changed = False
        for suf in _FP_SUFFIXES:
            if n.endswith(suf) and len(n) - len(suf) >= 3:
                n = n[: -len(suf)]
                changed = True
                break
    return n


@dataclass(frozen=True)
class ResolvedSecret:
    value: str
    key_name: str
    project: str | None
    source: str  # "env" | "vault"


@dataclass(frozen=True)
class ResolvedKeyPair:
    """Public + sibling encrypted secret on one Vault card (e.g. pk_* + sk_*)."""

    public: str
    secret: str
    key_name: str
    project: str | None
    source: str  # "env" | "vault"


def _wanted_set(names: Sequence[str]) -> tuple[set[str], set[str]]:
    exact: set[str] = set()
    fps: set[str] = set()
    for raw in names:
        n = normalize_secret_name(raw)
        if not n:
            continue
        exact.add(n)
        fp = key_fingerprint(n)
        if fp:
            fps.add(fp)
    return exact, fps


def _meta_matches(meta_key: str, exact: set[str], fps: set[str]) -> bool:
    n = normalize_secret_name(meta_key)
    if not n:
        return False
    if n in exact:
        return True
    fp = key_fingerprint(n)
    return bool(fp) and fp in fps


def resolve_api_key(
    names: str | Sequence[str],
    *,
    preferred_project: str | None = None,
    env: bool = True,
) -> ResolvedSecret | None:
    """Resolve a secret body by intended name(s).

    Order: env (any alias) → catalog rows in preferred project → other projects.
    Catalog match is exact normalized name OR shared fingerprint.
    """
    if isinstance(names, str):
        name_list: list[str] = [names]
    else:
        name_list = [str(x) for x in names if str(x).strip()]
    exact, fps = _wanted_set(name_list)
    if not exact and not fps:
        return None

    if env:
        for raw in name_list:
            n = normalize_secret_name(raw)
            # Also try the raw env var as stored (operator may set either form).
            for candidate in (n, (raw or "").strip()):
                if not candidate:
                    continue
                body = (os.environ.get(candidate) or "").strip()
                if body:
                    return ResolvedSecret(value=body, key_name=candidate, project=None, source="env")
        # Fingerprint env: rare, but catch VIRUS_TOTAL_API if only that is exported.
        for k, v in os.environ.items():
            if not v or not v.strip():
                continue
            if _meta_matches(k, exact, fps):
                return ResolvedSecret(
                    value=v.strip(),
                    key_name=k,
                    project=None,
                    source="env",
                )

    try:
        from vault import catalog, credman
    except Exception:
        return None

    try:
        rows = catalog.list_secrets()
    except Exception:
        return None

    pref = (preferred_project or "").strip() or None
    preferred_hits: list[dict[str, Any]] = []
    other_hits: list[dict[str, Any]] = []
    for meta in rows or []:
        kn = str(meta.get("key_name") or "")
        if not _meta_matches(kn, exact, fps):
            continue
        bucket = preferred_hits if pref and str(meta.get("project") or "") == pref else other_hits
        bucket.append(meta)

    for meta in preferred_hits + other_hits:
        project = str(meta.get("project") or "default").strip() or "default"
        kn = str(meta.get("key_name") or "").strip()
        if not kn:
            continue
        try:
            body = credman.get_secret(project, kn)
        except Exception:
            body = None
        if body and str(body).strip():
            return ResolvedSecret(
                value=str(body).strip(),
                key_name=kn,
                project=project,
                source="vault",
            )
    return None


def has_api_key(names: str | Sequence[str], *, preferred_project: str | None = None) -> bool:
    return resolve_api_key(names, preferred_project=preferred_project) is not None


def _env_pair_candidates(names: Sequence[str]) -> list[tuple[str, str, str]]:
    """Yield (public_env, secret_env, key_name) pairs to probe."""
    out: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str]] = set()
    for raw in names:
        n = normalize_secret_name(raw)
        if not n:
            continue
        candidates = (
            (n, f"{n}_SECRET"),
            (f"{n}_PUBLIC", f"{n}_SECRET"),
            (f"{n}_PUB", f"{n}_SECRET"),
            (n, f"{n}_SK"),
        )
        for pub_k, sec_k in candidates:
            slot = (pub_k, sec_k)
            if slot in seen:
                continue
            seen.add(slot)
            out.append((pub_k, sec_k, n))
    return out


def resolve_api_key_pair(
    names: str | Sequence[str],
    *,
    preferred_project: str | None = None,
    env: bool = True,
) -> ResolvedKeyPair | None:
    """Resolve ``{public, secret}`` for a Vault key card (or env aliases).

    Vault: primary CredMan body = public (e.g. ``pk_*``); paired ``::secret``
    body = private (e.g. ``sk_*``). Env: ``NAME`` + ``NAME_SECRET``, or
    ``NAME_PUBLIC`` + ``NAME_SECRET``.
    """
    if isinstance(names, str):
        name_list: list[str] = [names]
    else:
        name_list = [str(x) for x in names if str(x).strip()]
    exact, fps = _wanted_set(name_list)
    if not exact and not fps:
        return None

    if env:
        for pub_k, sec_k, key_name in _env_pair_candidates(name_list):
            pub = (os.environ.get(pub_k) or "").strip()
            sec = (os.environ.get(sec_k) or "").strip()
            if pub and sec:
                return ResolvedKeyPair(
                    public=pub,
                    secret=sec,
                    key_name=key_name,
                    project=None,
                    source="env",
                )

    try:
        from vault import catalog, credman
    except Exception:
        return None

    try:
        rows = catalog.list_secrets()
    except Exception:
        return None

    pref = (preferred_project or "").strip() or None
    preferred_hits: list[dict[str, Any]] = []
    other_hits: list[dict[str, Any]] = []
    for meta in rows or []:
        kn = str(meta.get("key_name") or "")
        if not _meta_matches(kn, exact, fps):
            continue
        bucket = preferred_hits if pref and str(meta.get("project") or "") == pref else other_hits
        bucket.append(meta)

    for meta in preferred_hits + other_hits:
        project = str(meta.get("project") or "default").strip() or "default"
        kn = str(meta.get("key_name") or "").strip()
        if not kn:
            continue
        try:
            public = credman.get_secret(project, kn)
            secret = credman.get_paired_secret(project, kn)
        except Exception:
            continue
        pub = (public or "").strip()
        sec = (secret or "").strip()
        if pub and sec:
            return ResolvedKeyPair(
                public=pub,
                secret=sec,
                key_name=kn,
                project=project,
                source="vault",
            )
    return None


def has_api_key_pair(
    names: str | Sequence[str], *, preferred_project: str | None = None
) -> bool:
    return resolve_api_key_pair(names, preferred_project=preferred_project) is not None


def expand_aliases(*names: str, extra: Iterable[str] | None = None) -> list[str]:
    """Deduped list for callers that want to pass aliases explicitly."""
    out: list[str] = []
    seen: set[str] = set()
    for raw in list(names) + list(extra or ()):
        n = normalize_secret_name(raw)
        if n and n not in seen:
            seen.add(n)
            out.append(n)
    return out
