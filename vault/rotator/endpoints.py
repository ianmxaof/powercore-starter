"""Default OpenAI-compatible base URLs for Rotator hops (when secret has no endpoint)."""

from __future__ import annotations

# Provider hint → chat /models base (no trailing slash).
DEFAULT_ENDPOINTS: dict[str, str] = {
    "featherless": "https://api.featherless.ai/v1",
    "openrouter": "https://openrouter.ai/api/v1",
    "cerebras": "https://api.cerebras.ai/v1",
    "groq": "https://api.groq.com/openai/v1",
    "openai": "https://api.openai.com/v1",
    "mistral": "https://api.mistral.ai/v1",
    "nvidia": "https://integrate.api.nvidia.com/v1",
    "deepseek": "https://api.deepseek.com/v1",
    "deepinfra": "https://api.deepinfra.com/v1/openai",
    "together": "https://api.together.xyz/v1",
    "venice": "https://api.venice.ai/api/v1",
    "gmirouter": "https://console.gmicloud.ai/api/v1",
    "moonshot": "https://api.moonshot.ai/v1",
    "zlm": "https://open.bigmodel.cn/api/paas/v4",
    "zai": "https://api.z.ai/api/paas/v4",
    # Gemini/Anthropic need different clients — still expose a placeholder URL for docs;
    # OpenAI-shaped refresh may fail until native adapters land.
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai",
    "anthropic": "https://api.anthropic.com/v1",
    # Operator BYOK gateways / extras (OpenAI-compatible chat/completions).
    "hcnsec": "https://api.hcnsec.cn/v1",
    "local": "http://127.0.0.1:1234/v1",
    "orcarouter": "https://api.orcarouter.ai/v1",
    # Experiential Labs — OpenAI Chat Completions.
    "experiential": "https://api.experientiallabs.ai/v1",
    # NanoGPT — OpenAI-compatible chat/completions.
    "nanogpt": "https://nano-gpt.com/api/v1",
    # Silk Compute — OpenAI-compatible chat/completions.
    "silkcompute": "https://api.silkcompute.com/v1",
    # MoonMath Zro — OpenAI-compatible free-tier GLM / DeepSeek (POWERCORE_MOONMATH_API).
    "moonmath": "https://zro.moonmath.ai/v1",
    "parasail": "https://api.parasail.io/v1",
    "qwen": "https://dashscope.aliyuncs.com/compatible-mode/v1",
    "xiaomi_mimo": "https://api.xiaomimimo.com/v1",
    "bitdeer": "https://api.bitdeer.com/v1",
    "apinex": "https://api.apinex.bond/v1",
    # BeatAPI — SystemOne decide (jev-*-free); chat Auto hop out of scope this slice.
    "beatapi": "https://api.beatapi.io/v1",
    "agentrouter": "https://api.agentrouter.org/v1",
    "vyceai": "https://api.vyce.ai/v1",
    "cgicloud": "https://api.cgicloud.ai/v1",
    "metamuse": "https://api.metamuse.ai/v1",
    # Free-tier / aggregator defaults (OpenAI-compatible where documented).
    # cloudflare: no single default (needs account id) — set endpoint on the secret.
    "pollinations": "https://text.pollinations.ai/openai",
    "kilo": "https://api.kilo.ai/v1",
    "llm7": "https://api.llm7.io/v1",
    "nara": "https://api.nara.ai/v1",
    "arcee": "https://api.arcee.ai/v1",
    "siliconflow": "https://api.siliconflow.cn/v1",
    "github": "https://models.github.ai/inference",
    "huggingface": "https://router.huggingface.co/v1",
    "fireworks": "https://api.fireworks.ai/inference/v1",
    "perplexity": "https://api.perplexity.ai",
    "ollama": "https://ollama.com/v1",
    "freemodel": "https://api.freemodel.dev/v1",
    # DigitalOcean Gradient / Serverless Inference (OpenAI-compatible).
    "digitalocean": "https://inference.do-ai.run/v1",
    # Vercel AI Gateway (OpenAI-compatible chat/completions).
    "vercel": "https://ai-gateway.vercel.sh/v1",
}


def default_endpoint_for_provider(provider: str | None) -> str | None:
    """Return a known base URL for a provider hint, or None."""
    key = (provider or "").strip().lower()
    if not key:
        return None
    return DEFAULT_ENDPOINTS.get(key)


def resolve_hop_endpoint(*, provider: str | None, endpoint: str | None) -> str | None:
    """Prefer explicit secret endpoint; else default for provider."""
    explicit = (endpoint or "").strip().rstrip("/")
    if explicit:
        return explicit
    return default_endpoint_for_provider(provider)
