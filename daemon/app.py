"""Vault localhost FastAPI daemon — 127.0.0.1 only."""

from __future__ import annotations

import math
import os
import re
import sys
from pathlib import Path
from typing import Annotated, Any, Literal

from json import JSONDecodeError
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, StrictBool

# Allow `py -m daemon` from the repo root
_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from chat_contract import history as chat_history  # noqa: E402
from chat_contract.history_ui import (  # noqa: E402
    chat_summaries_from_state,
    group_chats_by_recency,
    split_active_and_archived,
)
from chat_contract.ui_prefs import load_chat_ui_prefs, save_chat_ui_prefs  # noqa: E402
from vault import entitlements, service  # noqa: E402
from vault.paths import ensure_dirs, powercore_root  # noqa: E402
from vault.runtime_defaults import apply_dev_entitlement_default  # noqa: E402
from vault.shelf import build_shelf  # noqa: E402
from vault.rotator.ask import ask as rotator_ask  # noqa: E402
from vault.rotator.ask import ask_stream as rotator_ask_stream  # noqa: E402
from vault.rotator.favorites import get_favorites, set_favorites  # noqa: E402
from vault.rotator.gate import entitlement_probe, rotator_owned  # noqa: E402
from vault.rotator.index_store import list_model_rows, refresh_all_hops  # noqa: E402
from vault.rotator.prefs import get_prefs, set_prefs  # noqa: E402
from vault.rotator.sticky import advance_sticky, get_sticky, set_sticky  # noqa: E402
from vault.snippet_parse import parse_secret_snippet  # noqa: E402
from vault.suggest import looks_like_secret, suggest_key, suggest_project  # noqa: E402

DEFAULT_PORT = int((os.getenv("POWERCORE_VAULT_PORT") or "18792").strip() or "18792")
ROTATOR_UPSELL_URL = "https://powercore.app/products/view/?slug=rotator"

# Strip secret-like substrings from operator-facing failover_log (Task 8 review).
_SECRETISH_RE = re.compile(
    r"(?i)("
    r"sk-[A-Za-z0-9_-]{8,}"
    r"|Bearer\s+[A-Za-z0-9._\-]+"
    r"|api[_-]?key[=:\s]+[^\s,;]+"
    r"|[A-Za-z0-9+/]{40,}={0,2}"
    r")"
)
_FAILOVER_LOG_MAX = 200


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    ensure_dirs()
    apply_dev_entitlement_default()
    yield


app = FastAPI(title="PowerCore Vault", version="0.1.0", lifespan=_lifespan)

from vault.vincent_api import router as vincent_router  # noqa: E402

app.include_router(vincent_router)
# --- Host allowlist (DNS rebinding) ------------------------------------------------------
# A web page can point its own name at 127.0.0.1 and then talk to this API as if it were "same origin". The
# browser still sends the page's own name in Host, so only loopback names are served. Local clients (Vault window,
# Notes, Browser Hub) already use 127.0.0.1 / localhost. POWERCORE_ALLOWED_HOSTS adds more (comma separated).
def _host_name(header: str | None) -> str:
    h = (header or "").strip().lower()
    if h.startswith("["):  # [::1]:18792
        return h[1 : h.find("]")] if "]" in h else h
    return h.rsplit(":", 1)[0] if h.count(":") == 1 else h


def _allowed_hosts() -> set[str]:
    hosts = {"127.0.0.1", "localhost", "::1"}
    for raw in (os.environ.get("POWERCORE_ALLOWED_HOSTS") or "").split(","):
        if raw.strip():
            hosts.add(_host_name(raw))
    vault_url = (os.environ.get("POWERCORE_VAULT_URL") or "").strip()
    if vault_url:
        hosts.add(_host_name(vault_url.split("://", 1)[-1].split("/", 1)[0]))
    return hosts


def _host_allowed(host_header: str | None) -> bool:
    name = _host_name(host_header)
    if not name:
        return True
    return name in _allowed_hosts()


@app.middleware("http")
async def _host_allowlist(request: Request, call_next):
    host_header = request.headers.get("host")
    if host_header and not _host_allowed(host_header):
        return JSONResponse(status_code=403, content={"error": "host_not_allowed"})
    return await call_next(request)



# --- Browser pairing (vault/bridge_pairing.py) -------------------------------------------
# Browsers always send Origin on these cross-origin calls; the Vault window, Notes and other
# local apps send none. A browser caller (Browser Hub, any web page) needs an approved token.
_OWN_ORIGINS = (f"http://127.0.0.1:{DEFAULT_PORT}", f"http://localhost:{DEFAULT_PORT}")
_PAIR_OPEN = ("/health", "/v1/bridge/pair/request", "/v1/bridge/pair/status/")


@app.middleware("http")
async def _browser_pairing_guard(request: Request, call_next):
    from vault import bridge_pairing as bp

    origin = request.headers.get("origin") or ""
    path = request.url.path
    if (
        request.method != "OPTIONS"
        and not path.startswith(_PAIR_OPEN)
        and bp.guard_decision(origin, _OWN_ORIGINS)
        and bp.mode() != "off"
        and not bp.verify(request.headers.get(bp.HEADER))
    ):
        if bp.mode() == "enforce":
            return JSONResponse(status_code=401, content={"error": "hub_not_paired"})
        bp.note_unpaired(origin, path)
    return await call_next(request)


def _local_only(request: Request) -> None:
    """Approving, listing and revoking pairings is for the Vault window, never a browser."""
    if request.headers.get("origin"):
        raise HTTPException(status_code=403, detail={"error": "local_app_only"})


class PairRequestBody(BaseModel):
    client: str = Field("Browser Hub", max_length=60)


class PairDecisionBody(BaseModel):
    request_id: str = Field(..., min_length=8, max_length=64)
    allow: bool


class PairModeBody(BaseModel):
    mode: Literal["off", "warn", "enforce"]


@app.post("/v1/bridge/pair/request")
def bridge_pair_request(body: PairRequestBody, request: Request) -> Any:
    from vault import bridge_pairing as bp

    try:
        return bp.request_pairing(body.client, request.headers.get("origin") or "")
    except ValueError as e:
        raise HTTPException(status_code=429, detail={"error": str(e)}) from e


@app.get("/v1/bridge/pair/status/{request_id}")
def bridge_pair_status(request_id: str) -> Any:
    from vault import bridge_pairing as bp

    return bp.status(request_id)


