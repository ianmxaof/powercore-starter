"""Operator-facing Vincent / Hub error playbook.

Maps rotator failure classes (+ failover_log) to plain titles, one-line why,
and short next actions — so chat never dumps only ``skill_failed`` / raw HTTP.
"""
from __future__ import annotations

import re
from typing import Any

# Keep ids stable — Hub JS mirrors the same set for offline formatting.
PLAYBOOK_IDS = (
    "rate_limit",
    "no_credit",
    "auth",
    "model_not_found",
    "timeout",
    "server",
    "empty",
    "cooldown",
    "max_hops",
    "fallback_off",
    "rotator_locked",
    "image_too_large",
    "no_provider",
    "other",
)

_PROVIDER_RE = re.compile(
    r"\b(featherless|openrouter|groq|cerebras|mistral|venice|"
    r"experiential|moonmath|deepseek|gemini|local|orcarouter|nvidia|together)\b",
    re.I,
)


def _blob(error: str | None, failover_log: list[str] | None) -> str:
    parts = [str(error or "")]
    for line in failover_log or []:
        if isinstance(line, str) and line.strip():
            parts.append(line)
    return "\n".join(parts).lower()


def _provider_from_blob(blob: str) -> str | None:
    m = _PROVIDER_RE.search(blob)
    return m.group(1).lower() if m else None


def classify_playbook(
    *,
    error: str | None = None,
    failover_log: list[str] | None = None,
) -> str:
    """Pick one playbook id from error + failover_log (most specific wins)."""
    err = str(error or "").strip()
    err_l = err.lower()
    blob = _blob(error, failover_log)

    if err_l in ("rotator_locked", "rotator required") or "rotator_locked" in blob:
        return "rotator_locked"
    if "image_too_large" in blob or "image too large" in blob:
        return "image_too_large"
    if "fallback_to_auto is off" in blob or (
        "fixed hop" in blob and "fallback" in blob and "off" in blob
    ):
        return "fallback_off"
    if "max_auto_hops" in blob:
        return "max_hops"
    if "skipped (cooldown)" in blob and (
        "no hops" in blob or "exhausted" in blob or "all" in err_l or not err
    ):
        # Prefer cooldown when the walk mostly cooled out
        cool_n = sum(1 for line in (failover_log or []) if "skipped (cooldown)" in str(line).lower())
        fail_n = sum(1 for line in (failover_log or []) if "failed:" in str(line).lower())
        if cool_n >= max(1, fail_n):
            return "cooldown"
    if "rate_limit" in blob or re.search(r"\b429\b", blob):
        return "rate_limit"
    if "no_credit" in blob or re.search(r"\b402\b", blob) or "billing" in blob or "quota" in blob:
        return "no_credit"
    if "model_not_found" in blob or re.search(r"\b404\b", blob) or "not found" in blob:
        return "model_not_found"
    if re.search(r"\b401\b|\b403\b|auth|unauthorized|forbidden|invalid.?api.?key", blob):
        if "no_credit" not in blob and "quota" not in blob:
            return "auth"
    if "timeout" in blob or "timed out" in blob:
        return "timeout"
    if re.search(r"\b5\d\d\b|server error|connect|connection refused|dns", blob):
        return "server"
    if "empty content" in blob or err_l == "empty response":
        return "empty"
    if "fixed_provider" in blob or "no matching hop" in blob or "no key" in blob:
        return "no_provider"
    if "skipped (cooldown)" in blob:
        return "cooldown"
    return "other"


