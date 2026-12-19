"""Vincent completion: fixed route, Auto sticky/failover, optional fallback."""

from __future__ import annotations

import json
import logging
import random
import time
from collections.abc import Callable, Iterator
from typing import Any

from vault import catalog, credman
from vault.rotator.compact import compact_messages
from vault.rotator.pool import list_llm_hops
from vault.rotator.route_hint import (
    DEFAULT_LONG_TOKENS,
    DEFAULT_SHORT_TOKENS,
    apply_route_hint,
    estimate_tokens,
    is_subtask_tagged,
    positive_int_or_default,
)
from vault.rotator.phase_route import (
    apply_phase_routing_with_sticky,
    normalize_phase,
)
from vault.rotator.instruction_set_route import (
    apply_instruction_set_routing,
    bump_stats,
    public_meta as instruction_set_public_meta,
    suggest_improvements as instruction_set_suggest,
)
from chat_contract.compose import compose_system_prompt as _contract_compose
from chat_contract.reply_sanitize import finalize_assistant_reply, strip_leading_role_labels

from vault.secret_redact import redact_secrets_in_text, sanitize_messages
from vault.rotator.vision import validate_message_images
from vault.rotator import health
from vault.rotator.error_playbook import attach_playbook
from vault.rotator.prefs import get_prefs, set_prefs
from vault.rotator.sticky import get_sticky

logger = logging.getLogger(__name__)

# Live default_complete supports OpenAI-compatible chat/completions only (v1).
# Gemini/Anthropic are Phase-B — skipped with a failover_log entry when live.
_OPENAI_COMPAT_PROVIDERS = frozenset(
    {
        "featherless",
        "openrouter",
        "groq",
        "cerebras",
        "openai",
        "mistral",
        "nvidia",
        "deepseek",
        "deepinfra",
        "together",
        "venice",
        "gmirouter",
        "moonshot",
        "zlm",
        "zai",
        "gemini",
        "hcnsec",
        "local",
        "orcarouter",
        "experiential",
        "nanogpt",
        "moonmath",
        "parasail",
        "qwen",
        "xiaomi_mimo",
        "bitdeer",
        "apinex",
        "agentrouter",
        "vyceai",
        "cgicloud",
        "metamuse",
        "cloudflare",
        "pollinations",
        "kilo",
        "llm7",
        "nara",
        "arcee",
        "siliconflow",
        "github",
        "huggingface",
        "fireworks",
        "perplexity",
        "ollama",
        "freemodel",
        "digitalocean",
        "vercel",
    }
)

CompleteFn = Callable[[str, str | None, str, list[dict], str], str]

_sleep = time.sleep  # patched in tests (the 429 backoff)
RATE_LIMIT_BACKOFF_SEC = (2.0, 5.0)
LEGACY_HOP_TIMEOUT_SEC = 60.0  # a fixed route keeps the old read timeout; only the auto walk is capped


def rotator_pool_context(*, max_hops: int = 40) -> str:
    """Live keyed hops for the system prompt (names/endpoints only — never secret bodies)."""
    try:
        hops = [h for h in list_llm_hops() if h.get("has_key")]
    except Exception:  # noqa: BLE001 - prompt enrichment must never break Ask
        return ""
    if not hops:
        return (
            "# Rotator pool (live)\n"
            "No keyed LLM hops in the Auto pool right now. "
            "Add an LLM API key in the Vault (or switch on a CLI subscription) before Auto can call providers."
        )
    lines = [
        "# Rotator pool (live)",
        "Keyed hops available to Auto / Fixed / sticky (no secret values):",
    ]
    for hop in hops[:max_hops]:
        prov = (hop.get("provider") or hop.get("key_name") or "?").strip()
        key_name = (hop.get("key_name") or "").strip()
        ep = (hop.get("endpoint") or "").strip() or "(no endpoint)"
        lines.append(f"- {prov}  key={key_name}  endpoint={ep}")
    if len(hops) > max_hops:
        lines.append(f"- ...and {len(hops) - max_hops} more")
    lines.append(
        "If the user asks to wire a provider that is already listed, tell them to pick it in Vincent "
        "settings - do not invent curl or {{vault:...}} placeholders."
    )
    return "\n".join(lines)



def compose_system_prompt(prefs: dict[str, Any] | None = None) -> str:
    """Built-in (or override) + optional custom instructions + live hop roster."""
    p = prefs if isinstance(prefs, dict) else get_prefs()
    base = _contract_compose(
        overlay="quick_ask",
        custom_instructions=p.get("custom_instructions"),
        system_prompt_override=p.get("system_prompt_override"),
    )
    parts = [base]
    ctx = rotator_pool_context()
    if ctx:
        parts.append(ctx)
    return "\n\n".join(parts)


def _system_for_ask(prefs: dict[str, Any], route_override: dict[str, Any] | None) -> str:
    """Prefer ``route_override['system']`` for one-shot surfaces; else Vincent compose."""
    if isinstance(route_override, dict):
        ov = route_override.get("system")
        if isinstance(ov, str) and ov.strip():
            return ov.strip()
    return compose_system_prompt(prefs)


def _last_user_text(messages: list) -> str:
    for msg in reversed(messages or []):
        if not isinstance(msg, dict) or msg.get("role") != "user":
            continue
        content = msg.get("content")
        if isinstance(content, str) and content.strip():
            return content
    return ""



def _resolve_api_key(hop: dict[str, Any]) -> str:
    """Resolve secret body for a hop — never log or return via ask() payload."""
    key_name = (hop.get("key_name") or "").strip()
    if not key_name:
        return ""
    project = (hop.get("project") or "default").strip() or "default"
    secret_id = hop.get("secret_id")
    if secret_id:
        try:
            meta = catalog.get_by_id(str(secret_id))
            if meta:
                project = (meta.get("project") or project).strip() or "default"
                key_name = (meta.get("key_name") or key_name).strip() or key_name
        except Exception:
            pass
    try:
        body = credman.get_secret(project, key_name)
        return body or ""
    except Exception:
        return ""


