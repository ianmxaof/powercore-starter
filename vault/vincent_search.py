"""Hub Vincent web search: Firecrawl (Vault key).

Optional provider=perplexity uses Vault Perplexity keys via Sonar chat/completions.
Key never enters the extension — Hub calls POST /v1/vincent/search.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any

KEY_NAME = "FIRECRAWL_API_KEY"
KEY_ALIASES = (
    "FIRECRAWL_API_KEY",
    "FIRE_CRAWL_API_KEY",
    "FC_API_KEY",
)
PERPLEXITY_KEY_NAME = "PERPLEXITY_API_KEY"
PERPLEXITY_KEY_ALIASES = (
    "PERPLEXITY_API_KEY",
    "PPLX_API_KEY",
    "PERPLEXITY_KEY",
    "PPLX_KEY",
    "PERPLEXITY",
    "PPLX",
)
FIRECRAWL_SEARCH_URL = "https://api.firecrawl.dev/v2/search"
PERPLEXITY_CHAT_URL = "https://api.perplexity.ai/chat/completions"
# OpenAI-compatible Sonar — not a separate Firecrawl-style search endpoint.
PERPLEXITY_MODEL = (os.environ.get("VINCENT_PERPLEXITY_MODEL") or "sonar").strip() or "sonar"
_DEFAULT_LIMIT = 8
_UA = "PowerCore-Vault-VincentSearch/1.0"
_VALID_PROVIDERS = frozenset({"auto", "firecrawl", "perplexity"})


def resolve_firecrawl_secret():
    """Full resolve hit for status endpoints."""
    from vault.resolve_secret import resolve_api_key

    return resolve_api_key(KEY_ALIASES)


def resolve_firecrawl_api_key() -> str | None:
    hit = resolve_firecrawl_secret()
    return hit.value if hit else None


def resolve_perplexity_secret():
    """Full resolve hit for status endpoints."""
    from vault.resolve_secret import resolve_api_key

    return resolve_api_key(PERPLEXITY_KEY_ALIASES)


def resolve_perplexity_api_key() -> str | None:
    hit = resolve_perplexity_secret()
    return hit.value if hit else None


def _hit(title: str, url: str, snippet: str = "") -> dict[str, str]:
    return {
        "title": (title or "")[:200],
        "url": (url or "")[:500],
        "snippet": (snippet or "")[:400],
    }



def _search_firecrawl(query: str, *, limit: int, api_key: str) -> dict[str, Any]:
    payload = json.dumps(
        {
            "query": query,
            "limit": limit,
            "sources": [{"type": "web"}],
            "highlights": True,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        FIRECRAWL_SEARCH_URL,
        data=payload,
        method="POST",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": _UA,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            status = getattr(resp, "status", 200) or 200
    except urllib.error.HTTPError as exc:
        err_body = ""
        try:
            err_body = exc.read().decode("utf-8", errors="replace")[:200]
        except Exception:
            pass
        code = int(exc.code or 0)
        if code in (402, 403, 429):
            return {"ok": False, "error": f"firecrawl_quota_{code}", "hits": []}
        return {
            "ok": False,
            "error": f"firecrawl_http_{code}",
            "detail": err_body,
            "hits": [],
        }
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"firecrawl_exc:{type(exc).__name__}", "hits": []}

    try:
        data = json.loads(body) if body else {}
    except json.JSONDecodeError:
        return {"ok": False, "error": "firecrawl_bad_json", "hits": []}

    if not data.get("success", True) and data.get("error"):
        return {
            "ok": False,
            "error": f"firecrawl_{str(data.get('error'))[:120]}",
            "hits": [],
        }

    web = (data.get("data") or {}).get("web") or data.get("data") or []
    if isinstance(web, dict):
        web = web.get("web") or web.get("results") or []
    if not isinstance(web, list):
        web = []

    hits: list[dict[str, str]] = []
    for row in web:
        if not isinstance(row, dict):
            continue
        url = str(row.get("url") or "")
        title = str(row.get("title") or "")
        snippet = str(
            row.get("description")
            or row.get("snippet")
            or row.get("markdown")
            or ""
        )
        if not url and not title:
            continue
        hits.append(_hit(title or url, url, snippet))
        if len(hits) >= limit:
            break

    if not hits:
        return {"ok": False, "error": "firecrawl_empty", "hits": [], "http_status": status}
    return {"ok": True, "provider": "firecrawl", "hits": hits}



def _search_perplexity(query: str, *, limit: int, api_key: str) -> dict[str, Any]:
    """Sonar chat/completions — grounded answer + citation URLs as hits."""
    payload = json.dumps(
        {
            "model": PERPLEXITY_MODEL,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "Answer with current web-grounded facts. Be concise. "
                        "Prefer primary sources."
                    ),
                },
                {"role": "user", "content": query},
            ],
            "temperature": 0.2,
            "max_tokens": 1024,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        PERPLEXITY_CHAT_URL,
        data=payload,
        method="POST",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": _UA,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=45) as resp:
            body = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        err_body = ""
        try:
            err_body = exc.read().decode("utf-8", errors="replace")[:200]
        except Exception:
            pass
        code = int(exc.code or 0)
        if code in (401, 403):
            return {"ok": False, "error": f"perplexity_auth_{code}", "hits": []}
        if code in (402, 429):
            return {"ok": False, "error": f"perplexity_quota_{code}", "hits": []}
        return {
            "ok": False,
            "error": f"perplexity_http_{code}",
            "detail": err_body,
            "hits": [],
        }
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"perplexity_exc:{type(exc).__name__}", "hits": []}

    try:
        data = json.loads(body) if body else {}
    except json.JSONDecodeError:
        return {"ok": False, "error": "perplexity_bad_json", "hits": []}

    choices = data.get("choices") or []
    answer = ""
    if choices and isinstance(choices[0], dict):
        msg = choices[0].get("message") or {}
        if isinstance(msg, dict):
            answer = str(msg.get("content") or "").strip()

    citations = data.get("citations") or data.get("search_results") or []
    hits: list[dict[str, str]] = []
    if isinstance(citations, list):
        for row in citations:
            if isinstance(row, str):
                url = row.strip()
                if url:
                    hits.append(_hit(url, url, ""))
            elif isinstance(row, dict):
                url = str(row.get("url") or row.get("link") or "").strip()
                title = str(row.get("title") or url).strip()
                snip = str(row.get("snippet") or row.get("description") or "").strip()
                if url or title:
                    hits.append(_hit(title or url, url, snip))
            if len(hits) >= limit:
                break

    if not answer and not hits:
        return {"ok": False, "error": "perplexity_empty", "hits": []}

    return {
        "ok": True,
        "provider": "perplexity",
        "answer": answer,
        "hits": hits,
        "model": PERPLEXITY_MODEL,
    }



def _search_firecrawl_only(q: str, *, lim: int) -> dict[str, Any]:
    tried: list[str] = []
    key = resolve_firecrawl_api_key()
    if key:
        fc = _search_firecrawl(q, limit=lim, api_key=key)
        err = str(fc.get("error") or "")
        tried.append(f"firecrawl:{err or ('hits' if fc.get('hits') else 'empty')}")
        if fc.get("ok") and fc.get("hits"):
            return {
                "ok": True,
                "provider": "firecrawl",
                "query": q,
                "hits": fc["hits"],
                "tried": tried,
                "fallback": False,
            }
        return {
            "ok": False,
            "error": err or "firecrawl_empty",
            "query": q,
            "hits": [],
            "tried": tried,
            "fallback": False,
        }
    tried.append("firecrawl:no_key")
    return {
        "ok": False,
        "error": "firecrawl_no_key",
        "query": q,
        "hits": [],
        "tried": tried,
        "fallback": False,
    }


def search_web(
    query: str,
    *,
    limit: int = _DEFAULT_LIMIT,
    provider: str = "auto",
) -> dict[str, Any]:
    """Search via provider.

    - ``auto`` / ``firecrawl``: Firecrawl with the Vault key.
    - ``perplexity``: Sonar chat/completions only (no Firecrawl pretend).

    Never raises. Never returns the API key body.
    """
    q = (query or "").strip()
    lim = max(1, min(int(limit or _DEFAULT_LIMIT), 20))
    prov = (provider or "auto").strip().lower() or "auto"
    if prov not in _VALID_PROVIDERS:
        return {
            "ok": False,
            "error": "bad_provider",
            "query": q,
            "hits": [],
            "tried": [f"provider:{prov}"],
        }
    if not q:
        return {"ok": False, "error": "empty_query", "query": "", "hits": [], "tried": []}

    if prov == "perplexity":
        tried: list[str] = []
        key = resolve_perplexity_api_key()
        if not key:
            tried.append("perplexity:no_key")
            return {
                "ok": False,
                "error": "perplexity_no_key",
                "query": q,
                "hits": [],
                "tried": tried,
                "fallback": False,
            }
        px = _search_perplexity(q, limit=lim, api_key=key)
        err = str(px.get("error") or "")
        tried.append(f"perplexity:{err or ('ok' if px.get('ok') else 'empty')}")
        if px.get("ok"):
            return {
                "ok": True,
                "provider": "perplexity",
                "query": q,
                "hits": px.get("hits") or [],
                "answer": px.get("answer") or "",
                "model": px.get("model") or PERPLEXITY_MODEL,
                "tried": tried,
                "fallback": False,
            }
        return {
            "ok": False,
            "error": err or "perplexity_failed",
            "query": q,
            "hits": [],
            "tried": tried,
            "fallback": False,
        }

    return _search_firecrawl_only(q, lim=lim)


def format_hits_markdown(result: dict[str, Any]) -> str:
    """Plain markdown for Hub transcript (no secrets)."""
    q = str(result.get("query") or "")
    provider = str(result.get("provider") or "")
    hits = result.get("hits") or []
    answer = str(result.get("answer") or "").strip()
    if not result.get("ok"):
        err = str(result.get("error") or "search_failed")
        if err == "empty_query":
            return "Usage: `/search <query>` — e.g. `/search powercore vault rotator`"
        if err == "perplexity_no_key":
            return (
                "Perplexity is not configured. Save a Perplexity API key in Vault "
                f"(e.g. `{PERPLEXITY_KEY_NAME}`), then try again."
            )
        if err == "bad_provider":
            return "Unknown search provider. Use `auto`, `firecrawl`, or `perplexity`."
        hint = ""
        tried_blob = " ".join(str(t) for t in (result.get("tried") or []))
        if "firecrawl" in tried_blob:
            hint = " Save `FIRECRAWL_API_KEY` in Vault for Firecrawl."
        if "perplexity" in tried_blob and "no_key" not in err:
            hint = (hint or "") + f" Check the Perplexity key in Vault (`{PERPLEXITY_KEY_NAME}`)."
        return f"No web results ({err}).{hint}"

    if provider == "perplexity":
        lines = [f"**Perplexity** · `{q}` · model **{result.get('model') or PERPLEXITY_MODEL}**", ""]
        if answer:
            lines.append(answer)
            lines.append("")
        if hits:
            lines.append("**Sources**")
            lines.append("")
            for i, h in enumerate(hits, 1):
                title = str(h.get("title") or h.get("url") or "(untitled)").strip()
                url = str(h.get("url") or "").strip()
                if url:
                    lines.append(f"{i}. [{title}]({url})")
                else:
                    lines.append(f"{i}. {title}")
            lines.append("")
        lines.append("_Opt-in deepen only — first Ask reply never auto-called this._")
        return "\n".join(lines).rstrip() + "\n"

    lines = [f"**Web search** · `{q}` · via **{provider}**", ""]
    for i, h in enumerate(hits, 1):
        title = str(h.get("title") or h.get("url") or "(untitled)").strip()
        url = str(h.get("url") or "").strip()
        snip = str(h.get("snippet") or "").strip()
        if url:
            lines.append(f"{i}. [{title}]({url})")
        else:
            lines.append(f"{i}. {title}")
        if snip:
            lines.append(f"   {snip}")
        lines.append("")
    lines.append("_Open a link in the browser, then `/scrape` / `/capture` on that tab if you need the page._")
    return "\n".join(lines).rstrip() + "\n"
