"""Capture orchestration — catalog + CredMan primary."""

from __future__ import annotations

import urllib.error
import urllib.request
from typing import Any

from vault import catalog, credman
from vault.snippet_parse import resolve_capture_value
from vault.suggest import looks_like_secret, normalize_key, suggest_key, suggest_project


def _meta_brief(meta: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": meta.get("id"),
        "project": meta.get("project"),
        "key_name": meta.get("key_name"),
        "description": meta.get("description"),
        "endpoint": meta.get("endpoint"),
        "has_secret": bool(meta.get("has_secret")),
    }


def _apply_paired_secret(
    project: str,
    key_name: str,
    *,
    secret: str | None,
    clear_if_empty: bool,
) -> bool | None:
    """
    Persist sibling encrypted `secret` body.

    Returns has_secret flag to store in catalog, or None when unchanged.
    - secret is None → leave paired body as-is
    - secret == "" and clear_if_empty → delete paired body
    - non-empty secret → store paired body
    """
    if secret is None:
        return None
    body = secret.strip()
    if not body:
        if clear_if_empty:
            credman.delete_paired_secret(project, key_name)
            return False
        return None
    credman.put_paired_secret(project, key_name, body)
    return True


def find_value_twins(
    value: str,
    *,
    exclude_id: str | None = None,
) -> list[dict[str, Any]]:
    """Secrets whose CredMan body exactly matches ``value`` (excluding ``exclude_id``)."""
    needle = (value or "").strip()
    if not needle:
        return []
    twins: list[dict[str, Any]] = []
    for meta in catalog.list_secrets():
        sid = str(meta.get("id") or "")
        if exclude_id and sid == exclude_id:
            continue
        body = credman.get_secret(meta.get("project") or "default", meta.get("key_name") or "")
        if body is not None and body.strip() == needle:
            twins.append(_meta_brief(meta))
    return twins