def _provider_id(hop: dict[str, Any] | None) -> str:
    if not hop:
        return ""
    return (hop.get("provider") or "").strip()


def _is_openai_compat(provider: str) -> bool:
    return (provider or "").strip().lower() in _OPENAI_COMPAT_PROVIDERS


def default_complete(
    provider: str,
    model_id: str | None,
    api_key: str,
    messages: list[dict],
    system: str,
    *,
    endpoint: str | None = None,
    timeout: float = 60.0,
    connect_timeout: float | None = None,
    max_tokens: int | None = None,
) -> str:
    """Live OpenAI-compatible chat/completions. Unit tests must inject `complete` instead."""
    import httpx

    prov = (provider or "").strip().lower()
    if not _is_openai_compat(prov):
        raise RuntimeError(
            f"provider {provider!r} is not OpenAI-compatible in v1 "
            "(Gemini/Anthropic are Phase-B)"
        )
    base = (endpoint or "").rstrip("/")
    if not base:
        raise RuntimeError(f"no endpoint for provider {provider!r}")
    url = f"{base}/chat/completions"
    payload: dict[str, Any] = {
        "model": model_id or "",
        "messages": ([{"role": "system", "content": system}] if system else []) + list(messages or []),
    }
    if max_tokens:
        payload["max_tokens"] = int(max_tokens)
    headers = {
        "Authorization": f"Bearer {api_key or ''}",
        "Accept": "application/json",
        "Content-Type": "application/json",
    }
    limits = httpx.Timeout(timeout, connect=connect_timeout) if connect_timeout else timeout
    # Never log api_key / Authorization.
    with httpx.Client(timeout=limits) as client:
        resp = client.post(url, json=payload, headers=headers)
        resp.raise_for_status()
        data = resp.json()
    choices = data.get("choices") or []
    if not choices:
        raise RuntimeError("empty choices from chat/completions")
    msg = (choices[0] or {}).get("message") or {}
    content = msg.get("content")
    if content is None:
        raise RuntimeError("missing message.content")
    return str(content)


def default_complete_stream(
    provider: str,
    model_id: str | None,
    api_key: str,
    messages: list[dict],
    system: str,
    *,
    endpoint: str | None = None,
    timeout: float = 90.0,
    max_tokens: int | None = None,
) -> Iterator[str]:
    """Yield text deltas from OpenAI-compatible ``stream: true`` chat/completions."""
    import httpx

    prov = (provider or "").strip().lower()
    if not _is_openai_compat(prov):
        raise RuntimeError(
            f"provider {provider!r} is not OpenAI-compatible in v1 "
            "(Gemini/Anthropic are Phase-B)"
        )
    base = (endpoint or "").rstrip("/")
    if not base:
        raise RuntimeError(f"no endpoint for provider {provider!r}")
    url = f"{base}/chat/completions"
    payload: dict[str, Any] = {
        "model": model_id or "",
        "messages": [{"role": "system", "content": system}, *list(messages or [])],
        "stream": True,
    }
    if max_tokens:
        payload["max_tokens"] = int(max_tokens)
    headers = {
        "Authorization": f"Bearer {api_key or ''}",
        "Accept": "text/event-stream",
        "Content-Type": "application/json",
    }
    with httpx.Client(timeout=timeout) as client:
        with client.stream("POST", url, json=payload, headers=headers) as resp:
            resp.raise_for_status()
            for line in resp.iter_lines():
                if not line:
                    continue
                text = line.decode("utf-8") if isinstance(line, (bytes, bytearray)) else str(line)
                if not text.startswith("data:"):
                    continue
                data = text[5:].strip()
                if not data or data == "[DONE]":
                    if data == "[DONE]":
                        break
                    continue
                try:
                    obj = json.loads(data)
                except json.JSONDecodeError:
                    continue
                choices = obj.get("choices") or []
                if not choices:
                    continue
                delta = (choices[0] or {}).get("delta") or {}
                # DeepSeek-style reasoning_content: wrap so Vault's thinking
                # splitter attributes tokens to self-talk, not the answer body.
                reasoning = delta.get("reasoning_content") or delta.get("reasoning")
                if reasoning:
                    yield f"<think>{reasoning}</think>"
                chunk = delta.get("content")
                if chunk:
                    yield str(chunk)


def _merge_route(prefs: dict[str, Any], route_override: dict[str, Any] | None) -> dict[str, Any]:
    """Effective route from prefs + optional per-call override."""
    mode = prefs.get("route_mode") or "auto"
    provider = prefs.get("fixed_provider")
    model_id = prefs.get("fixed_model_id")
    fallback = bool(prefs.get("fallback_to_auto", True))

    if isinstance(route_override, dict):
        ov_mode = route_override.get("route_mode")
        if ov_mode in ("auto", "fixed"):
            mode = ov_mode
        if "provider" in route_override or "fixed_provider" in route_override:
            provider = route_override.get("provider", route_override.get("fixed_provider"))
        if "model_id" in route_override or "fixed_model_id" in route_override:
            model_id = route_override.get("model_id", route_override.get("fixed_model_id"))
        if "fallback_to_auto" in route_override:
            fallback = bool(route_override["fallback_to_auto"])

    if provider is not None:
        provider = str(provider).strip() or None
    if model_id is not None:
        model_id = str(model_id).strip() or None

    return {
        "route_mode": mode,
        "fixed_provider": provider,
        "fixed_model_id": model_id,
        "fallback_to_auto": fallback,
    }


