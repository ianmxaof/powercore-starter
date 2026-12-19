"""Model row activation (OK / X)."""

from __future__ import annotations

from typing import Any

_NON_CHAT_MODEL_HINTS = (
    "prompt-guard",
    "promptguard",
    "safeguard",
    "-guard-",
    "whisper",
    "orpheus",
    "tts",
    "text-to-speech",
    "speech-to-text",
    "asr",
    "embed",
    "rerank",
    "moderation",
)


def _looks_non_chat(model_id: str) -> bool:
    mid = model_id.lower()
    return any(hint in mid for hint in _NON_CHAT_MODEL_HINTS)


def model_activation_state(row: dict[str, Any]) -> dict[str, Any]:
    """Whether the operator may pin this row as sticky (Activate).

    Green-tier (activatable): provider /models succeeded, not exhausted, catalog
    row fresh, usage not explicitly zero, and model looks chat-capable."""
    reasons: list[str] = []
    if row.get("exhausted"):
        reasons.append("provider exhausted")
    if row.get("stale"):
        reasons.append("stale catalog row")
    usage = row.get("usage_remaining")
    if usage is not None and usage <= 0:
        reasons.append("no usage left")
    endpoint_ok = row.get("models_endpoint_ok")
    if endpoint_ok == 0:
        reasons.append("provider /models failed")
    if _looks_non_chat(str(row.get("model_id") or "")):
        reasons.append("non-chat model")

    activatable = endpoint_ok == 1 and not reasons
    if activatable:
        status = "ok"
    elif reasons or endpoint_ok == 0:
        status = "bad"
    else:
        status = "unknown"
    return {
        "activatable": activatable,
        "activation_status": status,
        "activation_reason": "; ".join(reasons)
        or ("ready" if activatable else "refresh provider first"),
    }