def capture_secret(
    *,
    value: str | None = None,
    key: str | None = None,
    project: str = "default",
    secret_type: str = "api_key",
    page_url: str | None = None,
    tags: list[str] | None = None,
    description: str | None = None,
    endpoint: str | None = None,
    secret: str | None = None,
    snippet: str | None = None,
    fields: list[dict[str, Any]] | None = None,
    extra_secrets: list[str] | None = None,
    model: str | None = None,
    require_looks_like: bool = True,
    overwrite: bool = True,
    allow_value_duplicate: bool = True,
    auto_project: bool = False,
    org: str | None = None,
) -> dict[str, Any]:
    resolved, parsed = resolve_capture_value(value=value, snippet=snippet)
    if not resolved:
        if snippet or (value and parsed and not parsed.ok):
            return {
                "ok": False,
                "error": (parsed.error if parsed else "snippet_no_key") or "snippet_no_key",
                "parse": parsed.to_public_dict() if parsed else None,
            }
        return {"ok": False, "error": "empty_value"}

    value = resolved
    if parsed and parsed.ok:
        if not (endpoint or "").strip() and parsed.endpoint:
            endpoint = parsed.endpoint
        if not (key or "").strip() and parsed.suggested_key:
            key = parsed.suggested_key
        if not (page_url or "").strip() and parsed.endpoint:
            page_url = parsed.endpoint

    if require_looks_like and not looks_like_secret(value, secret_type=secret_type):
        return {"ok": False, "error": "value_does_not_look_like_secret"}

    kind_hint = None
    if (secret_type or "").lower() in ("sponsor", "sponsor_link"):
        kind_hint = "sponsor"
    elif tags:
        for t in tags:
            tl = str(t or "").lower()
            if tl in ("token", "api", "key", "secret", "sponsor"):
                kind_hint = tl
                break
    key_name = normalize_key(key or "") or suggest_key(
        value=value,
        page_url=page_url or endpoint or "",
        org=(org or "powercore"),
        kind=kind_hint,
    )
    if not key_name:
        return {"ok": False, "error": "key_required", "suggested_key": None}

    project = (project or "default").strip() or "default"
    if auto_project and project == "default":
        suggested = suggest_project(
            value=value,
            key_name=key_name,
            endpoint=endpoint or "",
            page_url=page_url or "",
        )
        if suggested and suggested != "default":
            project = suggested

    existing = catalog.get_by_project_key(project, key_name)
    if existing and not overwrite:
        return {
            "ok": False,
            "error": "overwrite_required",
            "existing": _meta_brief(existing),
            "project": project,
            "key": key_name,
            "suggested_project": suggest_project(
                value=value, key_name=key_name, endpoint=endpoint or "", page_url=page_url or ""
            ),
        }

    twins = find_value_twins(value, exclude_id=str(existing["id"]) if existing else None)
    if twins and not allow_value_duplicate:
        return {
            "ok": False,
            "error": "value_duplicate",
            "value_twins": twins,
            "project": project,
            "key": key_name,
            "suggested_project": suggest_project(
                value=value, key_name=key_name, endpoint=endpoint or "", page_url=page_url or ""
            ),
        }

    from vault.rotator.arm import arm_llm_meta
    from vault.secret_fields import fields_to_legacy, legacy_to_fields, normalize_fields

    fields_n = (
        normalize_fields(fields)
        if fields is not None
        else legacy_to_fields(endpoint=endpoint, has_secret=True)
    )
    legacy = fields_to_legacy(fields_n)
    if not (endpoint or "").strip() and legacy.get("endpoint"):
        endpoint = legacy["endpoint"]

    armed = arm_llm_meta(
        key_name=key_name,
        endpoint=endpoint,
        value=value,
        tags=list(tags or []),
    )
    merged_tags = list(armed.get("tags") or [])
    endpoint = armed.get("endpoint") or endpoint

    # Paired sibling (optional). Primary body is stored next — has_secret follows primary|paired.
    paired_flag = _apply_paired_secret(
        project, key_name, secret=secret, clear_if_empty=True  # gitleaks:allow (variable, not a key)
    )
    if extra_secrets is not None:
        credman.set_extra_secrets(project, key_name, extra_secrets)
    stored = credman.put_secret(project, key_name, value)
    primary_present = stored or credman.get_secret(project, key_name) is not None
    paired_present = (
        paired_flag is True
        or (
            paired_flag is None
            and credman.get_paired_secret(project, key_name) is not None
        )
    )
    has_secret_flag = bool(primary_present or paired_present)

    meta = catalog.upsert_secret(
        project=project,
        key_name=key_name,
        secret_type=secret_type,
        tags=merged_tags or None,
        page_url=page_url,
        description=description,
        endpoint=endpoint,
        has_secret=has_secret_flag,
        fields=fields_n,
        model=model,
    )
    out: dict[str, Any] = {
        "ok": True,
        "id": meta["id"],
        "project": project,
        "key": key_name,
        "secret_type": secret_type,
        "description": meta.get("description"),
        "endpoint": meta.get("endpoint"),
        "fields": meta.get("fields") or [],
        "model": meta.get("model"),
        "has_secret": bool(meta.get("has_secret")),
        "credman_stored": stored,
        "credman_target": credman.credman_target(project, key_name),
        "overwrote": bool(existing),
        "armed_llm": bool(armed.get("is_llm")),
        "provider_hint": armed.get("provider_hint"),
    }
    if parsed and parsed.ok:
        out["extracted_from"] = parsed.format
        out["value_preview"] = parsed.to_public_dict().get("preview")
    return out