def _compact_for_call(
    messages: list[dict] | None,
    prefs: dict[str, Any],
    failover_log: list[str],
) -> list[dict]:
    """Compact once per call so every failover hop sees the same messages."""
    original = list(messages or [])
    msgs = compact_messages(
        original,
        max_turns=prefs.get("max_history_turns"),
        max_chars=prefs.get("max_history_chars"),
    )
    if len(msgs) < len(original):
        failover_log.append(f"compacted history {len(original)} -> {len(msgs)} messages")
    return msgs


def _hops_with_key(hops: list[dict[str, Any]], failover_log: list[str]) -> list[dict[str, Any]]:
    keyed: list[dict[str, Any]] = []
    for hop in hops:
        if hop.get("has_key") is False:
            prov = _provider_id(hop) or hop.get("key_name") or "?"
            failover_log.append(f"skip {prov}: has_key False")
            continue
        if not hop.get("has_key", True):
            prov = _provider_id(hop) or "?"
            failover_log.append(f"skip {prov}: no key")
            continue
        keyed.append(hop)
    return keyed


def _find_provider_hop(hops: list[dict[str, Any]], provider: str) -> dict[str, Any] | None:
    want = (provider or "").strip().lower()
    for hop in hops:
        if _provider_id(hop).lower() == want:
            return hop
    return None


def _auto_pool(
    hops: list[dict[str, Any]],
    sticky: dict[str, Any] | None,
    prefs: dict[str, Any],
    failover_log: list[str],
) -> list[dict[str, Any]]:
    """The hops auto may walk: ``auto_exclude_providers`` are left out. An explicit pin still gets through: the
    Models-tab sticky provider stays; fixed routes and lane-expert pins never come through here."""
    banned = health.auto_excluded_providers(prefs)
    if not banned:
        return hops
    keep_sticky = ((sticky or {}).get("provider") or "").strip().lower()
    pool: list[dict[str, Any]] = []
    for hop in hops:
        prov = _provider_id(hop)
        if prov.lower() in banned and prov.lower() != keep_sticky:
            failover_log.append(f"skip {prov}: excluded from auto")
            continue
        pool.append(hop)
    return pool


def _auto_ordered_hops(
    hops: list[dict[str, Any]],
    sticky: dict[str, Any] | None,
) -> list[tuple[dict[str, Any], str | None]]:
    """Return (hop, model_id) pairs: sticky first, then remaining keyed hops."""
    ordered: list[tuple[dict[str, Any], str | None]] = []
    seen: set[str] = set()

    if sticky:
        sp = (sticky.get("provider") or "").strip()
        if sp:
            hop = _find_provider_hop(hops, sp)
            if hop is not None:
                mid = sticky.get("model_id")
                if mid is not None:
                    mid = str(mid).strip() or None
                ordered.append((hop, mid))
                seen.add(sp.lower())

    for hop in hops:
        p = _provider_id(hop)
        if not p or p.lower() in seen:
            continue
        ordered.append((hop, None))
        seen.add(p.lower())
    return ordered


def _hinted_auto_hops(
    hops: list[dict[str, Any]],
    sticky: dict[str, Any] | None,
    msgs: list[dict],
    system: str,
    prefs: dict[str, Any],
    failover_log: list[str],
    route_override: dict[str, Any] | None = None,
) -> list[tuple[dict[str, Any], str | None]]:
    """Auto order (sticky first) + optional subtask / prompt-size hint on the non-sticky tail."""
    ordered = _auto_ordered_hops(hops, sticky)
    sticky_provider = (sticky or {}).get("provider")
    short_tokens = positive_int_or_default(
        prefs.get("route_hint_short_tokens"), DEFAULT_SHORT_TOKENS
    )
    long_tokens = positive_int_or_default(
        prefs.get("route_hint_long_tokens"), DEFAULT_LONG_TOKENS
    )
    # Explicit [subtask] / route_override.subtask → local-first (independent of route_hint).
    if prefs.get("subtask_route", True) and is_subtask_tagged(msgs, route_override):
        ordered, _ = apply_route_hint(
            ordered,
            sticky_provider=sticky_provider,
            est_tokens=0,
            short_tokens=short_tokens,
            long_tokens=long_tokens,
        )
        failover_log.append("subtask_route: local first")
        return ordered
    if not prefs.get("route_hint", True):
        return ordered
    ordered, note = apply_route_hint(
        ordered,
        sticky_provider=sticky_provider,
        est_tokens=estimate_tokens(msgs, system),
        short_tokens=short_tokens,
        long_tokens=long_tokens,
    )
    if note:
        failover_log.append(note)
    return ordered


def _hop_timeouts(prefs: dict[str, Any] | None, *, auto: bool) -> tuple[float, float | None]:
    """(read timeout, connect timeout). The auto walk is capped (default 20 s / 5 s) so one dead
    provider costs seconds; a fixed route is the operator's explicit choice and keeps 60 s."""
    if not auto or not prefs:
        return LEGACY_HOP_TIMEOUT_SEC, None
    return float(prefs.get("hop_timeout_s") or 20.0), float(prefs.get("hop_connect_timeout_s") or 5.0)


def _record(prefs: dict[str, Any] | None, provider: str, model_id: str | None, **kw: Any) -> None:
    if prefs is None or prefs.get("health_ranking", True):
        health.record_outcome(provider, model_id, **kw)


def _route_max_tokens(route_override: dict[str, Any] | None) -> int | None:
    """Caller cap from ``route_override.max_tokens`` (OpenAI shim); no default here."""
    if not isinstance(route_override, dict):
        return None
    raw = route_override.get("max_tokens")
    if raw is None or isinstance(raw, bool):
        return None
    try:
        val = int(raw)
    except (TypeError, ValueError):
        return None
    return val if val > 0 else None


