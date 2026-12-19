"""Classify captured secrets as LLM provider keys (Rotator pool input)."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

_KEY_FRAGMENTS: tuple[tuple[str, str], ...] = (
    ("FEATHERLESS", "featherless"),
    ("OPENROUTER", "openrouter"),
    ("CEREBRAS", "cerebras"),
    ("GROQ", "groq"),
    ("GEMINI", "gemini"),
    ("GOOGLE_AI", "gemini"),
    ("GOOGLE_GENAI", "gemini"),
    ("AGENT_PLATFORM", "gemini"),
    ("OPENAI", "openai"),
    ("MISTRAL", "mistral"),
    ("NVIDIA", "nvidia"),
    ("DEEPSEEK", "deepseek"),
    ("DEEPINFRA", "deepinfra"),
    ("TOGETHER", "together"),
    ("VENICE", "venice"),
    ("GMIROUTER", "gmirouter"),
    ("ANTHROPIC", "anthropic"),
    ("MOONSHOT", "moonshot"),
    ("ZLM", "zlm"),
    ("ZAI", "zai"),
    ("GLM", "zlm"),
    # Order matters: LOCAL_LLM before POWERCORE_LLM_API (hcnsec).
    ("LOCAL_LLM", "local"),
    ("HCNSEC", "hcnsec"),
    ("POWERCORE_LLM_API", "hcnsec"),
    ("ORCAROUTER", "orcarouter"),
    ("PARASAIL", "parasail"),
    ("EXPERIENTIAL", "experiential"),
    ("NANOGPT", "nanogpt"),
    ("NANO_GPT", "nanogpt"),
    ("SILKCOMPUTE", "silkcompute"),
    ("SILK_COMPUTE", "silkcompute"),
    ("SILK_API", "silkcompute"),
    ("MOONMATH", "moonmath"),
    ("ZRO_API", "moonmath"),
    ("QWEN", "qwen"),
    ("XIAOMI_MIMO", "xiaomi_mimo"),
    ("MIMO_API", "xiaomi_mimo"),
    ("BITDEER", "bitdeer"),
    ("APINEX", "apinex"),
    ("BEATAPI", "beatapi"),
    ("AGENTROUTER", "agentrouter"),
    ("VYCEAI", "vyceai"),
    ("CGICLOUD", "cgicloud"),
    ("METAMUSE", "metamuse"),
    # Free-tier / aggregator vendors (OmniRoute FREE_TIERS checklist — OpenAI-compat preferred).
    ("CLOUDFLARE", "cloudflare"),
    ("WORKERS_AI", "cloudflare"),
    ("CF_AI", "cloudflare"),
    ("POLLINATIONS", "pollinations"),
    ("KILO", "kilo"),
    ("KILOCODE", "kilo"),
    ("LLM7", "llm7"),
    ("NARA", "nara"),
    ("ARCEE", "arcee"),
    ("SIICONFLOW", "siliconflow"),  # typo-guard uncommon
    ("SILICONFLOW", "siliconflow"),
    ("GITHUB_MODELS", "github"),
    ("GITHUB_TOKEN", "github"),  # only with models endpoint / llm tag in practice
    ("HF_", "huggingface"),
    ("HUGGINGFACE", "huggingface"),
    ("HUGGING_FACE", "huggingface"),
    ("FIREWORKS", "fireworks"),
    ("PERPLEXITY", "perplexity"),
    ("PPLX", "perplexity"),
    ("ZHIPU", "zlm"),
    ("BIGMODEL", "zlm"),
    ("OLLAMA", "ollama"),
    ("FREEMODEL", "freemodel"),
    ("DIGITALOCEAN", "digitalocean"),
    ("DO_AI", "digitalocean"),
    ("DOAI", "digitalocean"),
    ("VERCEL", "vercel"),
    ("AI_GATEWAY", "vercel"),
)

_HOST_FRAGMENTS: tuple[tuple[str, str], ...] = (
    ("featherless.ai", "featherless"),
    ("openrouter.ai", "openrouter"),
    ("cerebras.ai", "cerebras"),
    ("groq.com", "groq"),
    ("generativelanguage.googleapis.com", "gemini"),
    ("aistudio.google.com", "gemini"),
    ("ai.google.dev", "gemini"),
    ("agentplatform.googleapis.com", "gemini"),
    ("aiplatform.googleapis.com", "gemini"),
    ("console.cloud.google.com", "gemini"),
    ("api.openai.com", "openai"),
    ("platform.openai.com", "openai"),
    ("mistral.ai", "mistral"),
    ("integrate.api.nvidia.com", "nvidia"),
    ("api.deepseek.com", "deepseek"),
    ("api.deepinfra.com", "deepinfra"),
    ("deepinfra.com", "deepinfra"),
    ("api.together.xyz", "together"),
    ("together.xyz", "together"),
    ("venice.ai", "venice"),
    ("anthropic.com", "anthropic"),
    ("api.moonshot.ai", "moonshot"),
    ("moonshot.cn", "moonshot"),
    ("hcnsec.cn", "hcnsec"),
    ("orcarouter.ai", "orcarouter"),
    ("experientiallabs.ai", "experiential"),
    ("platform.experientiallabs.ai", "experiential"),
    ("nano-gpt.com", "nanogpt"),
    ("api.nano-gpt.com", "nanogpt"),
    ("api.silkcompute.com", "silkcompute"),
    ("silkcompute.com", "silkcompute"),
    ("zro.moonmath.ai", "moonmath"),
    ("moonmath.ai", "moonmath"),
    ("parasail.io", "parasail"),
    ("dashscope.aliyuncs.com", "qwen"),
    ("127.0.0.1", "local"),
    ("localhost", "local"),
    ("api.cloudflare.com", "cloudflare"),
    ("workers.ai", "cloudflare"),
    ("pollinations.ai", "pollinations"),
    ("api.kilo.ai", "kilo"),
    ("kilocode.ai", "kilo"),
    ("api.llm7.io", "llm7"),
    ("llm7.io", "llm7"),
    ("api.beatapi.io", "beatapi"),
    ("beatapi.io", "beatapi"),
    ("api.nara.ai", "nara"),
    ("arcee.ai", "arcee"),
    ("api.siliconflow.cn", "siliconflow"),
    ("siliconflow.cn", "siliconflow"),
    ("models.github.ai", "github"),
    ("api-inference.huggingface.co", "huggingface"),
    ("router.huggingface.co", "huggingface"),
    ("api.fireworks.ai", "fireworks"),
    ("api.perplexity.ai", "perplexity"),
    ("open.bigmodel.cn", "zlm"),
    ("ollama.com", "ollama"),
    ("freemodel.dev", "freemodel"),
    ("api.freemodel.dev", "freemodel"),
    ("digitalocean.com", "digitalocean"),
    ("do-ai.run", "digitalocean"),
    ("inference.do-ai.run", "digitalocean"),
    ("vercel.com", "vercel"),
    ("vercel.sh", "vercel"),
    ("ai-gateway.vercel.sh", "vercel"),
)

_VALUE_PREFIXES: tuple[tuple[str, str], ...] = (
    (r"^sk-or-", "openrouter"),
    (r"^csk-", "cerebras"),
    (r"^gsk_", "groq"),
    (r"^AIza", "gemini"),
    # Google AI Studio / Gemini API keys (2026+ prefix; classic was AIza…).
    (r"^AQ\.", "gemini"),
    (r"^nvapi-", "nvidia"),
    (r"^sk-ant-", "anthropic"),
    (r"^pplx-", "perplexity"),
    (r"^fw_", "fireworks"),
    (r"^hf_", "huggingface"),
    (r"^fe_oa_", "freemodel"),
    (r"^doo_v1_", "digitalocean"),
    (r"^do_oa_", "digitalocean"),
    (r"^vck_", "vercel"),
)

_EXCLUDE_KEY_FRAGMENTS: tuple[str, ...] = (
    "BOT_TOKEN",
    "WEBHOOK",
    "R2_",
    "PASSWORD",
)

# Hard vault-only — never is_llm even when a bogus /v1 endpoint rides along.
_VAULT_ONLY_KEY_FRAGMENTS: tuple[str, ...] = (
    "SENDGRID",
    "RESEND",
    "MAILGUN",
    "POSTMARK",
    "TWILIO",
    "STRIPE",
)


def _hint_from_key(key_name: str) -> str | None:
    upper = (key_name or "").upper()
    for fragment, hint in _KEY_FRAGMENTS:
        if fragment in upper:
            return hint
    return None


def _hint_from_endpoint(endpoint: str | None) -> str | None:
    raw = (endpoint or "").strip()
    if not raw:
        return None
    try:
        host = (urlparse(raw).netloc or raw).lower()
    except Exception:
        host = raw.lower()
    for fragment, hint in _HOST_FRAGMENTS:
        if fragment in host or fragment in raw.lower():
            return hint
    return None


def _hint_from_value(value: str | None) -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    for pattern, hint in _VALUE_PREFIXES:
        if re.match(pattern, text, re.I):
            return hint
    return None


def _key_excluded(key_name: str) -> bool:
    upper = (key_name or "").upper()
    return any(frag in upper for frag in _EXCLUDE_KEY_FRAGMENTS)


def _key_vault_only(key_name: str) -> bool:
    upper = (key_name or "").upper()
    return any(frag in upper for frag in _VAULT_ONLY_KEY_FRAGMENTS)


def classify_secret(
    *,
    key_name: str,
    endpoint: str | None,
    value: str | None = None,
) -> dict[str, Any]:
    endpoint_hint = _hint_from_endpoint(endpoint)
    key_hint = _hint_from_key(key_name)
    value_hint = _hint_from_value(value)

    if _key_vault_only(key_name):
        return {"is_llm": False, "provider_hint": None, "tags": []}

    if _key_excluded(key_name) and not endpoint_hint:
        return {"is_llm": False, "provider_hint": None, "tags": []}

    provider_hint = endpoint_hint or key_hint or value_hint
    if not provider_hint:
        return {"is_llm": False, "provider_hint": None, "tags": []}

    tags = ["llm"]
    return {"is_llm": True, "provider_hint": provider_hint, "tags": tags}