def playbook_for(
    *,
    error: str | None = None,
    failover_log: list[str] | None = None,
    provider: str | None = None,
) -> dict[str, Any]:
    """Return ``{id, title, message, actions, provider}`` for Hub / tray."""
    pid = classify_playbook(error=error, failover_log=failover_log)
    blob = _blob(error, failover_log)
    prov = (provider or _provider_from_blob(blob) or "").strip().lower() or None
    who = prov or "that provider"

    catalog: dict[str, dict[str, Any]] = {
        "rate_limit": {
            "title": "Rate limited",
            "message": (
                f"{who.capitalize()} asked you to slow down (HTTP 429). "
                "Vincent may retry once, then cool that hop for about 2 minutes."
            ),
            "actions": [
                "Wait ~2 minutes, then send again",
                "Switch Hub/Vincent route to Auto so another key can answer",
                "Or pin a different provider in Vault → Models",
            ],
        },
        "no_credit": {
            "title": "No credit / plan exhausted",
            "message": f"{who.capitalize()} refused the call (quota, billing, or plan limit).",
            "actions": [
                "Check that provider’s dashboard for balance or plan status",
                "Switch to Auto or pin another keyed provider",
                "Update or replace the API key in Vault → Secrets if it expired",
            ],
        },
        "auth": {
            "title": "API key rejected",
            "message": f"{who.capitalize()} returned an auth error (bad or missing key).",
            "actions": [
                "Open Vault → Secrets and confirm the key for that provider",
                "Re-paste the key if it was rotated",
                "Use Auto until the key is fixed",
            ],
        },
        "model_not_found": {
            "title": "Model not found",
            "message": (
                f"{who.capitalize()} does not serve that model id (404/422), "
                "or the sticky model name is stale."
            ),
            "actions": [
                "In Vault → Models, Refresh, then pin a model that still lists",
                "Star the model you want, then Activate / set fixed route",
                "Avoid Hub’s provider-only dropdown alone — it may keep an old default id",
            ],
        },
        "timeout": {
            "title": "Timed out",
            "message": f"No timely reply from {who}. Network or a slow model.",
            "actions": [
                "Try again once",
                "Switch to Auto or a faster provider (e.g. groq)",
                "If it keeps happening, check VPN / local offline blockers",
            ],
        },
        "server": {
            "title": "Provider or network error",
            "message": f"{who.capitalize()} or the path to it failed (5xx / connection).",
            "actions": [
                "Retry in a minute",
                "Switch to Auto so another hop can try",
                "Confirm Vault daemon is online (tray status)",
            ],
        },
        "empty": {
            "title": "Empty reply",
            "message": f"{who.capitalize()} returned no text.",
            "actions": [
                "Send again with a shorter prompt",
                "Try another model on that provider",
                "Switch to Auto",
            ],
        },
        "cooldown": {
            "title": "Hops cooling down",
            "message": (
                "Recent failures put one or more providers on a short cooldown "
                "(rate limit ~2 min; auth/credit much longer)."
            ),
            "actions": [
                "Wait for the cooldown, then retry",
                "Use a provider that is not cooling (pin it in Models)",
                "In Models, after fixing a key, Refresh — cooldowns clear on success",
            ],
        },
        "max_hops": {
            "title": "Auto hop budget used up",
            "message": "Vincent tried several providers and stopped at max_auto_hops.",
            "actions": [
                "Pin a known-good provider/model and stay Fixed for a bit",
                "Raise max_auto_hops in Rotator prefs only if you mean to",
                "Fix or un-exclude keys that keep failing in the log",
            ],
        },
        "fallback_off": {
            "title": "Fixed route failed (no Auto fallback)",
            "message": (
                "The pinned provider/model failed, and “fall back to Auto” is off — "
                "so Vincent stopped instead of trying other keys."
            ),
            "actions": [
                "Turn on Fall back to Auto if fixed fails (Vincent settings / prefs)",
                "Or fix the pinned model id in Vault → Models",
                "Or switch the Hub dropdown to Auto for this chat",
            ],
        },
        "rotator_locked": {
            "title": "Rotator required",
            "message": "Auto failover and the Models pool need the Rotator module.",
            "actions": [
                "Open the Rotator product page from the upsell link",
                "Or use a single fixed provider key on free Vincent",
                "Dev machines can set POWERCORE_ENTITLEMENT_DEV=1",
            ],
        },
        "image_too_large": {
            "title": "Image too large",
            "message": "The attached screenshot/image exceeds the size budget for this hop.",
            "actions": [
                "Attach a smaller crop or lower-resolution image",
                "Or ask with OCR/text only (no vision)",
            ],
        },
        "no_provider": {
            "title": "No usable LLM hop",
            "message": "No keyed OpenAI-compatible provider matched the route.",
            "actions": [
                "Add or unlock an LLM API key in Vault → Secrets",
                "Refresh Models so the pool sees the key",
                "Pick Auto or a provider that shows has_key in Hub",
            ],
        },
        "other": {
            "title": "Couldn’t complete the ask",
            "message": (
                str(error).strip()[:240]
                if (error and str(error).strip())
                else "Vincent hit an error without a specific class."
            ),
            "actions": [
                "Read the detail lines below (if any)",
                "Switch to Auto and retry",
                "If it repeats, copy the error into a Cursor thread",
            ],
        },
    }

    row = dict(catalog.get(pid) or catalog["other"])
    actions = [str(a) for a in (row.get("actions") or []) if str(a).strip()]
    return {
        "id": pid,
        "title": str(row.get("title") or "Error"),
        "message": str(row.get("message") or ""),
        "actions": actions,
        "provider": prov,
    }


def format_playbook_text(playbook: dict[str, Any] | None, *, include_actions: bool = True) -> str:
    """Plain multiline string for tray transcript / Hub error bubble."""
    if not isinstance(playbook, dict) or not playbook.get("title"):
        return ""
    lines = [str(playbook.get("title") or "").strip()]
    msg = str(playbook.get("message") or "").strip()
    if msg:
        lines.append("")
        lines.append(msg)
    if include_actions:
        acts = [str(a).strip() for a in (playbook.get("actions") or []) if str(a).strip()]
        if acts:
            lines.append("")
            lines.append("What to do:")
            for a in acts[:5]:
                lines.append(f"• {a}")
    return "\n".join(lines).strip()


def attach_playbook(
    result: dict[str, Any],
    *,
    error: str | None = None,
    failover_log: list[str] | None = None,
) -> dict[str, Any]:
    """Mutate-copy a failed ask result with ``playbook`` + ``hint`` fields."""
    out = dict(result)
    err = error if error is not None else out.get("error")
    log = failover_log if failover_log is not None else out.get("failover_log")
    log_list = list(log) if isinstance(log, list) else []
    pb = playbook_for(error=str(err) if err is not None else None, failover_log=log_list)
    out["playbook"] = pb
    out["hint"] = format_playbook_text(pb)
    return out