def update_secret(
    secret_id: str,
    *,
    value: str | None = None,
    key: str | None = None,
    project: str | None = None,
    secret_type: str | None = None,
    tags: list[str] | None = None,
    page_url: str | None = None,
    description: str | None = None,
    endpoint: str | None = None,
    secret: str | None = None,
    fields: list[dict[str, Any]] | None = None,
    extra_secrets: list[str] | None = None,
    model: str | None = None,
    card_image: str | None = None,
    overwrite: bool = True,
    allow_value_duplicate: bool = True,
) -> dict[str, Any]:
    meta = catalog.get_by_id(secret_id)
    if not meta:
        return {"ok": False, "error": "not_found"}

    old_project = meta["project"]
    old_key = meta["key_name"]
    new_project = (project if project is not None else old_project).strip() or "default"
    new_key = normalize_key(key) if key is not None else old_key
    if key is not None and not new_key:
        return {"ok": False, "error": "key_required"}

    if value is not None:
        resolved, parsed = resolve_capture_value(value=value)
        if not resolved:
            return {
                "ok": False,
                "error": (parsed.error if parsed else "empty_value") or "empty_value",
                "parse": parsed.to_public_dict() if parsed else None,
            }
        value = resolved
        if parsed and parsed.ok and not (endpoint or "").strip() and parsed.endpoint:
            endpoint = parsed.endpoint
        st = secret_type if secret_type is not None else meta["secret_type"]
        if st == "api_key" and not looks_like_secret(value, secret_type=st):
            return {"ok": False, "error": "value_does_not_look_like_secret"}

    slot = catalog.get_by_project_key(new_project, new_key)
    if slot and str(slot.get("id")) != str(secret_id):
        if not overwrite:
            return {
                "ok": False,
                "error": "overwrite_required",
                "existing": _meta_brief(slot),
                "project": new_project,
                "key": new_key,
            }
        # Confirmed overwrite of another slot — delete the other catalog row + CredMan.
        catalog.delete_secret(str(slot["id"]))
        credman.delete_secret(slot["project"], slot["key_name"])
        credman.delete_paired_secret(slot["project"], slot["key_name"])
        credman.delete_extra_secrets(slot["project"], slot["key_name"])

    if value is not None:
        twins = find_value_twins(value, exclude_id=secret_id)
        if twins and not allow_value_duplicate:
            return {
                "ok": False,
                "error": "value_duplicate",
                "value_twins": twins,
                "project": new_project,
                "key": new_key,
            }

    renamed = (new_project, new_key) != (old_project, old_key)
    if value is not None:
        if renamed:
            credman.delete_secret(old_project, old_key)
        credman.put_secret(new_project, new_key, value)
    elif renamed:
        body = credman.get_secret(old_project, old_key)
        if body is not None:
            credman.put_secret(new_project, new_key, body)
            credman.delete_secret(old_project, old_key)

    # Move or rewrite sibling secret body after primary rename.
    if renamed:
        old_paired = credman.get_paired_secret(old_project, old_key)
        if old_paired is not None and secret is None:
            credman.put_paired_secret(new_project, new_key, old_paired)
        credman.delete_paired_secret(old_project, old_key)
        old_extras = credman.get_extra_secrets(old_project, old_key)
        if old_extras and extra_secrets is None:
            credman.set_extra_secrets(new_project, new_key, old_extras)
        credman.delete_extra_secrets(old_project, old_key)

    paired_flag = _apply_paired_secret(
        new_project, new_key, secret=secret, clear_if_empty=True  # gitleaks:allow (variable, not a key)
    )
    if extra_secrets is not None:
        credman.set_extra_secrets(new_project, new_key, extra_secrets)
    primary_present = credman.get_secret(new_project, new_key) is not None
    paired_present = (
        paired_flag is True
        or (
            paired_flag is None
            and credman.get_paired_secret(new_project, new_key) is not None
        )
    )
    # Explicit clear of paired only (secret="") → paired_flag False; primary may remain.
    if paired_flag is False:
        paired_present = False
    has_secret_flag = bool(primary_present or paired_present)

    if fields is not None:
        from vault.secret_fields import fields_to_legacy, normalize_fields

        fields_n = normalize_fields(fields)
        legacy = fields_to_legacy(fields_n)
        if legacy.get("endpoint"):
            if endpoint is None:
                endpoint = legacy["endpoint"]
        elif not (endpoint or "").strip():
            # Every endpoint row removed → clear the legacy column too, or the
            # catalog read path resurrects it as a ghost endpoint row.
            endpoint = ""
    else:
        fields_n = None

    # Arm Rotator on write: classify + llm tag + default/normalized endpoint.
    from vault.rotator.arm import arm_llm_meta

    body_for_arm = (
        value
        if value is not None
        else credman.get_secret(new_project, new_key)
    )
    existing_tags = tags if tags is not None else list(meta.get("tags") or [])
    ep_for_arm = endpoint if endpoint is not None else meta.get("endpoint")
    armed = arm_llm_meta(
        key_name=new_key,
        endpoint=ep_for_arm,
        value=body_for_arm,
        tags=list(existing_tags or []),
    )
    final_tags = list(armed.get("tags") or existing_tags or [])
    final_endpoint = armed.get("endpoint") if armed.get("is_llm") else ep_for_arm
    if endpoint is not None or armed.get("is_llm"):
        # Persist armed endpoint when LLM, or explicit endpoint patch.
        if armed.get("is_llm") and armed.get("endpoint"):
            final_endpoint = armed.get("endpoint")
        elif endpoint is not None:
            final_endpoint = endpoint

    updated = catalog.update_secret_meta(
        secret_id,
        key_name=new_key,
        project=new_project,
        secret_type=secret_type,
        tags=final_tags,
        page_url=page_url,
        description=description,
        endpoint=final_endpoint,
        has_secret=has_secret_flag,
        fields=fields_n,
        model=model,
        card_image=card_image,
    )
    if not updated:
        return {"ok": False, "error": "not_found"}

    return {
        "ok": True,
        "meta": updated,
        "armed_llm": bool(armed.get("is_llm")),
        "provider_hint": armed.get("provider_hint"),
    }