def _try_complete(
    *,
    hop: dict[str, Any],
    model_id: str | None,
    messages: list[dict],
    system: str,
    complete: CompleteFn | None,
    failover_log: list[str],
    prefs: dict[str, Any] | None = None,
    auto: bool = False,
    max_tokens: int | None = None,
) -> tuple[bool, str | None]:
    provider = _provider_id(hop)
    if not provider:
        failover_log.append("skip hop: missing provider")
        return False, None

    cli = hop.get("kind") == "cli"
    from vault.rotator import key_ring

    tried_refs: set[str] = set()
    eff_hop, ref_id = (hop, None) if cli else key_ring.select_hop_variant(hop)
    api_key = "" if cli else _resolve_api_key(eff_hop)
    if not api_key and not cli:
        failover_log.append(f"skip {provider}: empty api key")
        return False, None

    if complete is None and not cli and not _is_openai_compat(provider):
        failover_log.append(f"skip {provider}: not OpenAI-compatible in v1 (Phase-B)")
        return False, None

    p = prefs if prefs is not None else {}
    read_s, connect_s = _hop_timeouts(prefs, auto=auto)
    limit = health.concurrency_limit(provider, p) if prefs is not None else 0
    retry_429 = bool(p.get("rate_limit_retry", True)) and prefs is not None
    multi_key = not cli and key_ring.has_multiple_keys(hop)
    max_attempts = max(2, len(key_ring.hop_key_refs(hop))) if multi_key else 2
    rate_hits = 0
    for attempt in range(1, max_attempts + 1):
        if ref_id:
            tried_refs.add(ref_id)
        slot = health.GATE.acquire(provider, limit)
        t0 = time.monotonic()
        try:
            if complete is not None:
                content = complete(provider, model_id, api_key, messages, system)
            elif cli:  # the user's own Claude Code / Codex: one-shot, tools off, own (longer) timeout
                from vault.rotator import cli_agents

                content = cli_agents.complete(provider, model_id, messages, system)
            else:
                content = default_complete(
                    provider,
                    model_id,
                    api_key,
                    messages,
                    system,
                    endpoint=eff_hop.get("endpoint"),
                    timeout=read_s,
                    connect_timeout=connect_s,
                    max_tokens=max_tokens,
                )
        except Exception as e:
            cls = health.classify_error(e)
            # Do not include api_key in logs or failover text.
            failover_log.append(f"{provider} failed: {type(e).__name__}: {e}")
            logger.info("ask hop %s failed: %s (%s)", provider, type(e).__name__, cls)
            if cls in ("rate_limit", "no_credit", "auth") and multi_key:
                cooldown = 60.0 if cls == "rate_limit" else 300.0
                key_ring.mark_rate_limited(ref_id, cooldown_s=cooldown)
                next_hop, next_ref = key_ring.select_hop_variant(hop, exclude_ids=tried_refs)
                if next_ref is not None:
                    next_key = _resolve_api_key(next_hop)
                    if next_key:
                        if cls == "rate_limit":
                            rate_hits += 1
                        failover_log.append(f"{provider} {cls}: rotating to alternate key")
                        eff_hop, ref_id, api_key = next_hop, next_ref, next_key
                        if slot:
                            health.GATE.release(provider)
                            slot = False
                        continue
            if cls == "rate_limit":
                rate_hits += 1
                if retry_429 and attempt == 1:
                    delay = random.uniform(*RATE_LIMIT_BACKOFF_SEC)
                    failover_log.append(f"{provider} rate_limit (429): backing off {delay:.1f}s, retrying once")
                    if slot:
                        health.GATE.release(provider)
                        slot = False
                    _sleep(delay)
                    continue
                health.note_rate_limit(provider, base_limit=limit or 2, repeated=attempt >= 2)
            _record(prefs, provider, model_id, ok=False, error_class=cls, rate_limited=rate_hits)
            return False, None
        finally:
            if slot:
                health.GATE.release(provider)

        if content is None:
            failover_log.append(f"{provider} failed: empty content")
            _record(prefs, provider, model_id, ok=False, error_class="empty", rate_limited=rate_hits)
            return False, None
        if ref_id:
            key_ring.clear_cooldown(ref_id)
        _record(
            prefs, provider, model_id, ok=True,
            latency_ms=(time.monotonic() - t0) * 1000.0, rate_limited=rate_hits,
        )
        if prefs is not None and prefs.get("health_ranking", True):
            health.note_recovery(provider, base_limit=limit or 2)
        return True, str(content)
    return False, None


def _fail(
    *,
    mode: str,
    failover_log: list[str],
    error: str,
) -> dict[str, Any]:
    log = [redact_secrets_in_text(x) for x in failover_log]
    err = redact_secrets_in_text(error)
    out = attach_playbook(
        {
            "ok": False,
            "content": "",
            "hop": None,
            "mode": mode,
            "failover_log": log,
            "error": err,
        },
        error=err,
        failover_log=log,
    )
    return out


def _stream_fail(
    *,
    mode: str,
    failover_log: list[str],
    error: str,
    **extra: Any,
) -> dict[str, Any]:
    """Terminal stream error event with the same playbook Hub/tray expect."""
    body = _fail(mode=mode, failover_log=failover_log, error=error)
    body["type"] = "error"
    for k, v in extra.items():
        if v is not None:
            body[k] = v
    return body


