"""Free Vincent Single — BYOK one provider/model, no Rotator ownership required."""

from __future__ import annotations

from typing import Any

from vault.rotator.ask import (
    _OPENAI_COMPAT_PROVIDERS,
    _is_openai_compat,
    ask as rotator_ask,
)
from vault.rotator.pool import list_llm_hops

# Sensible defaults when the user has not picked a model yet (OpenAI-compatible only).
DEFAULT_MODELS: dict[str, str] = {
    "openrouter": "openai/gpt-4o-mini",
    "openai": "gpt-4o-mini",
    "groq": "llama-3.3-70b-versatile",
    "cerebras": "llama3.1-8b",
    "mistral": "mistral-small-latest",
    "deepseek": "deepseek-chat",
    "deepinfra": "meta-llama/Meta-Llama-3.1-8B-Instruct",
    "together": "meta-llama/Meta-Llama-3.1-8B-Instruct-Turbo",
    "featherless": "featherless-ai/Qwen2.5-7B-Instruct",
    "nvidia": "meta/llama-3.1-8b-instruct",
    "venice": "llama-3.3-70b",
    "moonshot": "moonshot-v1-8k",
    "gmirouter": "meta-llama/Meta-Llama-3.1-8B-Instruct",
    "zlm": "glm-4-flash",
    "zai": "glm-4-flash",
    "gemini": "gemini-3.8-flash",
    "hcnsec": "step-3.5-flash",
    "local": "local-model",
    "orcarouter": "openai/gpt-4o-mini",
    "parasail": "meta-llama/Meta-Llama-3.1-8B-Instruct",
    "qwen": "qwen-plus",
    "xiaomi_mimo": "mimo",
    "bitdeer": "default",
    "apinex": "free/qwen-3.8-max",
    "agentrouter": "default",
    "vyceai": "default",
    "cgicloud": "default",
    "metamuse": "default",
}

ROTATOR_UPSELL_URL = "https://powercore.app/products/"


def default_model_for(provider: str | None) -> str | None:
    key = (provider or "").strip().lower()
    if not key:
        return None
    return DEFAULT_MODELS.get(key)


def list_providers() -> list[dict[str, Any]]:
    """OpenAI-compatible Vault LLM hops with a stored key (metadata only)."""
    rows: list[dict[str, Any]] = []
    for hop in list_llm_hops():
        prov = (hop.get("provider") or "").strip()
        if not prov or not _is_openai_compat(prov):
            continue
        if hop.get("has_key") is False:
            continue
        rows.append(
            {
                "provider": prov,
                "key_name": hop.get("key_name"),
                "endpoint": hop.get("endpoint"),
                "secret_id": hop.get("secret_id"),
                "has_key": True,
                "default_model": default_model_for(prov),
            }
        )
    rows.sort(key=lambda r: str(r.get("provider") or "").lower())
    return rows


def llm_key_count() -> int:
    """Count of OpenAI-compatible hops with keys (for the ≥2-key Auto hint)."""
    return len(list_providers())


def ask_single(
    messages: list[dict],
    *,
    provider: str,
    model_id: str | None = None,
    complete: Any = None,
) -> dict[str, Any]:
    """Fixed-route ask only; failover forced off. No entitlement required."""
    prov = (provider or "").strip()
    from vault.rotator.error_playbook import attach_playbook

    if not prov:
        return attach_playbook(
            {
                "ok": False,
                "content": "",
                "hop": None,
                "mode": "single",
                "failover_log": ["provider required"],
                "error": "provider required",
                "upsell": ROTATOR_UPSELL_URL,
            }
        )
    if not _is_openai_compat(prov):
        return attach_playbook(
            {
                "ok": False,
                "content": "",
                "hop": None,
                "mode": "single",
                "failover_log": [
                    f"provider {prov!r} is not OpenAI-compatible in free Vincent "
                    "(Anthropic/Gemini not yet supported)"
                ],
                "error": "provider_not_supported",
                "upsell": ROTATOR_UPSELL_URL,
            }
        )

    mid = (model_id or "").strip() or default_model_for(prov)
    if not mid:
        return attach_playbook(
            {
                "ok": False,
                "content": "",
                "hop": None,
                "mode": "single",
                "failover_log": ["model_id required (no default for this provider)"],
                "error": "model_id required",
                "upsell": ROTATOR_UPSELL_URL,
            }
        )

    result = rotator_ask(
        messages,
        route_override={
            "route_mode": "fixed",
            "provider": prov,
            "model_id": mid,
            "fallback_to_auto": False,
        },
        complete=complete,
    )
    out = dict(result)
    out["mode"] = "single"
    # Point at Auto when the fixed key fails for a reason another key would fix (429/quota/auth).
    if not out.get("ok"):
        out.setdefault("upsell", ROTATOR_UPSELL_URL)
        err = str(out.get("error") or "")
        log = " ".join(str(x) for x in (out.get("failover_log") or []))
        blob = f"{err} {log}".lower()
        if any(tok in blob for tok in ("429", "quota", "rate", "401", "403", "auth")):
            out["rotator_pitch"] = (
                f"{prov} failed. Switch Vincent to Auto to fail over to your next Vault key."
            )
    if llm_key_count() >= 2:
        out["rotator_nudge"] = (
            f"You have {llm_key_count()} LLM keys in Vault. Auto uses them all with failover."
        )
    return out


# Re-export for tests / docs
OPENAI_COMPAT_PROVIDERS = _OPENAI_COMPAT_PROVIDERS