@app.get("/v1/bridge/pair/pending")
def bridge_pair_pending(request: Request) -> Any:
    from vault import bridge_pairing as bp

    _local_only(request)
    return {"pending": bp.pending()}


@app.post("/v1/bridge/pair/decide")
def bridge_pair_decide(body: PairDecisionBody, request: Request) -> Any:
    from vault import bridge_pairing as bp

    _local_only(request)
    if not bp.decide(body.request_id, body.allow):
        raise HTTPException(status_code=404, detail={"error": "no such pending request"})
    return {"ok": True}


@app.get("/v1/bridge/status")
def bridge_status(request: Request) -> Any:
    from vault import bridge_pairing as bp

    _local_only(request)
    return bp.summary()


@app.put("/v1/bridge/mode")
def bridge_set_mode(body: PairModeBody, request: Request) -> Any:
    from vault import bridge_pairing as bp

    _local_only(request)
    return {"mode": bp.set_mode(body.mode)}


@app.post("/v1/bridge/revoke")
def bridge_revoke(request: Request) -> Any:
    from vault import bridge_pairing as bp

    _local_only(request)
    return {"revoked": bp.revoke_all()}

_FEEDS_WEB = _ROOT / "feeds" / "web"
if _FEEDS_WEB.is_dir():
    app.mount("/ui/feeds", StaticFiles(directory=str(_FEEDS_WEB), html=True), name="feeds-ui")

# The web app (webapp/, React + Vite). Built files live in webapp/dist and are served same-origin at /app,
# so the browser-pairing guard treats it as the Vault's own page.
_WEBAPP = _ROOT / "webapp" / "dist"
if _WEBAPP.is_dir():
    app.mount("/app", StaticFiles(directory=str(_WEBAPP), html=True), name="webapp")

# The web app shows text from outside (feeds, transcripts, model output) on the origin that can call the Vault API,
# so a script or a loaded image there would be as powerful as the Vault itself. Lock the page down: own scripts and
# styles only, no remote images or frames, no framing of the page, no referrer.
_APP_SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; "
        "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'; object-src 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
}


@app.middleware("http")
async def _web_app_security_headers(request: Request, call_next):
    response = await call_next(request)
    if request.url.path == "/app" or request.url.path.startswith("/app/"):
        for name, value in _APP_SECURITY_HEADERS.items():
            response.headers[name] = value
    return response