def _persist_instruction_set_stats(prefs: dict[str, Any], meta: dict[str, Any] | None) -> None:
    """Disk bump only when a live apply landed (shadow stays log-only)."""
    if not isinstance(meta, dict) or not meta.get("applied"):
        return
    sid = str(meta.get("chosen_id") or "").strip()
    if not sid:
        return
    try:
        patch = bump_stats(prefs, sid, uses=1, applied=1)
        if patch:
            set_prefs(patch)
    except Exception:  # noqa: BLE001 — stats must never fail the ask
        logger.info("instruction_set stats bump failed", exc_info=True)


def _instruction_set_payload(
    prefs: dict[str, Any],
    meta: dict[str, Any] | None,
) -> dict[str, Any]:
    out: dict[str, Any] = {}
    pub = instruction_set_public_meta(meta)
    if pub:
        out["instruction_set"] = pub
    if prefs.get("instruction_set_suggest") is not False:
        sug = instruction_set_suggest(prefs, meta)
        if sug:
            out["instruction_set_suggest"] = sug
    return out


def _ok(
    *,
    content: str,
    provider: str,
    model_id: str | None,
    mode: str,
    failover_log: list[str],
    phase: str | None = None,
    route_meta: dict[str, Any] | None = None,
    auto_variant: str | None = None,
    spine: dict[str, Any] | None = None,
    prefs: dict[str, Any] | None = None,
    instruction_set_meta: dict[str, Any] | None = None,
    mcp_meta: dict[str, Any] | None = None,
    route_override: dict[str, Any] | None = None,
) -> dict[str, Any]:
    # Recover paste fences / strip planning when the hop left answer empty (PX-055).
    fin = finalize_assistant_reply(content or "")
    cleaned = redact_secrets_in_text(fin.answer if fin.answer else strip_leading_role_labels(content or ""))
    out: dict[str, Any] = {
        "ok": True,
        "content": cleaned,
        "hop": {"provider": provider, "model_id": model_id},
        "mode": mode,
        "failover_log": [redact_secrets_in_text(x) for x in failover_log],
    }
    if fin.had_thinking:
        out["thinking"] = redact_secrets_in_text(fin.thinking)
    if fin.recovered_from_thinking:
        out["recovered_from_thinking"] = True
    if fin.empty_notice:
        out["empty_answer_notice"] = True
    if phase:
        out["phase"] = phase
    if auto_variant is not None:
        out["auto_variant"] = auto_variant or "balanced"
    if spine:
        out["spine"] = spine
    if route_meta:
        out["route"] = dict(route_meta)
        # Convenience twin for shadow vs live combo
        if "combo_shadow" in route_meta or "health_order" in route_meta:
            out["route"]["combo"] = {
                "variant": route_meta.get("variant") or auto_variant or "balanced",
                "provider": provider,
                "model_id": model_id,
                "live": bool(route_meta.get("combo_live")),
                "top_terms": _top_terms_for(route_meta, provider, model_id),
            }
    if prefs is not None:
        _persist_instruction_set_stats(prefs, instruction_set_meta)
        out.update(_instruction_set_payload(prefs, instruction_set_meta))
    return out



def _top_terms_for(route_meta: dict[str, Any], provider: str, model_id: str | None) -> list:
    for row in route_meta.get("combo_shadow") or []:
        if row.get("provider") == provider and (row.get("model_id") or None) == (model_id or None):
            return list(row.get("top_terms") or [])
    return []


def _resolve_auto_variant(prefs: dict[str, Any], route_override: dict[str, Any] | None) -> str:
    from vault.rotator.auto_variant import parse_auto_variant

    raw = None
    if isinstance(route_override, dict):
        raw = route_override.get("auto_variant") or route_override.get("model")
    if raw is None:
        raw = prefs.get("auto_variant")
    return str(parse_auto_variant(raw).get("variant") or "")


def _resolve_phase(route_override: dict[str, Any] | None) -> str | None:
    if not isinstance(route_override, dict):
        return None
    return normalize_phase(route_override.get("phase"))


def _auto_walk_order(
    hops: list[dict[str, Any]],
    sticky: dict[str, Any] | None,
    msgs: list[dict],
    system: str,
    prefs: dict[str, Any],
    failover_log: list[str],
    *,
    phase: str | None,
    auto_variant: str = "",
    route_meta: dict[str, Any] | None = None,
    route_override: dict[str, Any] | None = None,
) -> list[tuple[dict[str, Any], str | None]]:
    """Hint → health rank → optional phase preference / decide promote."""
    ordered = _hinted_auto_hops(
        _auto_pool(hops, sticky, prefs, failover_log),
        sticky,
        msgs,
        system,
        prefs,
        failover_log,
        route_override=route_override,
    )
    ordered = _rank_auto(
        ordered,
        sticky,
        prefs,
        failover_log,
        auto_variant=auto_variant,
        route_meta=route_meta,
    )
    ordered = apply_phase_routing_with_sticky(
        ordered,
        phase=phase,
        prefs=prefs,
        messages=msgs,
        sticky_provider=(sticky or {}).get("provider"),
        failover_log=failover_log,
    )
    from vault.rotator.model_catalog import apply_task_lane_routing

    return apply_task_lane_routing(
        ordered,
        prefs=prefs,
        messages=msgs,
        sticky_provider=(sticky or {}).get("provider"),
        failover_log=failover_log,
        phase=phase,
    )





