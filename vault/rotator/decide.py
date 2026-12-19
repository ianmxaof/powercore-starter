"""Decision hop: pick ONE option from a closed menu (pure; no network, no I/O, no secrets).

``decide(text, options)`` always returns ``choice`` in ``options`` and never prose.
``text`` is untrusted DATA: it is truncated and only ever scored, never interpolated
into instructions. v1 ships an offline deterministic stub; a real provider plugs in
through ``register_provider`` or by passing a callable as ``provider`` (hook only).
"""

from __future__ import annotations

import hashlib
import os
import re
from collections.abc import Callable
from typing import Any

STUB_PROVIDER = "stub"
ENV_PROVIDER = "POWERCORE_DECIDE_PROVIDER"
MAX_TEXT_CHARS = 8000

# fn(text, options) -> {"choice": <one of options>, "confidence": float, "raw"?: Any}
DecideFn = Callable[[str, list[str]], dict[str, Any]]

_PROVIDERS: dict[str, DecideFn] = {}
_TOKEN_RE = re.compile(r"[a-z0-9]+")


def normalize_options(options: Any) -> list[str]:
    """Non-empty list of non-blank strings; de-duplicated, order preserved (ValueError otherwise)."""
    if isinstance(options, (str, bytes)) or not hasattr(options, "__iter__"):
        raise ValueError("options must be a non-empty list of strings")
    out: list[str] = []
    for opt in options:
        if not isinstance(opt, str):
            raise ValueError("options must all be strings")
        if not opt.strip():
            raise ValueError("options must not contain blank strings")
        if opt not in out:
            out.append(opt)
    if not out:
        raise ValueError("options must be a non-empty list of strings")
    return out


def clamp_confidence(val: Any) -> float:
    try:
        f = float(val)
    except (TypeError, ValueError):
        return 0.0
    if f != f:  # NaN
        return 0.0
    return max(0.0, min(1.0, f))


def _tokens(s: str) -> set[str]:
    return set(_TOKEN_RE.findall(s.lower()))


def stub_decide(text: str, options: list[str]) -> dict[str, Any]:
    """Offline deterministic pick.

    Token overlap between ``text`` and each option (lowercased alnum tokens).
    - overlap found: highest-overlap option wins (ties -> earliest in menu);
      confidence = best / (sum of all overlaps), in (0, 1].
    - no overlap: sha256(text) picks an option; confidence is 0.0 (the stub has no signal).
    """
    toks = _tokens(text)
    scores = [len(toks & _tokens(o)) for o in options]
    total = sum(scores)
    if total > 0:
        best = max(scores)
        return {"choice": options[scores.index(best)], "confidence": best / total, "raw": "overlap"}
    idx = int.from_bytes(hashlib.sha256(text.encode("utf-8", "replace")).digest()[:8], "big") % len(options)
    return {"choice": options[idx], "confidence": 0.0, "raw": "hash"}


def register_provider(name: str, fn: DecideFn) -> None:
    """Register a (real) provider by name. Hook only; v1 registers none."""
    key = (name or "").strip().lower()
    if not key or key == STUB_PROVIDER:
        raise ValueError("invalid provider name")
    _PROVIDERS[key] = fn


def _builtin(name: str) -> DecideFn | None:
    """Providers that ship with the Vault, registered on first use (no network or key read at import)."""
    if name == "jev":
        from vault.rotator import jev

        fn = jev.make_decide()
        _PROVIDERS["jev"] = fn
        return fn
    return None


def unregister_provider(name: str) -> None:
    _PROVIDERS.pop((name or "").strip().lower(), None)


def resolve_provider_name(provider: str | None = None, prefs: dict[str, Any] | None = None) -> str:
    """explicit arg > env POWERCORE_DECIDE_PROVIDER > prefs['decide_provider'] > 'stub'."""
    for cand in (provider, os.environ.get(ENV_PROVIDER), (prefs or {}).get("decide_provider")):
        if isinstance(cand, str) and cand.strip():
            return cand.strip().lower()
    return STUB_PROVIDER


def _fallback(text: str, options: list[str], reason: str) -> dict[str, Any]:
    out = stub_decide(text, options)
    return {"choice": out["choice"], "confidence": 0.0, "provider": STUB_PROVIDER, "raw": f"fallback: {reason}"}


def decide(
    text: str,
    options: list[str],
    *,
    provider: str | DecideFn | None = None,
    prefs: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Pick one of ``options`` for ``text``. Returns ``{choice, confidence, provider, raw}``.

    - ``choice`` is ALWAYS an element of the (normalized) options; ``confidence`` is a float in [0, 1].
    - ``provider``: name, or a callable ``fn(text, options) -> {choice, confidence, raw?}`` (injectable).
      Unset -> env POWERCORE_DECIDE_PROVIDER -> ``prefs['decide_provider']`` -> "stub".
      ``prefs`` is passed by the caller (this module does no disk I/O).
    - Provider raised / unknown / out-of-menu return -> stub pick, ``provider="stub"``,
      ``confidence=0.0``, reason in ``raw``.
    - ``ValueError`` for empty/invalid options.
    """
    opts = normalize_options(options)
    data = str(text or "")[:MAX_TEXT_CHARS]

    if callable(provider):
        fn: DecideFn | None = provider
        name = getattr(provider, "__name__", "") or "custom"
    else:
        name = resolve_provider_name(provider, prefs)
        fn = None if name == STUB_PROVIDER else (_PROVIDERS.get(name) or _builtin(name))
        if name != STUB_PROVIDER and fn is None:
            return _fallback(data, opts, f"unknown provider {name!r}")

    if fn is None:
        out = stub_decide(data, opts)
        return {
            "choice": out["choice"],
            "confidence": clamp_confidence(out["confidence"]),
            "provider": STUB_PROVIDER,
            "raw": out["raw"],
        }

    try:
        res = fn(data, list(opts))
    except Exception as exc:  # noqa: BLE001 - any provider failure degrades to the stub
        return _fallback(data, opts, f"{name} raised {type(exc).__name__}")
    choice = res.get("choice") if isinstance(res, dict) else None
    if not isinstance(choice, str) or choice not in opts:
        return _fallback(data, opts, f"{name} returned out-of-menu choice")
    return {
        "choice": choice,
        "confidence": clamp_confidence(res.get("confidence")),
        "provider": name,
        "raw": str(res.get("raw"))[:500] if res.get("raw") is not None else None,
    }
