"""Fail-closed local-only gate for the Vault daemon.

The Vault holds credentials, so it only answers this PC. Any request that looks like it came
through a tunnel, proxy or another host (Cloudflare edge headers, or a Host header that is not
loopback or a configured local alias) is refused with 403 before any route or middleware runs.

Local callers (Host 127.0.0.1 / localhost / ::1 / testserver) are untouched, so the tray,
Browser Hub pairing and pytest behave normally.
"""

from __future__ import annotations

import os
from typing import Any

from starlette.responses import JSONResponse

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "testserver", "testclient"})
# Headers a Cloudflare tunnel / edge adds. Local apps never send them, so their presence marks a
# request as remote even if Host were spoofed to 127.0.0.1.
_CF_HEADERS = frozenset(
    {
        b"cf-ray",
        b"cf-connecting-ip",
        b"cf-ipcountry",
        b"cf-visitor",
        b"cf-warp-tag-id",
        b"cf-access-jwt-assertion",
        b"cf-access-client-id",
    }
)


def host_name(raw: str | None) -> str:
    """Lower-cased host without port / IPv6 brackets / trailing dot."""
    h = (raw or "").strip().lower()
    if not h:
        return ""
    if h.startswith("["):
        end = h.find("]")
        return h[1:end] if end > 0 else h.strip("[]")
    if h.count(":") == 1:
        h = h.split(":", 1)[0]
    return h.rstrip(".")


def _headers(scope: dict[str, Any]) -> dict[bytes, bytes]:
    out: dict[bytes, bytes] = {}
    for k, v in scope.get("headers") or []:
        out[k.lower()] = v
    return out


def _never_local(host: str) -> bool:
    return host == "powercore.app" or host.endswith((".powercore.app", ".trycloudflare.com"))


def local_alias_hosts() -> frozenset[str]:
    """Hosts-file names for 127.0.0.1: POWERCORE_ALLOWED_HOSTS and the POWERCORE_VAULT_URL host.
    Public powercore.app / quick-tunnel names can never be aliases."""
    names: set[str] = set()
    for raw in (os.environ.get("POWERCORE_ALLOWED_HOSTS") or "").split(","):
        if raw.strip():
            names.add(host_name(raw))
    vault_url = (os.environ.get("POWERCORE_VAULT_URL") or "").strip()
    if vault_url:
        names.add(host_name(vault_url.split("://", 1)[-1].split("/", 1)[0]))
    return frozenset(n for n in names if n and not _never_local(n))


def is_remote_request(scope: dict[str, Any]) -> bool:
    hdrs = _headers(scope)
    if any(h in hdrs for h in _CF_HEADERS):
        return True
    if b"cloudflare" in hdrs.get(b"cdn-loop", b"").lower():
        return True
    host = host_name(hdrs.get(b"host", b"").decode("latin-1"))
    return bool(host) and host not in LOOPBACK_HOSTS and host not in local_alias_hosts()


class EdgeGateMiddleware:
    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        kind = scope.get("type")
        if kind not in ("http", "websocket") or not is_remote_request(scope):
            await self.app(scope, receive, send)
            return
        if kind == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        await JSONResponse(status_code=403, content={"error": "local_only"})(scope, receive, send)