def ask(
    messages: list[dict],
    *,
    route_override: dict | None = None,
    complete: CompleteFn | None = None,
    exclude_image_models: bool = False,
) -> dict:
    """Run one Vincent turn.

    Returns ``{ok, content, hop: {provider, model_id}, mode, failover_log}`` (+ ``phase`` when set).
    On hard failure also includes ``error``. Never returns secret values.
    ``route_override.phase`` may be ``plan`` | ``grind`` | ``verify`` when prefs ``phase_routing`` is on.
    ``exclude_image_models`` is a Council text-hop fence, independent of Auto prefs.
    It blocks image-generation identifiers and unresolved provider-default routes.
    Inject ``complete(provider, model_id, api_key, messages, system) -> str`` in tests.
    ``route_override.system`` replaces the Vincent system prompt for one-shot surfaces
    (Threat Monitor Explain) so callers need not inject ``complete`` (which drops hop endpoints).
    """
    prefs = get_prefs()
    route = _merge_route(prefs, route_override)
    phase = _resolve_phase(route_override)
    mode = route["route_mode"]
    failover_log: list[str] = []
    instruction_set_meta: dict[str, Any] | None = None
    budget = validate_message_images(messages)
    if budget is not None:
        err = str(budget.get("error") or "image_too_large")
        out = attach_playbook(
            {
                "ok": False,
                "content": "",
                "hop": None,
                "mode": mode,
                "failover_log": [err],
                "error": err,
            },
            error=err,
            failover_log=[err],
        )
        # Vision module may already have a short hint — keep playbook.hint primary.
        if budget.get("hint") and not out.get("hint"):
            out["hint"] = str(budget.get("hint"))
        return out
    # Never forward raw secrets from Hub page_context / pasted keys into the model.
    if isinstance(route_override, dict) and route_override.get("page_context"):
        route_override = {
            **route_override,
            "page_context": redact_secrets_in_text(str(route_override.get("page_context") or "")),
        }
    msgs = _compact_for_call(sanitize_messages(messages), prefs, failover_log)
    # Sibling axis: instruction-set decide → compose (before hop walk / content_route).
    compose_prefs, instruction_set_meta = apply_instruction_set_routing(
        prefs, msgs, failover_log
    )
    system = _system_for_ask(compose_prefs, route_override)

    hops = _hops_with_key(list_llm_hops(), failover_log)

    if mode == "fixed":
        provider = route["fixed_provider"]
        model_id = route["fixed_model_id"]
        if not provider:
            err = (
                "fixed route requires a provider "
                "(set fixed_provider in prefs or pass route_override.provider)"
            )
            failover_log.append(err)
            return _fail(mode="fixed", failover_log=failover_log, error=err)

        hop = _find_provider_hop(hops, provider)
        if exclude_image_models and (not model_id or health._skip_auto_text_model(model_id)):
            failover_log.append(f"skip {provider}/{model_id}: excluded from Council text synthesis; choose a text model")
            ok_content, content = False, None
        elif hop is None:
            raw = list_llm_hops()
            raw_hop = _find_provider_hop(raw, provider)
            if raw_hop is not None and raw_hop.get("has_key") is False:
                failover_log.append(f"fixed {provider}: has_key False")
            else:
                failover_log.append(f"fixed {provider}: no matching hop in pool")
            ok_content = False
            content = None
        else:
            ok_content, content = _try_complete(
                hop=hop,
                model_id=model_id,
                messages=msgs,
                system=system,
                complete=complete,
                failover_log=failover_log,
                prefs=prefs,
                auto=False,
                max_tokens=_route_max_tokens(route_override),
            )
            if ok_content and content is not None:
                return _ok(
                    content=content,
                    provider=provider,
                    model_id=model_id,
                    mode="fixed",
                    failover_log=failover_log,
                    phase=phase,
                    prefs=compose_prefs,
                    instruction_set_meta=instruction_set_meta,
                    route_override=route_override,
                )

        if not route["fallback_to_auto"]:
            err = f"fixed hop {provider} failed and fallback_to_auto is off"
            failover_log.append(err)
            return _fail(mode="fixed", failover_log=failover_log, error=err)

        failover_log.append("fallback to auto after fixed failure")
        mode_for_auto = "auto"
    else:
        mode_for_auto = "auto"

    sticky = get_sticky()
    auto_variant = _resolve_auto_variant(prefs, route_override)
    route_meta: dict[str, Any] = {}
    ordered = _auto_walk_order(
        hops,
        sticky,
        msgs,
        system,
        prefs,
        failover_log,
        phase=phase,
        auto_variant=auto_variant,
        route_meta=route_meta,
        route_override=route_override if isinstance(route_override, dict) else None,
    )

    max_hops = int(prefs.get("max_auto_hops") or 0)
    tried = 0
    for hop, sticky_model in ordered:
        if max_hops and tried >= max_hops:
            failover_log.append(f"max_auto_hops ({max_hops}) reached")
            break
        provider = _provider_id(hop)
        model_id = sticky_model
        if exclude_image_models:
            if not model_id:
                model_id = health.best_model(provider, health.snapshot(), health._now(), skip_image=True)
            if not model_id or health._skip_auto_text_model(model_id):
                failover_log.append(f"skip {provider}/{model_id}: excluded from Council text synthesis; no explicit text route")
                continue
        elif health.skip_image_models(prefs) and model_id and health._skip_auto_text_model(model_id):
            alt = health.best_model(provider, health.snapshot(), health._now(), skip_image=True)
            failover_log.append(
                f"skip {provider}/{model_id}: image-gen/GUI-agent unsuitable for text chat"
                + (f"; retry {provider}/{alt}" if alt and alt != model_id else "")
            )
            if not alt or health._skip_auto_text_model(alt):
                continue
            model_id = alt
        tried += 1
        ok_content, content = _try_complete(
            hop=hop,
            model_id=model_id,
            messages=msgs,
            system=system,
            complete=complete,
            failover_log=failover_log,
            prefs=prefs,
            auto=True,
            max_tokens=_route_max_tokens(route_override),
        )
        if ok_content and content is not None:
            failover_log.append(
                f"chosen {provider}/{model_id or '-'} variant={auto_variant or 'balanced'}"
            )
            return _ok(
                content=content,
                provider=provider,
                model_id=model_id,
                mode=mode_for_auto,
                failover_log=failover_log,
                phase=phase,
                route_meta=route_meta or None,
                auto_variant=auto_variant,
                prefs=compose_prefs,
                instruction_set_meta=instruction_set_meta,
                route_override=route_override,
            )

    cooling_n = sum(1 for line in failover_log if line.startswith("skipped (cooldown)"))
    err = "all hops failed or none available"
    if cooling_n and not tried:
        err += f" ({cooling_n} provider(s) cooling down; use Test on the key in the Secrets tab to re-check)"
    failover_log.append(err)
    return _fail(
        mode=mode_for_auto if mode == "fixed" else mode,
        failover_log=failover_log,
        error=err,
    )