_LANDING_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <title>PowerCore Vault</title>
  <link rel="icon" href="/favicon.ico" type="image/x-icon" />
  <style>
    :root { --bg:#0a0a0b; --fg:#f4f4f5; --muted:#a1a1aa; --accent:#22d3ee; --chrome:#2a2a30; }
    body { margin:0; font-family:Inter,"DM Sans",Roboto,system-ui,sans-serif; background:var(--bg); color:var(--fg);
      min-height:100vh; display:flex; align-items:center; justify-content:center; }
    main { border:1px solid var(--chrome); padding:24px 28px; max-width:420px; }
    h1 { margin:0 0 8px; font-size:18px; display:flex; align-items:center; gap:10px; }
    h1 img { width:28px; height:28px; }
    p { margin:0 0 12px; color:var(--muted); font-size:13px; line-height:1.4; }
    a { color:var(--accent); }
    code { font-size:12px; color:var(--fg); }
    ul { margin:0; padding-left:18px; font-size:13px; color:var(--muted); }
    li { margin:4px 0; }
  </style>
</head>
<body>
  <main>
    <h1><img src="/brand/icon-32.png" alt="" /> PowerCore Vault</h1>
    <p>Local daemon is running. Use the system-tray <strong>PowerCore Hub</strong> for day-to-day control.</p>
    <ul>
      <li><a href="/health">/health</a></li>
      <li><a href="/docs">/docs</a> (OpenAPI)</li>
      <li><a href="/v1/entitlements">/v1/entitlements</a></li>
      <li><a href="/v1/products/shelf">/v1/products/shelf</a></li>
      <li><a href="/v1/rotator/entitlement">/v1/rotator/entitlement</a></li>
      <li><a href="/v1/quickask/providers">/v1/quickask/providers</a> (free Single)</li>
      <li><a href="/v1/quickask/prefs">/v1/quickask/prefs</a> (free prompt/sticky prefs)</li>
      <li><a href="/v1/chat/history">/v1/chat/history</a> (free shared chat history)</li>
      <li><a href="/v1/chat/history/export-all">/v1/chat/history/export-all</a> (zip all chats as markdown)</li>
      <li><a href="/v1/chat/ui">/v1/chat/ui</a> (free shared chat UI prefs — Show thinking, sash sizes, upsell cadence)</li>
      <li><a href="/v1/upsell/toast">/v1/upsell/toast</a> (slow-cadence product tips)</li>
      <li><a href="/v1/secrets">/v1/secrets</a></li>
    </ul>
    <p style="margin-top:16px"><code>Start.ps1</code> · <code>py -3.13 tray\\vault_tray.py</code></p>
  </main>
</body>
</html>
"""

_BRAND_DIR = _ROOT / "design" / "brand"


@app.get("/", response_class=HTMLResponse)
def landing() -> str:
    return _LANDING_HTML


@app.get("/favicon.ico")
def favicon():
    ico = _BRAND_DIR / "favicon.ico"
    if ico.is_file():
        return FileResponse(ico, media_type="image/x-icon")
    png = _BRAND_DIR / "icon-32.png"
    if png.is_file():
        return FileResponse(png, media_type="image/png")
    return Response(status_code=404)


@app.get("/brand/{name}")
def brand_asset(name: str):
    # Allow only known brand filenames (no path traversal)
    allowed = {
        "favicon.ico",
        "hub.ico",
        "vault.ico",
        "logo-mark.png",
        "icon-16.png",
        "icon-24.png",
        "icon-32.png",
        "icon-48.png",
        "icon-64.png",
        "icon-128.png",
        "icon-256.png",
        "vault-256.png",
        "pc-notes.ico",
        "prompt-library.ico",
    }
    if name not in allowed:
        raise HTTPException(status_code=404, detail="not found")
    path = _BRAND_DIR / name
    if not path.is_file():
        raise HTTPException(status_code=404, detail="not found")
    media = "image/x-icon" if name.endswith(".ico") else "image/png"
    return FileResponse(path, media_type=media)


class CaptureBody(BaseModel):
    value: str | None = Field(None, max_length=8000)
    snippet: str | None = Field(
        None,
        max_length=32000,
        description="curl / python / typescript / env paste; key is extracted, snippet is not stored",
    )
    key: str | None = Field(None, max_length=128)
    project: str = Field("default", max_length=64)
    secret_type: Literal["api_key", "endpoint", "public", "note"] = "api_key"
    page_url: str | None = Field(None, max_length=2048)
    tags: list[str] | None = None
    description: str | None = Field(None, max_length=2000)
    endpoint: str | None = Field(None, max_length=2048)
    secret: str | None = Field(
        None,
        max_length=32000,
        description="Optional paired sibling secret on the same card (not the primary API value)",
    )
    fields: list[dict[str, Any]] | None = Field(
        None,
        max_length=64,
        description="Additive card rows [{kind: api|secret|endpoint, label, value}]; secret bodies are not stored here",
    )
    extra_secrets: list[str] | None = Field(
        None,
        max_length=16,
        description="Bodies for secret rows 2..N (row 1 is `secret`); stored encrypted, never in fields",
    )
    model: str | None = Field(None, max_length=256)
    overwrite: bool = False
    allow_value_duplicate: bool = False
    auto_project: bool = False
    org: str | None = Field(
        None,
        max_length=64,
        description="Organization slug for org-site-kind fallback names (Hub organizationName)",
    )


class UpdateSecretBody(BaseModel):
    value: str | None = Field(None, min_length=1, max_length=32000)
    key: str | None = Field(None, max_length=128)
    project: str | None = Field(None, max_length=64)
    secret_type: Literal["api_key", "endpoint", "public", "note"] | None = None
    page_url: str | None = Field(None, max_length=2048)
    tags: list[str] | None = None
    description: str | None = Field(None, max_length=2000)
    endpoint: str | None = Field(None, max_length=2048)
    secret: str | None = Field(
        None,
        max_length=32000,
        description="Paired sibling; empty string clears. Omit to leave unchanged.",
    )
    fields: list[dict[str, Any]] | None = Field(
        None,
        max_length=64,
        description="Full replacement of additive card rows; omit to leave unchanged",
    )
    extra_secrets: list[str] | None = Field(
        None,
        max_length=16,
        description="Bodies for secret rows 2..N; omit to leave unchanged, [] clears",
    )
    model: str | None = Field(None, max_length=256)
    overwrite: bool = False
    allow_value_duplicate: bool = False


class SuggestBody(BaseModel):
    value: str = Field(..., min_length=1, max_length=8000)
    page_url: str | None = None
    secret_type: Literal["api_key", "endpoint", "public", "note"] = "api_key"
    key: str | None = Field(None, max_length=128)
    endpoint: str | None = Field(None, max_length=2048)
    org: str | None = Field(None, max_length=64)
    kind: str | None = Field(None, max_length=32)


class ParseSnippetBody(BaseModel):
    snippet: str = Field(..., min_length=1, max_length=32000)


class ScanEnvBody(BaseModel):
    content: str = Field(..., min_length=1, max_length=512_000)
    default_project: str = Field("default", max_length=64)
    with_dedupe: bool = True
    vault_kind: str | None = Field(None, max_length=32)


class ImportEnvBody(BaseModel):
    content: str = Field(..., min_length=1, max_length=512_000)
    project: str | None = Field(None, max_length=64)
    keys: list[str] | None = None
    overwrite: bool = True
    allow_value_duplicate: bool = True
    dry_run: bool = False
    skip_identical: bool = True
    vault_kind: str | None = Field(None, max_length=32)
    source_label: str = Field(".env", max_length=256)


class CreateVaultBody(BaseModel):
    name: str = Field(..., min_length=1, max_length=64)
    label: str | None = Field(None, max_length=128)
    kind: str = Field("general", max_length=32)


class StickyBody(BaseModel):
    provider: str = Field("", max_length=128)
    model_id: str | None = Field(None, max_length=256)


class FavoritesBody(BaseModel):
    favorites: dict[str, list[str]] = Field(default_factory=dict)


class InstructionSetBody(BaseModel):
    id: str | None = Field(None, max_length=64)
    label: str | None = Field(None, max_length=48)
    custom_instructions: str | None = Field(None, max_length=8000)
    system_prompt_override: str | None = Field(None, max_length=16000)
    when_hints: list[Annotated[str, Field(min_length=1, max_length=160)]] | None = Field(
        None, max_length=3
    )
    domains: list[Annotated[str, Field(min_length=1, max_length=32)]] | None = Field(
        None, max_length=8
    )
    stats: dict[str, Any] | None = None


class PrefsBody(BaseModel):
    # Optional patch field: omitted is excluded, explicit null is invalid.
    auto_task_aware: StrictBool = False
    route_mode: Literal["auto", "fixed"] | None = None
    fixed_provider: str | None = Field(None, max_length=128)
    fixed_model_id: str | None = Field(None, max_length=256)
    fallback_to_auto: bool | None = None
    custom_instructions: str | None = Field(None, max_length=8000)
    system_prompt_override: str | None = Field(None, max_length=16000)
    instruction_sets: list[InstructionSetBody] | None = Field(None, max_length=12)
    instruction_set_index: int | None = Field(None, ge=0, le=11)
    instruction_set_routing: StrictBool | None = None
    instruction_set_pick: Literal["sticky", "decide"] | None = None
    instruction_set_min_confidence: float | None = Field(None, ge=0.0, le=1.0)
    instruction_set_shadow: StrictBool | None = None
    instruction_set_live: StrictBool | None = None
    instruction_set_suggest: StrictBool | None = None
    # Phase 9 health ledger knobs (vault/rotator/prefs.py)
    health_ranking: bool | None = None
    max_auto_hops: int | None = Field(None, ge=0, le=50)
    hop_timeout_s: float | None = Field(None, gt=0, le=600)
    hop_connect_timeout_s: float | None = Field(None, gt=0, le=120)
    provider_max_concurrency: int | None = Field(None, ge=0, le=64)
    provider_concurrency: dict[str, int] | None = None
    rate_limit_retry: bool | None = None
    auto_sticky: bool | None = None
    light_probe: bool | None = None
    # Auto routing only; an explicit fixed route / lane pin / sticky can still use an excluded provider.
    auto_exclude_providers: list[Annotated[str, Field(min_length=1, max_length=128)]] | None = Field(None, max_length=64)
    auto_skip_image_models: StrictBool | None = None
    # Opt-in local CLIs on the user's own sign-in (vault/rotator/cli_agents.py PROVIDERS).
    cli_providers: list[Annotated[str, Field(min_length=1, max_length=32)]] | None = Field(None, max_length=16)
    # Vincent phase routing (plan|grind|verify) — separate from Desk auto_task_aware.
    phase_routing: StrictBool | None = None
    phase_providers: dict[str, list[Annotated[str, Field(min_length=1, max_length=128)]]] | None = None
    phase_pick: Literal["order", "decide"] | None = None
    phase_decide_cap: int | None = Field(None, ge=2, le=32)
    content_route: StrictBool | None = None
    content_route_threshold: float | None = Field(None, ge=0.0, le=1.0)
    decide_provider: str | None = Field(None, max_length=64)
    # Combo scoring / variants (shadow-first; see vault/rotator/prefs.py)
    combo_scoring: StrictBool | None = None
    combo_shadow: StrictBool | None = None
    auto_variant: str | None = Field(None, max_length=64)
    exploration_rate: float | None = Field(None, ge=0.0, le=1.0)


class LlmIngestBody(BaseModel):
    """Paste an LLM API key into Vault for Rotator Auto (Phase 0c)."""

    value: str = Field(..., min_length=1, max_length=8192)
    key_name: str | None = Field(None, max_length=256)
    page_url: str | None = Field(None, max_length=2048)
    endpoint: str | None = Field(None, max_length=2048)
    project: str | None = Field(None, max_length=128)
    use_for_auto: bool = True
    set_as_sticky: bool = False
    set_as_fixed: bool = False
    model_id: str | None = Field(None, max_length=256)
    preview_only: bool = False


class PanelPreviewBody(BaseModel):
    """Explicit supplied R5 evidence only; API work cap, no profile defaults."""

    model_config = ConfigDict(extra="forbid")
    seats: dict[str, Any]
    provenance: dict[str, Any]
    search_bound: Annotated[int, Field(strict=True, gt=0, le=100000)] = 100000


async def _panel_preview_finite_json(request: Request) -> None:
    """Route-local check before field validation can echo NaN/Inf into a 422.

    Request JSON is already parsed/cached by the framework. Scan supplied data
    only; no profile or service access. This also catches overflowing literals
    such as 1e999. Unexpected programming exceptions are not swallowed.
    """
    if not await request.body():
        return  # Preserve framework missing-body 422.
    try:
        pending = [await request.json()]
    except JSONDecodeError:
        return  # Framework handles invalid JSON/non-JSON body shape as 422.
    while pending:
        value = pending.pop()
        if isinstance(value, float) and not math.isfinite(value):
            raise HTTPException(status_code=400, detail={
                "error": "invalid_panel_preview_input",
                "message": "Non-finite JSON numbers are not allowed."})
        if isinstance(value, dict):
            pending.extend(value.values())
        elif isinstance(value, list):
            pending.extend(value)


class ProbeBody(BaseModel):
    providers: list[str] = Field(default_factory=list)
    all: bool = False
    stale_only: bool = False
    listing: bool = True


class AskBody(BaseModel):
    messages: list[dict[str, Any]] = Field(default_factory=list)
    route_override: dict[str, Any] | None = None



class ImageBody(BaseModel):
    """Gemini / Nano Banana stills — separate from text ask (Auto never picks image hops)."""

    prompt: str = Field(..., min_length=1, max_length=8000)
    provider: str | None = Field(None, max_length=128)
    model_id: str | None = Field(None, max_length=256)
    stem: str | None = Field(None, max_length=64)

class McpCallBody(BaseModel):
    server: str = Field(..., min_length=1, max_length=128)
    tool: str = Field(..., min_length=1, max_length=256)
    arguments: dict[str, Any] | None = None
    confirmed: StrictBool = False


class QuickAskBody(BaseModel):
    messages: list[dict[str, Any]] = Field(default_factory=list)
    provider: str = Field(..., min_length=1, max_length=128)
    model_id: str | None = Field(None, max_length=256)


class QuickAskPrefsBody(BaseModel):
    """Prompt + sticky fields shared with Vault Vincent (ungated for free Hub)."""

    route_mode: Literal["auto", "fixed"] | None = None
    fixed_provider: str | None = Field(None, max_length=128)
    fixed_model_id: str | None = Field(None, max_length=256)
    custom_instructions: str | None = Field(None, max_length=8000)
    system_prompt_override: str | None = Field(None, max_length=16000)
    instruction_sets: list[InstructionSetBody] | None = Field(None, max_length=12)
    instruction_set_index: int | None = Field(None, ge=0, le=11)
    instruction_set_routing: StrictBool | None = None
    instruction_set_pick: Literal["sticky", "decide"] | None = None
    instruction_set_min_confidence: float | None = Field(None, ge=0.0, le=1.0)
    instruction_set_shadow: StrictBool | None = None
    instruction_set_live: StrictBool | None = None
    instruction_set_suggest: StrictBool | None = None
    phase_routing: StrictBool | None = None
    content_route: StrictBool | None = None
    content_route_threshold: float | None = Field(None, ge=0.0, le=1.0)
    decide_provider: str | None = Field(None, max_length=64)


class ShowVaultBody(BaseModel):
    tab: str | None = Field(None, max_length=64)


class UpsellToastsPatch(BaseModel):
    enabled: bool | None = None
    interval_ms: int | None = Field(None, ge=60_000, le=86_400_000)
    warmup_ms: int | None = Field(None, ge=0, le=3_600_000)
    duration_ms: int | None = Field(None, ge=1500, le=60_000)
    index: int | None = Field(None, ge=0)
    last_shown_at: str | None = None
    snooze_until: str | None = None


class ChatUiPrefsBody(BaseModel):
    """Only the field Hub actually needs to touch — history_width/composer_height
    are Vault Tk sash geometry, not something a browser side panel sets.
    """

    show_thinking: bool | None = None
    upsell_toasts: UpsellToastsPatch | None = None


class ChatHistoryUpsertBody(BaseModel):
    """Thin HTTP wrapper over chat_contract.history — same shared file Vault
    Vincent (Tk) and PC-Notes already read/write directly on-disk. Free/ungated:
    Hub has no Rotator SKU, same as /v1/quickask/*.
    """

    title: str | None = Field(None, max_length=200)
    messages: list[dict[str, Any]] = Field(default_factory=list)
    source: str | None = Field(None, max_length=32)
    lastProvider: str | None = Field(None, max_length=128)
    lastModel: str | None = Field(None, max_length=256)


def _rotator_locked_response() -> JSONResponse:
    return JSONResponse(
        status_code=402,
        content={"error": "rotator_locked", "upsell": ROTATOR_UPSELL_URL},
    )


def _require_rotator() -> JSONResponse | None:
    if not rotator_owned():
        return _rotator_locked_response()
    return None


def _sanitize_failover_entry(entry: str) -> str:
    text = _SECRETISH_RE.sub("[redacted]", str(entry))
    if len(text) > _FAILOVER_LOG_MAX:
        return text[: _FAILOVER_LOG_MAX - 3] + "..."
    return text


def _sanitize_failover_log(entries: list[Any] | None) -> list[str]:
    return [_sanitize_failover_entry(e) for e in (entries or [])]


@app.get("/health")
def health() -> dict[str, Any]:
    return {"status": "ok", "home": str(powercore_root())}


@app.post("/v1/secrets/suggest")
def suggest(body: SuggestBody) -> dict[str, Any]:
    suggested_key = suggest_key(
        value=body.value,
        page_url=body.page_url or "",
        org=body.org or "powercore",
        kind=body.kind,
    )
    return {
        "suggested_key": suggested_key,
        "suggested_project": suggest_project(
            value=body.value,
            key_name=body.key or suggested_key or "",
            endpoint=body.endpoint or "",
            page_url=body.page_url or "",
        ),
        "looks_like_secret": looks_like_secret(body.value, secret_type=body.secret_type),
    }


@app.post("/v1/secrets/parse_snippet")
def parse_snippet(body: ParseSnippetBody) -> dict[str, Any]:
    """Extract API key from curl/SDK paste. Does not store anything."""
    parsed = parse_secret_snippet(body.snippet)
    out = parsed.to_public_dict()
    if parsed.ok and parsed.value:
        sk = parsed.suggested_key or suggest_key(
            value=parsed.value, page_url=parsed.endpoint or ""
        )
        out["suggested_key"] = sk
        out["suggested_project"] = suggest_project(
            value=parsed.value,
            key_name=sk or "",
            endpoint=parsed.endpoint or "",
            page_url=parsed.endpoint or "",
        )
    return out


@app.post("/v1/secrets/scan_env")
def scan_env(body: ScanEnvBody) -> dict[str, Any]:
    """Scan a .env document; return keep/skip candidates (values masked)."""
    return service.scan_env(
        body.content,
        default_project=body.default_project,
        with_dedupe=body.with_dedupe,
        vault_kind=body.vault_kind,
    )


@app.post("/v1/secrets/import_env")
def import_env(body: ImportEnvBody) -> dict[str, Any]:
    """Import secret-shaped keys from .env content into Vault (file body not stored)."""
    return service.import_env(
        body.content,
        project=body.project,
        keys=body.keys,
        overwrite=body.overwrite,
        allow_value_duplicate=body.allow_value_duplicate,
        dry_run=body.dry_run,
        source_label=body.source_label,
        skip_identical=body.skip_identical,
        vault_kind=body.vault_kind,
    )


@app.get("/v1/vaults")
def list_vaults() -> dict[str, Any]:
    """Named vaults (project buckets) the operator can page between."""
    return service.list_vaults()


@app.post("/v1/vaults")
def create_vault(body: CreateVaultBody) -> dict[str, Any]:
    return service.create_vault(body.name, label=body.label, kind=body.kind)


@app.delete("/v1/vaults/{name}")
def delete_vault(name: str, force: bool = False) -> dict[str, Any]:
    result = service.delete_vault(name, force=force)
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result)
    return result


def _conflict_or_error(result: dict[str, Any]) -> None:
    err = result.get("error")
    if err in ("overwrite_required", "value_duplicate"):
        raise HTTPException(status_code=409, detail=result)
    raise HTTPException(status_code=400, detail=result)


@app.post("/v1/secrets/capture")
def capture(body: CaptureBody) -> dict[str, Any]:
    if not (body.value or "").strip() and not (body.snippet or "").strip():
        raise HTTPException(status_code=400, detail={"ok": False, "error": "empty_value"})
    result = service.capture_secret(
        value=body.value,
        snippet=body.snippet,
        key=body.key,
        project=body.project,
        secret_type=body.secret_type,
        page_url=body.page_url,
        tags=body.tags,
        description=body.description,
        endpoint=body.endpoint,
        secret=body.secret,
        fields=body.fields,
        extra_secrets=body.extra_secrets,
        model=body.model,
        require_looks_like=(body.secret_type == "api_key"),
        overwrite=body.overwrite,
        allow_value_duplicate=body.allow_value_duplicate,
        auto_project=body.auto_project,
        org=body.org,
    )
    if not result.get("ok"):
        _conflict_or_error(result)
    return result


@app.get("/v1/secrets")
def list_secrets(project: str | None = None) -> dict[str, Any]:
    return {"secrets": service.list_secrets(project=project)}


@app.patch("/v1/secrets/{secret_id}")
def update_secret(secret_id: str, body: UpdateSecretBody) -> dict[str, Any]:
    result = service.update_secret(
        secret_id,
        value=body.value,
        key=body.key,
        project=body.project,
        secret_type=body.secret_type,
        tags=body.tags,
        page_url=body.page_url,
        description=body.description,
        endpoint=body.endpoint,
        secret=body.secret,
        fields=body.fields,
        extra_secrets=body.extra_secrets,
        model=body.model,
        overwrite=body.overwrite,
        allow_value_duplicate=body.allow_value_duplicate,
    )
    if not result.get("ok"):
        code = 404 if result.get("error") == "not_found" else None
        if result.get("error") in ("overwrite_required", "value_duplicate"):
            raise HTTPException(status_code=409, detail=result)
        if code:
            raise HTTPException(status_code=code, detail=result)
        raise HTTPException(status_code=400, detail=result)
    return result


@app.delete("/v1/secrets/{secret_id}")
def delete_secret(secret_id: str) -> dict[str, Any]:
    result = service.delete_secret(secret_id)
    if not result.get("ok"):
        raise HTTPException(status_code=404, detail=result)
    return result


@app.post("/v1/secrets/{secret_id}/reveal")
def reveal(secret_id: str) -> dict[str, Any]:
    result = service.reveal_secret(secret_id)
    if not result.get("ok"):
        raise HTTPException(status_code=404 if result.get("error") == "not_found" else 400, detail=result)
    return result


@app.post("/v1/secrets/{secret_id}/test")
def test_secret(secret_id: str) -> dict[str, Any]:
    result = service.test_secret(secret_id)
    if result.get("error") == "not_found":
        raise HTTPException(status_code=404, detail=result)
    if result.get("error") == "secret_body_missing":
        raise HTTPException(status_code=400, detail=result)
    return result


@app.post("/v1/secrets/{secret_id}/rotate")
def rotate_secret(secret_id: str) -> dict[str, Any]:
    """Remote mint+revoke when supported (v1: OpenRouter Management API)."""
    result = service.rotate_secret(secret_id)
    if result.get("error") == "not_found":
        raise HTTPException(status_code=404, detail=result)
    if result.get("error") == "secret_body_missing":
        raise HTTPException(status_code=400, detail=result)
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result)
    return result


# --- Sponsor Links (affiliate / referral URLs — not CredMan secrets) ---



@app.get("/v1/entitlements")
def get_entitlements() -> dict[str, Any]:
    snap = entitlements.load_entitlements()
    return {
        "license_id": snap.license_id,
        "owned": snap.list_owned(),
        "products": [
            {
                "product_id": p.product_id,
                "owned": p.owned,
                "source": p.source,
                "suite_id": p.suite_id,
            }
            for p in snap.products.values()
        ],
        "suites": [{"suite_id": sid, "product_ids": pids} for sid, pids in snap.suites.items()],
    }






class GrantLocalBody(BaseModel):
    product_id: str = Field(..., min_length=1)


@app.post("/v1/entitlements/grant-local")
def grant_local_entitlement(body: GrantLocalBody) -> dict[str, Any]:
    """Activate a pre-store local SKU (e.g. Threat Monitor) without store checkout.

    Localhost-only daemon — Hub Activate calls this, then enables the in-Hub module.
    """
    from vault.local_activate import can_local_activate, try_local_activate

    pid = (body.product_id or "").strip()
    if not can_local_activate(pid):
        raise HTTPException(status_code=400, detail="product is not local-activate")
    snap = try_local_activate(pid)
    if snap is None:
        raise HTTPException(status_code=400, detail="grant failed")
    return {"ok": True, "product_id": pid, "owned": snap.list_owned()}


@app.get("/v1/products/shelf")
def get_products_shelf() -> dict[str, Any]:
    """Products (full shelf) + legacy installed/licensed/expand for Vault Settings."""
    return build_shelf(use_network=True)


@app.post("/v1/open/{product_id}")
def open_product(product_id: str) -> dict[str, Any]:
    from vault.store_catalog import product_store_url_for_id

    # Operator mode: Open without Activate when the app is on disk / launchable.
    if not entitlements.owned(product_id) and not entitlements.dev_mode():
        return {
            "ok": False,
            "error": "not_owned",
            "store_url": product_store_url_for_id(product_id),
        }
    launched = _try_launch(product_id)
    return {"ok": True, "product_id": product_id, "launched": launched}


# --- Vincent Single (free; no Rotator ownership) ---


@app.get("/v1/quickask/providers")
def quickask_providers() -> dict[str, Any]:
    from vault import quickask as qa

    rows = qa.list_providers()
    return {
        "providers": rows,
        "llm_key_count": len(rows),
        "rotator_upsell": qa.ROTATOR_UPSELL_URL,
        "note": "OpenAI-compatible providers only; Anthropic/Gemini not yet in free Vincent.",
    }


@app.post("/v1/quickask/ask")
def quickask_ask_route(body: QuickAskBody) -> Any:
    from vault import quickask as qa

    result = qa.ask_single(
        body.messages,
        provider=body.provider,
        model_id=body.model_id,
    )
    out = dict(result)
    out["failover_log"] = _sanitize_failover_log(out.get("failover_log"))
    return out


@app.get("/v1/quickask/prefs")
def quickask_get_prefs() -> dict[str, Any]:
    """Same rotator prefs file Vault gear uses — free, no Rotator SKU required.

    Compose on Send already reads custom_instructions / system_prompt_override
    from this store; Hub and other free Vincent surfaces edit them here so
    prompt prefs are not reinvented per app.
    """
    return {"prefs": get_prefs()}


@app.put("/v1/quickask/prefs")
def quickask_put_prefs(body: QuickAskPrefsBody) -> Any:
    patch = body.model_dump(exclude_unset=True)
    try:
        prefs = set_prefs(patch)
    except TypeError as e:
        raise HTTPException(status_code=400, detail={"error": str(e)}) from e
    return {"prefs": prefs}


# --- Shared chat history (free; same file Vault Tk / PC-Notes use) ---------


def _find_history_chat(state: dict[str, Any], chat_id: str) -> dict[str, Any] | None:
    for chat in state.get("chats") or []:
        if chat.get("id") == chat_id:
            return chat
    return None


@app.get("/v1/chat/history")
def chat_history_list() -> dict[str, Any]:
    state = chat_history.load_history()
    summaries = chat_summaries_from_state(state)
    active, archived = split_active_and_archived(summaries)
    return {
        "activeChatId": state.get("activeChatId"),
        "buckets": group_chats_by_recency(active),
        "archived": archived,
    }


@app.get("/v1/chat/history/search")
def chat_history_search(q: str = "", limit: int = 40) -> dict[str, Any]:
    """Find previous chats by title/body overlap (shared Hub + Vincent history)."""
    state = chat_history.load_history()
    hits = chat_history.search_chats(state, q, limit=max(1, min(int(limit or 40), 100)))
    return {"query": q, "chats": hits}


@app.get("/v1/chat/history/export-all")
def chat_history_export_all() -> Response:
    """Zip every shared chat as markdown (active + archived). Hub Settings Export all."""
    from datetime import datetime, timezone

    state = chat_history.load_history()
    chats = state.get("chats") or []
    if not chats:
        raise HTTPException(status_code=404, detail={"error": "empty"})
    payload = chat_history.build_chats_export_zip(state)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    filename = f"powercore-chats-{stamp}.zip"
    return Response(
        content=payload,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.get("/v1/chat/history/{chat_id}")
def chat_history_get(chat_id: str) -> dict[str, Any]:
    state = chat_history.load_history()
    chat = _find_history_chat(state, chat_id)
    if chat is None:
        raise HTTPException(status_code=404, detail={"error": "not_found"})
    return {"chat": chat}


@app.put("/v1/chat/history/{chat_id}")
def chat_history_upsert(chat_id: str, body: ChatHistoryUpsertBody) -> dict[str, Any]:
    state = chat_history.load_history()
    existing = _find_history_chat(state, chat_id) or {}
    chat: dict[str, Any] = {
        "id": chat_id,
        "messages": body.messages,
        "createdAt": existing.get("createdAt"),
        "source": body.source or existing.get("source") or "hub",
    }
    title = body.title or existing.get("title")
    if title:
        chat["title"] = title
    if existing.get("archived"):
        chat["archived"] = True
    provider = body.lastProvider or existing.get("lastProvider")
    if provider:
        chat["lastProvider"] = provider
    model = body.lastModel or existing.get("lastModel")
    if model:
        chat["lastModel"] = model
    state = chat_history.upsert_chat(state, chat)
    state = chat_history.enforce_cap(state)
    chat_history.save_history(state)
    return {"chat": _find_history_chat(state, chat_id)}


@app.post("/v1/chat/history/{chat_id}/archive")
def chat_history_archive(chat_id: str) -> dict[str, Any]:
    state = chat_history.load_history()
    if _find_history_chat(state, chat_id) is None:
        raise HTTPException(status_code=404, detail={"error": "not_found"})
    state = chat_history.archive_chat(state, chat_id)
    chat_history.save_history(state)
    return {"ok": True}


@app.post("/v1/chat/history/{chat_id}/unarchive")
def chat_history_unarchive(chat_id: str) -> dict[str, Any]:
    state = chat_history.load_history()
    if _find_history_chat(state, chat_id) is None:
        raise HTTPException(status_code=404, detail={"error": "not_found"})
    state = chat_history.unarchive_chat(state, chat_id)
    chat_history.save_history(state)
    return {"ok": True}


@app.delete("/v1/chat/history/{chat_id}")
def chat_history_delete(chat_id: str) -> dict[str, Any]:
    state = chat_history.load_history()
    if _find_history_chat(state, chat_id) is None:
        raise HTTPException(status_code=404, detail={"error": "not_found"})
    state = chat_history.delete_chat(state, chat_id)
    chat_history.save_history(state)
    return {"ok": True, "activeChatId": state.get("activeChatId")}


@app.get("/v1/chat/history/{chat_id}/export")
def chat_history_export(chat_id: str) -> dict[str, Any]:
    state = chat_history.load_history()
    chat = _find_history_chat(state, chat_id)
    if chat is None:
        raise HTTPException(status_code=404, detail={"error": "not_found"})
    markdown = chat_history.format_chat_markdown(chat)
    safe = chat_history.export_basename_for_chat(chat)
    return {"filename": f"{safe}.md", "markdown": markdown}


@app.get("/v1/chat/ui")
def chat_ui_get() -> dict[str, Any]:
    return {"prefs": load_chat_ui_prefs()}


@app.put("/v1/chat/ui")
def chat_ui_put(body: ChatUiPrefsBody) -> dict[str, Any]:
    patch = body.model_dump(exclude_unset=True, exclude_none=True)
    save_chat_ui_prefs(patch)
    return {"prefs": load_chat_ui_prefs()}


class UpsellToastQuery(BaseModel):
    surface: str = Field("hub", max_length=32)
    owned: list[str] = Field(default_factory=list, max_length=64)
    warmed: bool = True
    force: bool = False


class UpsellToastAckBody(BaseModel):
    toast_id: str | None = Field(None, max_length=64)
    surface: str = Field("hub", max_length=32)
    owned: list[str] = Field(default_factory=list, max_length=64)
    action: Literal["shown", "dismiss", "snooze"] = "shown"
    snooze_hours: float | None = Field(None, ge=1.0, le=168.0)


@app.get("/v1/upsell/toast")
def upsell_toast_next(
    surface: str = "hub",
    owned: str = "",
    warmed: bool = True,
    force: bool = False,
) -> dict[str, Any]:
    """Slow-cadence product tip (PX-075). Free; one toast when due."""
    from chat_contract.upsell_toasts import load_catalog, pick_next_toast

    prefs = load_chat_ui_prefs()
    state = prefs.get("upsell_toasts") or {}
    owned_list = [p.strip() for p in owned.split(",") if p.strip()][:64]
    cat = load_catalog()
    toast = pick_next_toast(
        state,
        surface=(surface or "hub").strip()[:32] or "hub",
        owned=owned_list,
        catalog=cat,
        warmed=bool(warmed),
        force=bool(force),
    )
    defaults = cat.get("defaults") if isinstance(cat.get("defaults"), dict) else {}
    return {
        "toast": toast,
        "state": state,
        "duration_ms": int((state or {}).get("duration_ms") or defaults.get("duration_ms") or 9000),
        "warmup_ms": int((state or {}).get("warmup_ms") or defaults.get("warmup_ms") or 120000),
        "interval_ms": int((state or {}).get("interval_ms") or defaults.get("interval_ms") or 2700000),
    }


@app.post("/v1/upsell/toast/ack")
def upsell_toast_ack(body: UpsellToastAckBody) -> dict[str, Any]:
    from chat_contract.upsell_toasts import advance_upsell_state, snooze_upsell_state

    prefs = load_chat_ui_prefs()
    state = dict(prefs.get("upsell_toasts") or {})
    owned = [str(x).strip() for x in (body.owned or []) if str(x).strip()][:64]
    surface = (body.surface or "hub").strip()[:32] or "hub"
    if body.action in ("snooze", "dismiss"):
        state = snooze_upsell_state(state, hours=float(body.snooze_hours or 24.0))
        # Cycle past this tip so the next due slot is a different product.
        state = advance_upsell_state(
            state,
            toast_id=body.toast_id,
            surface=surface,
            owned=owned,
        )
    else:
        state = advance_upsell_state(
            state,
            toast_id=body.toast_id,
            surface=surface,
            owned=owned,
        )
    save_chat_ui_prefs({"upsell_toasts": state})
    return {"ok": True, "state": load_chat_ui_prefs().get("upsell_toasts")}


# --- Rotator (gated by product_id: rotator; entitlement probe always open) ---


@app.get("/v1/rotator/entitlement")
def rotator_entitlement() -> dict[str, Any]:
    return entitlement_probe()




@app.get("/v1/rotator/models")
def rotator_models() -> Any:
    locked = _require_rotator()
    if locked is not None:
        return locked
    return {"models": list_model_rows()}



@app.get("/v1/rotator/sticky")
def rotator_get_sticky() -> Any:
    locked = _require_rotator()
    if locked is not None:
        return locked
    return {"sticky": get_sticky()}


@app.post("/v1/rotator/sticky")
def rotator_set_sticky(body: StickyBody) -> Any:
    locked = _require_rotator()
    if locked is not None:
        return locked
    provider = (body.provider or "").strip()
    if not provider:
        raise HTTPException(status_code=400, detail={"error": "provider required"})
    try:
        set_sticky(provider, body.model_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail={"error": str(e)}) from e
    return {"ok": True, "sticky": get_sticky()}


@app.post("/v1/rotator/sticky/next")
def rotator_sticky_next() -> Any:
    locked = _require_rotator()
    if locked is not None:
        return locked
    candidate = advance_sticky(list_model_rows())
    return {"ok": True, "sticky": get_sticky(), "candidate": candidate}



@app.get("/v1/rotator/favorites")
def rotator_get_favorites() -> Any:
    locked = _require_rotator()
    if locked is not None:
        return locked
    try:
        from vault.rotator.shared_prefs_sync import pull_shared_into_rotator

        _prefs, favs = pull_shared_into_rotator()
        return {"favorites": favs}
    except Exception:
        return {"favorites": get_favorites()}


@app.put("/v1/rotator/favorites")
def rotator_put_favorites(body: FavoritesBody) -> Any:
    locked = _require_rotator()
    if locked is not None:
        return locked
    try:
        favs = set_favorites(body.favorites)
    except TypeError as e:
        raise HTTPException(status_code=400, detail={"error": str(e)}) from e
    return {"favorites": favs}


@app.get("/v1/rotator/prefs")
def rotator_get_prefs() -> Any:
    locked = _require_rotator()
    if locked is not None:
        return locked
    try:
        from vault.rotator.shared_prefs_sync import pull_shared_sticky_into_rotator

        pull_shared_sticky_into_rotator()
    except Exception:
        pass
    return {"prefs": get_prefs()}


@app.put("/v1/rotator/prefs")
def rotator_put_prefs(body: PrefsBody) -> Any:
    locked = _require_rotator()
    if locked is not None:
        return locked
    patch = body.model_dump(exclude_unset=True)
    try:
        prefs = set_prefs(patch)
    except TypeError as e:
        raise HTTPException(status_code=400, detail={"error": str(e)}) from e
    if "cli_providers" in patch:  # list the switched-on CLIs' models right away (fixed list, no network)
        from vault.rotator import cli_agents

        refresh_all_hops(cli_agents.hops(prefs))
    return {"prefs": prefs}


@app.get("/v1/rotator/cli")
def rotator_cli_status() -> Any:
    """Local CLI agents: installed / signed in / switched on. Sends no prompt."""
    locked = _require_rotator()
    if locked is not None:
        return locked
    from vault.rotator import cli_agents

    on = set(cli_agents.enabled_providers(get_prefs()))
    return {"cli": [{**row, "enabled": row["provider"] in on} for row in cli_agents.detect()]}


@app.post("/v1/ui/focus-quick-ask")
def ui_focus_quick_ask() -> Any:
    """Ask the Vault tray to raise Vincent and focus the composer."""
    from vault.ui_focus import request_focus_quick_ask

    path = request_focus_quick_ask()
    return {"ok": True, "flag": str(path)}


@app.post("/v1/ui/show-vault")
def ui_show_vault(tab: str | None = None, body: ShowVaultBody | None = None) -> Any:
    """Ask the Vault tray to raise (or Hub will start it if no client is up).

    Optional ``tab`` (query or JSON body) deep-links into Vault:
    secrets | models | ask | feeds | products — or product ids vault / rotator / ops-feeds.
    """
    from vault.ui_focus import normalize_vault_tab, request_show_vault

    raw = tab or (body.tab if body is not None else None)
    key = normalize_vault_tab(raw)
    path = request_show_vault(tab=key or None)
    return {"ok": True, "flag": str(path), "tab": key or None}


@app.post("/v1/ui/capture-clipboard")
def ui_capture_clipboard() -> Any:
    """Ask Vault to open Add API key with the system clipboard pasted into the token field."""
    from vault.ui_focus import request_capture_clipboard

    path = request_capture_clipboard()
    return {"ok": True, "flag": str(path)}



@app.post("/v1/rotator/ask")
def rotator_ask_route(body: AskBody) -> Any:
    locked = _require_rotator()
    if locked is not None:
        return locked
    result = rotator_ask(body.messages, route_override=body.route_override)
    out = dict(result)
    out["failover_log"] = _sanitize_failover_log(out.get("failover_log"))
    return out



@app.post("/v1/rotator/ask/stream")
def rotator_ask_stream_route(body: AskBody) -> Any:
    """NDJSON token stream: delta lines, then done/error."""
    locked = _require_rotator()
    if locked is not None:
        return locked

    import json as _json

    def gen() -> Any:
        for event in rotator_ask_stream(body.messages, route_override=body.route_override):
            ev = dict(event)
            if "failover_log" in ev:
                ev["failover_log"] = _sanitize_failover_log(ev.get("failover_log"))
            yield _json.dumps(ev, ensure_ascii=False) + "\n"

    return StreamingResponse(gen(), media_type="application/x-ndjson")






def _try_launch(product_id: str) -> bool:
    """Best-effort open for known local apps. Never opens a folder in Explorer."""
    from vault.launch_product import launch_product

    return launch_product(product_id)


def main() -> None:
    import uvicorn

    ensure_dirs()
    apply_dev_entitlement_default()
    host = (os.getenv("POWERCORE_VAULT_HOST") or "127.0.0.1").strip()
    port = DEFAULT_PORT
    uvicorn.run("daemon.app:app", host=host, port=port, reload=False)


# Local-only gate LAST => outermost layer: remote / tunnelled requests are refused before any
# other middleware or router sees them. See daemon/edge_gate.py.
from daemon.edge_gate import EdgeGateMiddleware  # noqa: E402

app.add_middleware(EdgeGateMiddleware)


if __name__ == "__main__":
    main()
