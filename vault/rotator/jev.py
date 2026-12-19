"""Jev as a ``decide()`` provider: typed Choice via SystemOne, multi-hop free-first failover.

Docs: TypeSafe https://docs.typesafe.ai and BeatAPI https://docs.beatapi.io/decisions
(POST …/v1/systemone, Bearer key). Jev returns a choice, probabilities, and confidence; never prose.

Safety / quality notes:

* The text is sent as the ``state`` (data); the question and rubric are fixed here, never built from the text.
* Option names are sent as NEUTRAL ids (``o1``..), with the real meaning in the rubric (arXiv 2609.26758).
* Only the item text leaves the machine: no About document, project cards or secrets.
* Any total failure raises, so ``decide()`` falls back to the offline stub (confidence 0.0).

Keys: per-hop ``key_env`` from process env, else Vault ``default / <key_env>``.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from typing import Any

# Legacy single-host constants (tests + docs); prefer DEFAULT_JEV_DECIDE_HOPS for live decide.
ENDPOINT = "https://api.typesafe.ai/v1/systemone"
MODEL = "jev-1.14.0"  # pin; never float jev-latest as primary
KEY_ENV = "TYPESAFE_API_KEY"
# Vault alias; also accepted when TYPESAFE_API_KEY is missing/junk.
KEY_ENV_ALIASES: tuple[str, ...] = ("POWERCORE_JEV_API",)
BEATAPI_KEY_ENV = "BEATAPI_API_KEY"
SECRET_PROJECT = "default"
TIMEOUT_S = 10.0
QUESTION_ID = "pick"

# Free-first SystemOne chain. OpenAI /models listings are NOT hops until probed.
DEFAULT_JEV_DECIDE_HOPS: list[dict[str, Any]] = [
    {
        "id": "beatapi",
        "endpoint": "https://api.beatapi.io/v1/systemone",
        "model": "jev-1.14-free",
        "key_env": BEATAPI_KEY_ENV,
    },
    {
        "id": "typesafe",
        "endpoint": ENDPOINT,
        "models": ["jev-1.14.0", "jev-1.13.0"],
        "key_env": KEY_ENV,
        "key_envs": [KEY_ENV, *KEY_ENV_ALIASES],
    },
]

PostFn = Callable[..., Any]
KeyFn = Callable[[], str]


def _looks_like_path_junk(val: str) -> bool:
    """Hub once stored a probe script path as TYPESAFE_API_KEY — reject obvious non-keys."""
    v = (val or "").strip()
    if not v:
        return True
    lower = v.lower()
    if v.endswith(".py") or "/" in v or "\\" in v:
        return True
    if "script" in lower and "probe" in lower:
        return True
    return False


def api_key(key_env: str = KEY_ENV, *, aliases: list[str] | tuple[str, ...] | None = None) -> str:
    """Resolve a decide-hop key: env first, then Vault ``default / key_env`` (then aliases)."""
    names: list[str] = []
    primary = (key_env or KEY_ENV).strip() or KEY_ENV
    names.append(primary)
    for extra in aliases or ():
        n = str(extra).strip()
        if n and n not in names:
            names.append(n)
    if primary == KEY_ENV:
        for n in KEY_ENV_ALIASES:
            if n not in names:
                names.append(n)

    for env_name in names:
        key = (os.environ.get(env_name) or "").strip()
        if key and not _looks_like_path_junk(key):
            return key
        try:
            from vault import credman

            key = (credman.get_secret(SECRET_PROJECT, env_name) or "").strip()
        except Exception:  # noqa: BLE001 - no vault secret store here: treated as "no key"
            key = ""
        if key and not _looks_like_path_junk(key):
            return key
    return ""


def normalize_jev_decide_hops(raw: Any) -> list[dict[str, Any]]:
    """Sanitize prefs ``jev_decide_hops``; empty / invalid → default chain copy."""
    if not isinstance(raw, list) or not raw:
        return [dict(h) for h in DEFAULT_JEV_DECIDE_HOPS]
    out: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        endpoint = str(item.get("endpoint") or "").strip()
        key_env = str(item.get("key_env") or KEY_ENV).strip() or KEY_ENV
        hop_id = str(item.get("id") or key_env).strip() or "hop"
        models_raw = item.get("models")
        models: list[str] = []
        if isinstance(models_raw, (list, tuple)):
            for m in models_raw:
                mid = str(m).strip() if m is not None else ""
                if mid and mid not in models:
                    models.append(mid)
        single = str(item.get("model") or "").strip()
        if single and single not in models:
            models.insert(0, single)
        if not endpoint or not models:
            continue
        key_envs: list[str] = []
        raw_envs = item.get("key_envs")
        if isinstance(raw_envs, (list, tuple)):
            for e in raw_envs:
                name = str(e).strip() if e is not None else ""
                if name and name not in key_envs:
                    key_envs.append(name)
        if key_env not in key_envs:
            key_envs.insert(0, key_env)
        hop: dict[str, Any] = {
            "id": hop_id,
            "endpoint": endpoint,
            "key_env": key_env,
            "key_envs": key_envs,
            "models": models,
        }
        if len(models) == 1:
            hop["model"] = models[0]
        out.append(hop)
    return out if out else [dict(h) for h in DEFAULT_JEV_DECIDE_HOPS]


def load_jev_decide_hops(prefs: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    if prefs is not None:
        return normalize_jev_decide_hops(prefs.get("jev_decide_hops"))
    try:
        from vault.rotator.prefs import get_prefs

        return normalize_jev_decide_hops(get_prefs().get("jev_decide_hops"))
    except Exception:  # noqa: BLE001
        return [dict(h) for h in DEFAULT_JEV_DECIDE_HOPS]


def build_request(text: str, options: list[str], *, model: str = MODEL) -> tuple[dict[str, Any], dict[str, str]]:
    """(request body, neutral id -> option). Each option text is its own criterion."""
    ids = {f"o{i + 1}": opt for i, opt in enumerate(options)}
    criteria = dict(ids)
    body = {
        "state": str(text or ""),
        "model": model,
        "questions": {
            QUESTION_ID: {
                "type": "choice",
                "instructions": "Which option best fits the text?",
                "criteria": criteria,
            }
        },
    }
    return body, ids


def _hop_models(hop: dict[str, Any]) -> list[str]:
    models = hop.get("models")
    if isinstance(models, (list, tuple)) and models:
        return [str(m).strip() for m in models if str(m).strip()]
    mid = str(hop.get("model") or MODEL).strip()
    return [mid] if mid else [MODEL]


def _post_systemone(
    *,
    endpoint: str,
    body: dict[str, Any],
    key: str,
    timeout: float,
    post: PostFn | None,
) -> Any:
    sender = post
    if sender is None:
        import httpx

        sender = httpx.post
    return sender(
        endpoint,
        json=body,
        timeout=timeout,
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )


def _parse_choice(resp: Any, ids: dict[str, str]) -> tuple[str, Any, dict[str, Any]]:
    status = int(getattr(resp, "status_code", 200))
    if status >= 400:
        raise RuntimeError(f"jev http {status}")
    ans = (resp.json().get("answers") or {}).get(QUESTION_ID) or {}
    chosen = ids.get(str(ans.get("choice") or ""))
    if chosen is None:
        raise RuntimeError("jev returned an option outside the menu")
    probs = {ids[k]: v for k, v in (ans.get("probabilities") or {}).items() if k in ids}
    return chosen, ans.get("confidence"), probs


def make_decide(
    *,
    key_fn: KeyFn | None = None,
    post: PostFn | None = None,
    model: str | None = None,
    timeout: float = TIMEOUT_S,
    hops: list[dict[str, Any]] | None = None,
) -> Callable[[str, list[str]], dict[str, Any]]:
    """A ``DecideFn``: fn(text, options) -> {choice, confidence, raw}. Raises when every hop fails.

    ``key_fn`` (tests / inject): used for every hop instead of per-hop env/Vault lookup.
    ``hops``: explicit chain; else prefs ``jev_decide_hops`` / DEFAULT.
    ``model``: if set with a single synthetic hop when ``hops`` is None and only TypeSafe is wanted —
    prefer passing ``hops=`` explicitly for multi-model hosts.
    """

    def jev(text: str, options: list[str]) -> dict[str, Any]:
        if hops is not None:
            chain = normalize_jev_decide_hops(hops)
        elif key_fn is not None:
            # Injectable key (unit tests): single TypeSafe hop; optional model override.
            chain = normalize_jev_decide_hops(
                [{"id": "typesafe", "endpoint": ENDPOINT, "model": model or MODEL, "key_env": KEY_ENV}]
            )
        else:
            chain = load_jev_decide_hops()

        errors: list[str] = []
        for hop in chain:
            hop_id = str(hop.get("id") or "?")
            endpoint = str(hop.get("endpoint") or "").strip()
            key_env = str(hop.get("key_env") or KEY_ENV).strip() or KEY_ENV
            aliases = hop.get("key_envs") if isinstance(hop.get("key_envs"), (list, tuple)) else None
            key = (
                key_fn() if key_fn is not None else api_key(key_env, aliases=aliases)
            ).strip()
            if not key or (key_fn is None and _looks_like_path_junk(key)):
                errors.append(f"{hop_id}: no key")
                continue
            if not endpoint:
                errors.append(f"{hop_id}: no endpoint")
                continue
            for mid in _hop_models(hop):
                body, ids = build_request(text, options, model=mid)
                try:
                    resp = _post_systemone(
                        endpoint=endpoint, body=body, key=key, timeout=timeout, post=post
                    )
                    chosen, conf, probs = _parse_choice(resp, ids)
                except Exception as exc:  # noqa: BLE001 - try next model/hop
                    errors.append(f"{hop_id}/{mid}: {type(exc).__name__}: {exc}")
                    continue
                return {
                    "choice": chosen,
                    "confidence": conf,
                    "raw": f"jev hop={hop_id} model={mid} probs={probs}",
                }
        raise RuntimeError("jev all hops failed: " + "; ".join(errors) if errors else "jev all hops failed")

    jev.__name__ = "jev"
    return jev