def _rank_auto(
    ordered: list[tuple[dict[str, Any], str | None]],
    sticky: dict[str, Any] | None,
    prefs: dict[str, Any],
    failover_log: list[str],
    *,
    auto_variant: str = "",
    route_meta: dict[str, Any] | None = None,
) -> list[tuple[dict[str, Any], str | None]]:
    """Health-rank the auto candidates (pref ``health_ranking``): healthy first, cooling ones skipped."""
    if not prefs.get("health_ranking", True):
        return ordered
    try:
        from vault.rotator.favorites import get_favorites

        favs = get_favorites()
    except Exception:  # noqa: BLE001 - favourites only tie-break the model choice
        favs = {}
    meta = route_meta if route_meta is not None else {}
    try:
        ranked, skipped = health.rank_candidates(
            ordered,
            sticky_provider=(sticky or {}).get("provider"),
            favorites=favs,
            auto_sticky=bool(prefs.get("auto_sticky")),
            skip_image=health.skip_image_models(prefs),
            combo_scoring=bool(prefs.get("combo_scoring")),
            combo_shadow=bool(prefs.get("combo_shadow", True)),
            auto_variant=auto_variant,
            out_meta=meta,
        )
    except Exception:  # noqa: BLE001 - ranking is advisory; any failure falls back to the config order
        logger.exception("health ranking failed; using the unranked order")
        return ordered
    for s in skipped:
        until = health._parse(s.get("until"))
        when = until.astimezone().strftime("%H:%M:%S") if until else "?"
        failover_log.append(f"skipped (cooldown): {s['provider']} {s['error_class']} until {when}")
    if meta.get("combo_shadow") and not prefs.get("combo_scoring"):
        failover_log.append("combo_shadow: computed (live scoring off)")
    return ranked


def _try_complete_stream(
    *,
    hop: dict[str, Any],
    model_id: str | None,
    messages: list[dict],
    system: str,
    complete: CompleteFn | None,
    failover_log: list[str],
    max_tokens: int | None = None,
) -> tuple[bool, Iterator[str] | None]:
    """Like ``_try_complete`` but returns a delta iterator on success."""
    provider = _provider_id(hop)
    if not provider:
        failover_log.append("skip hop: missing provider")
        return False, None

    cli = hop.get("kind") == "cli"
    api_key = "" if cli else _resolve_api_key(hop)
    if not api_key and not cli:
        failover_log.append(f"skip {provider}: empty api key")
        return False, None

    try:
        if complete is not None or cli:
            if complete is not None:
                content = complete(provider, model_id, api_key, messages, system)
            else:  # a CLI answers in one piece: stream it as a single chunk
                from vault.rotator import cli_agents

                content = cli_agents.complete(provider, model_id, messages, system)

            def _one() -> Iterator[str]:
                if content:
                    yield str(content)

            return True, _one()

        if not _is_openai_compat(provider):
            failover_log.append(
                f"skip {provider}: not OpenAI-compatible in v1 (Phase-B)"
            )
            return False, None

        def _live() -> Iterator[str]:
            yield from default_complete_stream(
                provider,
                model_id,
                api_key,
                messages,
                system,
                endpoint=hop.get("endpoint"),
                max_tokens=max_tokens,
            )

        # Probe by creating the generator — first next happens in ask_stream.
        return True, _live()
    except Exception as e:
        failover_log.append(f"{provider} failed: {type(e).__name__}: {e}")
        logger.info("ask stream hop %s failed: %s", provider, type(e).__name__)
        return False, None