def delete_secret(secret_id: str) -> dict[str, Any]:
    meta = catalog.delete_secret(secret_id)
    if not meta:
        return {"ok": False, "error": "not_found"}
    credman.delete_secret(meta["project"], meta["key_name"])
    credman.delete_paired_secret(meta["project"], meta["key_name"])
    credman.delete_extra_secrets(meta["project"], meta["key_name"])
    try:
        from vault.card_image import clear_card_image

        clear_card_image(secret_id)
    except Exception:
        pass
    return {"ok": True, "deleted": meta}


def scan_env(
    content: str,
    *,
    default_project: str = "default",
    with_dedupe: bool = True,
    vault_kind: str | None = None,
) -> dict[str, Any]:
    """Scan dotenv text; return public candidate list (no secret bodies)."""
    from vault.env_import import scan_env_text

    rows = scan_env_text(
        content,
        default_project=default_project,
        with_dedupe=with_dedupe,
        vault_kind=vault_kind,
    )
    keep = [r for r in rows if r.keep]
    skip = [r for r in rows if not r.keep]
    dedupe_counts = {
        "new": sum(1 for r in keep if r.dedupe == "new"),
        "identical": sum(1 for r in keep if r.dedupe == "identical"),
        "update": sum(1 for r in keep if r.dedupe == "update"),
        "value_twin": sum(1 for r in keep if r.dedupe == "value_twin"),
    }
    return {
        "ok": True,
        "scanned": len(rows),
        "keeper_count": len(keep),
        "skip_count": len(skip),
        "dedupe": dedupe_counts,
        "keepers": [r.to_public() for r in keep],
        "skipped": [r.to_public() for r in skip],
    }