def ask_stream(
    messages: list[dict],
    *,
    route_override: dict | None = None,
    complete: CompleteFn | None = None,
) -> Iterator[dict[str, Any]]:
    """Stream one Vincent turn as NDJSON-shaped event dicts.

    Yields ``{"type":"delta","text":...}`` then a terminal
    ``{"type":"done", ...}`` or ``{"type":"error", ...}``.
    Never yields secret values.
    """
    prefs = get_prefs()
    route = _merge_route(prefs, route_override)
    phase = _resolve_phase(route_override)
    mode = route["route_mode"]
    failover_log: list[str] = []
    instruction_set_meta: dict[str, Any] | None = None
    budget = validate_message_images(messages)
    if budget is not None:
        err = str(budget.get("error") or "image_too_large")
        yield _stream_fail(mode=mode, failover_log=[err], error=err)
        return
    if isinstance(route_override, dict) and route_override.get("page_context"):
        route_override = {
            **route_override,
            "page_context": redact_secrets_in_text(str(route_override.get("page_context") or "")),
        }
    msgs = _compact_for_call(sanitize_messages(messages), prefs, failover_log)
    compose_prefs, instruction_set_meta = apply_instruction_set_routing(
        prefs, msgs, failover_log
    )
    system = _system_for_ask(compose_prefs, route_override)

    hops = _hops_with_key(list_llm_hops(), failover_log)

    candidates: list[tuple[dict[str, Any], str | None, str]] = []

    if mode == "fixed":
        provider = route["fixed_provider"]
        model_id = route["fixed_model_id"]
        if not provider:
            err = (
                "fixed route requires a provider "
                "(set fixed_provider in prefs or pass route_override.provider)"
            )
            failover_log.append(err)
            yield _stream_fail(mode="fixed", failover_log=failover_log, error=err)
            return

        hop = _find_provider_hop(hops, provider)
        if hop is None:
            raw = list_llm_hops()
            raw_hop = _find_provider_hop(raw, provider)
            if raw_hop is not None and raw_hop.get("has_key") is False:
                failover_log.append(f"fixed {provider}: has_key False")
            else:
                failover_log.append(f"fixed {provider}: no matching hop in pool")
        else:
            candidates.append((hop, model_id, "fixed"))

        if not candidates and not route["fallback_to_auto"]:
            err = f"fixed hop {provider} failed and fallback_to_auto is off"
            failover_log.append(err)
            yield _stream_fail(mode="fixed", failover_log=failover_log, error=err)
            return

        if not candidates:
            failover_log.append("fallback to auto after fixed failure")
        mode_for_auto = "auto"
    else:
        mode_for_auto = "auto"

    route_meta: dict[str, Any] = {}
    auto_variant = _resolve_auto_variant(prefs, route_override)
    if not candidates:
        sticky = get_sticky()
        ordered = _auto_walk_order(
            hops,
            sticky,
            msgs,
            system,
            prefs,
            failover_log,
            phase=phase,
            auto_variant=auto_variant,
            route_meta=route_meta,
            route_override=route_override if isinstance(route_override, dict) else None,
        )
        max_hops = int(prefs.get("max_auto_hops") or 0)
        if max_hops and len(ordered) > max_hops:
            failover_log.append(f"max_auto_hops ({max_hops}) caps {len(ordered)} candidates")
            ordered = ordered[:max_hops]
        for hop, sticky_model in ordered:
            mid = sticky_model
            if health.skip_image_models(prefs) and mid and health._skip_auto_text_model(mid):
                alt = health.best_model(
                    _provider_id(hop), health.snapshot(), health._now(), skip_image=True
                )
                failover_log.append(
                    f"skip {_provider_id(hop)}/{mid}: image-gen/GUI-agent unsuitable for text chat"
                    + (f"; retry {_provider_id(hop)}/{alt}" if alt and alt != mid else "")
                )
                if not alt or health._skip_auto_text_model(alt):
                    continue
                mid = alt
            candidates.append((hop, mid, mode_for_auto))

    for hop, model_id, hop_mode in candidates:
        provider = _provider_id(hop)
        t_start = time.monotonic()
        ok_stream, deltas = _try_complete_stream(
            hop=hop,
            model_id=model_id,
            messages=msgs,
            system=system,
            complete=complete,
            failover_log=failover_log,
            max_tokens=_route_max_tokens(route_override),
        )
        if not ok_stream or deltas is None:
            continue

        parts: list[str] = []
        limit = health.concurrency_limit(provider, prefs)
        slot = health.GATE.acquire(provider, limit)
        try:
            for chunk in deltas:
                if not chunk:
                    continue
                parts.append(chunk)
                # Best-effort: full scrub happens on the terminal `done` content.
                yield {"type": "delta", "text": redact_secrets_in_text(chunk)}
        except Exception as e:
            failover_log.append(f"{provider} failed: {type(e).__name__}: {e}")
            logger.info("ask stream hop %s failed mid-stream: %s", provider, type(e).__name__)
            _record(prefs, provider, model_id, ok=False, error_class=health.classify_error(e))
            continue
        finally:
            if slot:
                health.GATE.release(provider)

        content = "".join(parts)
        if not content:
            failover_log.append(f"{provider} failed: empty content")
            _record(prefs, provider, model_id, ok=False, error_class="empty")
            continue
        _record(prefs, provider, model_id, ok=True, latency_ms=(time.monotonic() - t_start) * 1000.0)

        fin = finalize_assistant_reply(content)
        content = redact_secrets_in_text(
            fin.answer if fin.answer else strip_leading_role_labels(content)
        )
        failover_log.append(
            f"chosen {provider}/{model_id or '-'} variant={auto_variant or 'balanced'}"
        )
        if fin.recovered_from_thinking:
            failover_log.append("recovered answer from thinking fence")
        elif fin.empty_notice:
            failover_log.append("empty answer after thinking scrub")
        done: dict[str, Any] = {
            "type": "done",
            "ok": True,
            "content": content,
            "hop": {"provider": provider, "model_id": model_id},
            "mode": hop_mode,
            "failover_log": [redact_secrets_in_text(x) for x in failover_log],
            "auto_variant": auto_variant or "balanced",
        }
        if fin.had_thinking:
            done["thinking"] = redact_secrets_in_text(fin.thinking)
        if fin.recovered_from_thinking:
            done["recovered_from_thinking"] = True
        if fin.empty_notice:
            done["empty_answer_notice"] = True
        if phase:
            done["phase"] = phase
        if route_meta:
            done["route"] = dict(route_meta)
            done["route"]["combo"] = {
                "variant": route_meta.get("variant") or auto_variant or "balanced",
                "provider": provider,
                "model_id": model_id,
                "live": bool(route_meta.get("combo_live")),
                "top_terms": _top_terms_for(route_meta, provider, model_id),
            }
        _persist_instruction_set_stats(compose_prefs, instruction_set_meta)
        done.update(_instruction_set_payload(compose_prefs, instruction_set_meta))
        yield done
        return

    err = "all hops failed or none available"
    failover_log.append(err)
    yield _stream_fail(
        mode=mode_for_auto if mode == "fixed" else mode,
        failover_log=failover_log,
        error=err,
    )