def import_env(
    content: str,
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
    """Import secret-shaped assignments from dotenv text into Vault."""
    from vault.env_import import import_env_text

    return import_env_text(
        content,
        project=project,
        keys=keys,
        overwrite=overwrite,
        allow_value_duplicate=allow_value_duplicate,
        dry_run=dry_run,
        source_label=source_label,
        skip_identical=skip_identical,
        vault_kind=vault_kind,
    )


def list_vaults() -> dict[str, Any]:
    vaults = catalog.list_vaults()
    counts = catalog.count_secrets_by_vault()
    for v in vaults:
        v["secret_count"] = int(counts.get(v["name"], 0))
    return {"vaults": vaults, "total_secrets": sum(counts.values())}


def create_vault(
    name: str,
    *,
    label: str | None = None,
    kind: str = "general",
) -> dict[str, Any]:
    meta = catalog.upsert_vault(name, label=label, kind=kind)
    return {"ok": True, "vault": meta}


def delete_vault(name: str, *, force: bool = False) -> dict[str, Any]:
    return catalog.delete_vault(name, force=force)


def reveal_secret(secret_id: str) -> dict[str, Any]:
    meta = catalog.get_by_id(secret_id)
    if not meta:
        return {"ok": False, "error": "not_found"}
    body = credman.get_secret(meta["project"], meta["key_name"])
    if body is None:
        return {"ok": False, "error": "secret_body_missing", "meta": meta}
    paired = credman.get_paired_secret(meta["project"], meta["key_name"])
    paired_present = paired is not None and bool(str(paired).strip())
    # Catalog has_secret = primary body present (always true here) or paired.
    has_secret = True
    if bool(meta.get("has_secret")) != has_secret:
        catalog.update_secret_meta(secret_id, has_secret=has_secret)
        meta = catalog.get_by_id(secret_id) or meta
    touched = catalog.touch_secret_used(secret_id)
    if touched:
        meta = touched
    out: dict[str, Any] = {
        "ok": True,
        "meta": meta,
        "value": body,
        "has_secret": has_secret,
        "extra_secrets": credman.get_extra_secrets(meta["project"], meta["key_name"]),
    }
    if paired_present:
        out["secret"] = paired
    return out


def test_secret(secret_id: str) -> dict[str, Any]:
    """Best-effort live check: GET endpoint (or guessed OpenRouter) with Bearer token."""
    revealed = reveal_secret(secret_id)
    if not revealed.get("ok"):
        return revealed
    meta = revealed["meta"]
    value = revealed["value"]
    endpoint = (meta.get("endpoint") or "").strip()
    if not endpoint:
        key_u = (meta.get("key_name") or "").upper()
        if "OPENROUTER" in key_u:
            endpoint = "https://openrouter.ai/api/v1/models"
        elif "OPENAI" in key_u:
            endpoint = "https://api.openai.com/v1/models"
        elif "ANTHROPIC" in key_u:
            endpoint = "https://api.anthropic.com/v1/models"
        else:
            return {
                "ok": True,
                "tested": False,
                "reason": "no_endpoint",
                "hint": "Set an endpoint URL to enable live test.",
                "meta": meta,
            }

    headers = {"Authorization": f"Bearer {value}", "User-Agent": "PowerCore-Vault/0.1"}
    if "anthropic.com" in endpoint:
        headers = {
            "x-api-key": value,
            "anthropic-version": "2023-06-01",
            "User-Agent": "PowerCore-Vault/0.1",
        }
    req = urllib.request.Request(endpoint, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            return {
                "ok": True,
                "tested": True,
                "status": resp.status,
                "endpoint": endpoint,
                "meta": meta,
            }
    except urllib.error.HTTPError as e:
        return {
            "ok": False,
            "tested": True,
            "status": e.code,
            "endpoint": endpoint,
            "error": e.reason,
            "meta": meta,
        }
    except Exception as e:
        return {"ok": False, "tested": True, "endpoint": endpoint, "error": str(e), "meta": meta}


def list_secrets(project: str | None = None) -> list[dict[str, Any]]:
    return catalog.list_secrets(project=project)


def _resolve_openrouter_management_key() -> str | None:
    from vault.providers import openrouter_keys as ork

    for name in ork.MANAGEMENT_KEY_NAMES:
        meta = catalog.get_by_project_key("default", name)
        if not meta:
            # Also search any project
            for row in catalog.list_secrets():
                if (row.get("key_name") or "").upper() == name:
                    meta = row
                    break
        if not meta:
            continue
        body = credman.get_secret(meta["project"], meta["key_name"])
        if body and body.strip():
            return body.strip()
    return None


def rotate_secret(secret_id: str) -> dict[str, Any]:
    """Remote mint+revoke when supported. v1: OpenRouter Management API only."""
    from vault.providers import openrouter_keys as ork

    revealed = reveal_secret(secret_id)
    if not revealed.get("ok"):
        return revealed
    meta = revealed["meta"]
    value = str(revealed.get("value") or "")
    if not ork.is_openrouter_secret(
        key_name=str(meta.get("key_name") or ""),
        value=value,
        endpoint=str(meta.get("endpoint") or ""),
    ):
        return {
            "ok": False,
            "error": "provider_unsupported",
            "hint": "Remote rotate v1 supports OpenRouter only.",
            "meta": meta,
        }
    mgmt = _resolve_openrouter_management_key()
    if not mgmt:
        return {
            "ok": False,
            "error": "management_key_missing",
            "hint": "Store OPENROUTER_MANAGEMENT_KEY in Vault (OpenRouter Management API key).",
            "meta": meta,
        }

    key_name = str(meta.get("key_name") or "PowerCore Vault")
    old_hash = ork.hash_tag(meta.get("tags") if isinstance(meta.get("tags"), list) else [])
    created = ork.create_key(mgmt, name=key_name)
    if not created.get("ok"):
        return {
            "ok": False,
            "error": "create_failed",
            "detail": created,
            "meta": meta,
        }
    new_key = str(created["key"])
    new_hash = str(created["hash"])

    # Persist new body + hash tag first (so a delete failure still leaves Vault usable).
    credman.put_secret(meta["project"], meta["key_name"], new_key)
    new_tags = ork.with_hash_tag(
        meta.get("tags") if isinstance(meta.get("tags"), list) else [],
        new_hash,
    )
    updated = catalog.update_secret_meta(secret_id, tags=new_tags)
    if not updated:
        return {"ok": False, "error": "catalog_update_failed", "meta": meta}

    revoked = False
    revoke_note = None
    target_hash = old_hash
    if not target_hash:
        listed = ork.list_keys(mgmt, include_disabled=True)
        if listed.get("ok"):
            target_hash = ork.find_unique_hash_by_name(listed.get("keys") or [], key_name)
            if not target_hash:
                revoke_note = "old_hash_unknown"
        else:
            revoke_note = "list_failed_for_old_hash"

    if target_hash and target_hash != new_hash:
        deleted = ork.delete_key(mgmt, target_hash)
        revoked = bool(deleted.get("ok"))
        if not revoked:
            revoke_note = deleted
    elif not target_hash:
        revoke_note = revoke_note or "old_key_not_revoked"

    return {
        "ok": True,
        "provider": "openrouter",
        "revoked_old": revoked,
        "revoke_note": revoke_note,
        "meta": updated,
        "preview": f"{new_key[:4]}…{new_key[-4:]}" if len(new_key) > 8 else "•",
    }
