"""Vincent tray pane (chat composer, history rail, model picker)."""

from __future__ import annotations

import base64
import threading
import uuid
import webbrowser
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
except ImportError as e:
    raise SystemExit(f"tkinter required for tray UI: {e}") from e

from chat_contract import history as chat_history
from chat_contract.actions import redo_truncate
from chat_contract.history_ui import (
    chat_summaries_from_state,
    group_chats_by_recency,
    split_active_and_archived,
)
from chat_contract.thinking import ThinkingStreamParser
from chat_contract.reply_sanitize import finalize_assistant_reply
from chat_contract.ui_prefs import (
    COMPOSER_PANE_MIN as _COMPOSER_PANE_MIN,
    DEFAULT_COMPOSER_PANE_H as _DEFAULT_COMPOSER_PANE_H,
    DEFAULT_HISTORY_WIDTH as _DEFAULT_HISTORY_WIDTH,
    HISTORY_PANE_MIN as _HISTORY_PANE_MIN,
    load_chat_ui_prefs,
    save_chat_ui_prefs,
)
from tray.markdown_text import configure_markdown_tags, insert_markdown
from vault.secret_redact import redact_secrets_in_text
from tray.powercore_chrome_dropdown import PowerCoreChromeDropdown
from tray.powercore_chrome import PANEL_H_CONVERSATION, PANEL_H_LIST, PANEL_H_MESSAGE, ui_font
from tray.powercore_chrome_widgets import (
    PowerCoreChromeButton,
    PowerCoreChromeCheck,
    PowerCoreChromePanel,
    PowerCoreChromeScrollbar,
    ask_yes_no,
    bind_chrome_tooltip,
)
HttpJson = Callable[..., tuple[int, dict]]

FAVORITES_EMPTY_HINT = "Pick a provider, choose a model, then ★ to favorite"
_ROUTE_AUTO_LABEL = "Auto"
_ROUTE_AUTO_LOCKED = "Auto (Rotator)"
_MODEL_FAV_PREFIX = "★ "
_ASK_TIMEOUT_S = 60.0
# Full pool refresh walks every LLM hop; each may take ~20s on /models.
_REFRESH_TIMEOUT_S = 180.0  # also the Test budget: every provider is pinged (<= 10 s each, 4 at a time)
# Composer must fit Text + Send at Vault's default 720×640 (56–72px clipped Send).
_COMPOSER_PANEL_H = max(PANEL_H_MESSAGE, 96)
_CHAT_PANE_MIN = 280
_CONV_PANE_MIN = 120
# _COMPOSER_PANE_MIN / _HISTORY_PANE_MIN / _DEFAULT_HISTORY_WIDTH /
# _DEFAULT_COMPOSER_PANE_H now come from chat_contract.ui_prefs (import above)
# — same values, now shared with the headless daemon.

_MODEL_STATUS_OK = "✓"
_MODEL_STATUS_BAD = "✗"
_MODEL_STATUS_UNKNOWN = "·"
_MODEL_STATUS_UNTESTED = "?"
_MODEL_STICKY_MARK = "★"

# OK = chat-tested (✓ answered within 24 h · ✗ failing / cooling / stale · ? untested). The widths sum to
# ~626 px so every column, Usage included, fits the 720x640 Vault window (tests/test_vault_fit.py).
MODEL_COLUMNS: tuple[tuple[str, str, int], ...] = (
    ("ok", "OK", 44),
    ("provider", "Provider", 80),
    ("model", "Model", 88),
    ("ctx", "Ctx", 52),
    ("cost", "$/M", 56),
    ("flags", "Flags", 44),
    ("owner", "Owner", 60),
    ("stale", "Stale", 40),
    ("exhausted", "Exhausted", 64),
    ("usage", "Usage", 78),
    ("lastok", "Last used", 120),
)

STICKY_HELP = "always tried first. Auto ranks the rest by recent success"


def model_ref(provider: str, model_id: str | None) -> str:
    """Canonical provider/model_id string (empty model → provider only)."""
    p = (provider or "").strip()
    m = (str(model_id).strip() if model_id is not None else "") or ""
    if not p:
        return ""
    return f"{p}/{m}" if m else p


def sticky_ref_from(sticky: dict[str, Any] | None) -> str:
    if not sticky:
        return ""
    return model_ref(str(sticky.get("provider") or ""), sticky.get("model_id"))


def format_sticky_label(sticky: dict[str, Any] | None) -> str:
    """Footer text for the Models sticky pin; says what a pin does and what Auto does without one."""
    if not sticky or not (sticky.get("provider") or "").strip():
        return "No pin · Auto ranks providers by recent success"
    provider = str(sticky["provider"]).strip()
    mid = sticky.get("model_id")
    if mid is not None and str(mid).strip():
        return f"Pinned: {provider}/{str(mid).strip()} — {STICKY_HELP}"
    return f"Pinned: {provider} (auto-pick model) — {STICKY_HELP}"


def format_ago(iso: Any, *, now: datetime | None = None) -> str:
    """'now' / '5m ago' / '3h ago' / '2d ago' for an ISO timestamp ('' when missing or unreadable)."""
    if not iso:
        return ""
    try:
        when = datetime.fromisoformat(str(iso))
    except ValueError:
        return ""
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    secs = max(0, int(((now or datetime.now(timezone.utc)) - when).total_seconds()))
    if secs < 60:
        return "now"
    if secs < 3600:
        return f"{secs // 60}m ago"
    if secs < 86400:
        return f"{secs // 3600}h ago"
    return f"{secs // 86400}d ago"


def format_usage(row: dict[str, Any]) -> str:
    """Usage cell: the number when the provider has a usage API, 'n/a' when it documents none, else '—'."""
    rem = row.get("usage_remaining")
    if rem is not None:
        try:
            text = f"{float(rem):,.2f}"
            limit = row.get("usage_limit")
            return f"{text} / {float(limit):,.2f}" if limit is not None else text
        except (TypeError, ValueError):
            return str(rem)
    note = str(row.get("usage_note") or "").strip().lower()
    if note.startswith("n/a"):
        return "n/a"
    if note.startswith("no spend cap"):
        return "no cap"
    if note.startswith("usage lookup failed"):
        return "error"
    return "—"


def format_last_ok(row: dict[str, Any], *, now: datetime | None = None) -> str:
    """Absolute local stamp + relative age (+ latency when known).

    Backed by hop ``last_ok_at`` (last successful chat/probe) — the closest
    “last used” signal the Models tab already has without a second ledger.
    """
    iso = row.get("last_ok_at")
    if not iso:
        return "—"
    try:
        when = datetime.fromisoformat(str(iso))
    except ValueError:
        return "—"
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    stamp = when.astimezone().strftime("%m-%d %H:%M")
    ago = format_ago(iso, now=now)
    parts: list[str] = [stamp]
    if ago:
        parts.append(ago)
    ms = row.get("ema_latency_ms")
    if ms is not None:
        try:
            parts.append(f"{round(float(ms))} ms")
        except (TypeError, ValueError):
            pass
    return " · ".join(parts)


def format_cost_cell(row: dict[str, Any]) -> str:
    """Blended $/MTok from models.dev overlay (60% in + 40% out), or —."""
    inp = row.get("cost_input")
    outp = row.get("cost_output")
    if inp is None and outp is None:
        meta = row.get("models_dev") if isinstance(row.get("models_dev"), dict) else {}
        inp = meta.get("cost_input")
        outp = meta.get("cost_output")
    if inp is None and outp is None:
        return "—"
    try:
        blended = 0.6 * float(inp or 0) + 0.4 * float(outp or 0)
    except (TypeError, ValueError):
        return "—"
    if blended <= 0:
        return "0"
    if blended < 0.01:
        return f"{blended:.3f}"
    if blended < 10:
        return f"{blended:.2f}"
    return f"{blended:.0f}"


def format_flags_cell(row: dict[str, Any]) -> str:
    """Compact capability flags: T=tools R=reasoning (models.dev)."""
    meta = row.get("models_dev") if isinstance(row.get("models_dev"), dict) else {}
    tool = row.get("tool_call") if row.get("tool_call") is not None else meta.get("tool_call")
    reason = row.get("reasoning") if row.get("reasoning") is not None else meta.get("reasoning")
    bits = []
    if tool:
        bits.append("T")
    if reason:
        bits.append("R")
    return "".join(bits) if bits else "—"


def format_model_row(
    row: dict[str, Any],
    *,
    sticky_ref: str = "",
) -> tuple[str, ...]:
    """Pure Operator-style cells: OK … Ctx, $/M, Flags, Owner, Stale, Exhausted, Usage, Last used."""
    provider = str(row.get("provider") or "")
    model_id = str(row.get("model_id") or "")
    ref = model_ref(provider, model_id)

    health_status = str(row.get("health_status") or "")
    if health_status:  # chat-tested truth from the health ledger
        ok_cell = {"ok": _MODEL_STATUS_OK, "bad": _MODEL_STATUS_BAD}.get(health_status, _MODEL_STATUS_UNTESTED)
    else:  # an older daemon: the /models-listing status
        status = str(row.get("activation_status") or "unknown")
        if status == "ok":
            ok_cell = _MODEL_STATUS_OK
        elif status == "bad":
            ok_cell = _MODEL_STATUS_BAD
        else:
            ok_cell = _MODEL_STATUS_UNKNOWN
    # A pin with no model (sticky_ref is just a provider id) marks every row of that provider.
    if sticky_ref and (ref == sticky_ref or provider == sticky_ref):
        ok_cell = f"{ok_cell}{_MODEL_STICKY_MARK}"

    ctx_raw = row.get("context_length")
    if ctx_raw is None:
        meta = row.get("models_dev") if isinstance(row.get("models_dev"), dict) else {}
        ctx_raw = meta.get("context_length")
    if ctx_raw is not None:
        try:
            ctx = f"{int(ctx_raw):,}"
        except (TypeError, ValueError):
            ctx = str(ctx_raw)
    else:
        ctx = "—"

    owner = row.get("owned_by") or "—"

    # Full cells — live ellipsis applied by TreeCellEllipsisBinder (PX-034/037).
    return (
        ok_cell,
        provider,
        model_id,
        ctx,
        format_cost_cell(row),
        format_flags_cell(row),
        str(owner),
        "yes" if row.get("stale") else "",
        "yes" if row.get("exhausted") else "",
        format_usage(row),
        format_last_ok(row),
    )


def is_favorited(favorites: dict[str, list[str]], provider: str, model_id: str) -> bool:
    scope = (provider or "").strip()
    mid = (model_id or "").strip()
    if not scope or not mid:
        return False
    return mid in (favorites.get(scope) or [])


def star_button_label(favorites: dict[str, list[str]], row: dict[str, Any] | None) -> str:
    """What the Star button will do to the selected row: "Unstar" when it is starred under its provider, else "Star"."""
    if row and is_favorited(favorites, str(row.get("provider") or ""), str(row.get("model_id") or "")):
        return "Unstar"
    return "Star"


def toggle_favorite_map(
    favorites: dict[str, list[str]],
    provider: str,
    model_id: str,
) -> dict[str, list[str]]:
    """Return a new favorites map with provider/model_id toggled (pure)."""
    scope = (provider or "").strip()
    mid = (model_id or "").strip()
    if not scope or not mid:
        raise ValueError("provider and model_id required")
    out: dict[str, list[str]] = {
        str(k): list(v) for k, v in favorites.items() if isinstance(v, list)
    }
    current = list(out.get(scope, []))
    if mid in current:
        current = [m for m in current if m != mid]
    else:
        current.append(mid)
    if current:
        out[scope] = current
    else:
        out.pop(scope, None)
    return out



def format_hop_badge(hop: dict[str, Any] | None, mode: str | None = None) -> str:
    """Reply footer: ``via featherless/m`` or ``auto → groq/…``."""
    if not hop or not (hop.get("provider") or "").strip():
        return ""
    provider = str(hop["provider"]).strip()
    mid = hop.get("model_id")
    if mid is not None and str(mid).strip():
        ref = f"{provider}/{str(mid).strip()}"
    else:
        ref = f"{provider}/…"
    if (mode or "").strip().lower() == "auto":
        return f"auto → {ref}"
    return f"via {ref}"


def favorite_chip_items(
    favorites: dict[str, list[str]],
    *,
    provider: str | None = None,
) -> list[tuple[str, str, str]]:
    """Flatten favorites map to (provider, model_id, label) for chip buttons.

    When ``provider`` is set, only that provider's stars are shown (Vincent
    fixed-route mode). Auto / None keeps every provider.
    """
    items: list[tuple[str, str, str]] = []
    if not isinstance(favorites, dict):
        return items
    scope_filter = (provider or "").strip().lower()
    for scope_key in sorted(favorites.keys(), key=lambda s: str(s).lower()):
        scope = str(scope_key).strip()
        if not scope:
            continue
        if scope_filter and scope.lower() != scope_filter:
            continue
        models = favorites.get(scope_key) or []
        if not isinstance(models, list):
            continue
        for mid in models:
            model_id = str(mid).strip() if mid is not None else ""
            if not model_id:
                continue
            # Fixed-route chips are already scoped — short label is enough.
            label = model_id if scope_filter else f"{scope}/{model_id}"
            items.append((scope, model_id, label))
    return items


def model_ids_for_provider(models: list[Any], provider: str) -> list[str]:
    """Unique model ids for one provider, stable order from the models list."""
    want = (provider or "").strip().lower()
    if not want:
        return []
    seen: set[str] = set()
    out: list[str] = []
    for row in models or []:
        if not isinstance(row, dict):
            continue
        p = str(row.get("provider") or "").strip()
        if p.lower() != want:
            continue
        mid = str(row.get("model_id") or "").strip()
        if not mid or mid.lower() in seen:
            continue
        seen.add(mid.lower())
        out.append(mid)
    return out


def model_combo_values(model_ids: list[str], favorited_ids: list[str] | None = None) -> list[str]:
    """Combobox labels: favorited models first (★ prefix), then the rest."""
    favs = [str(x).strip() for x in (favorited_ids or []) if str(x).strip()]
    fav_set = {m.lower() for m in favs}
    ids = [str(m).strip() for m in model_ids if str(m).strip()]
    # Favorites that still exist for this provider, in favorite order.
    id_by_lower = {m.lower(): m for m in ids}
    head: list[str] = []
    for fav in favs:
        real = id_by_lower.get(fav.lower())
        if real is not None:
            head.append(f"{_MODEL_FAV_PREFIX}{real}")
    tail = [m for m in ids if m.lower() not in fav_set]
    return head + tail


def parse_model_combo_label(label: str) -> str:
    """Strip optional ★ prefix from a model combobox label."""
    text = (label or "").strip()
    if text.startswith(_MODEL_FAV_PREFIX):
        return text[len(_MODEL_FAV_PREFIX) :].strip()
    if text.startswith("★"):
        return text.lstrip("★").strip()
    return text


def resolve_model_for_provider(
    current_model_id: str | None,
    available_ids: list[str],
    favorited_ids: list[str] | None = None,
) -> str:
    """Keep current model if valid for provider; else first favorite; else empty."""
    available = [str(m).strip() for m in available_ids if str(m).strip()]
    avail_lower = {m.lower(): m for m in available}
    cur = (current_model_id or "").strip()
    if cur and cur.lower() in avail_lower:
        return avail_lower[cur.lower()]
    for fav in favorited_ids or []:
        f = str(fav).strip()
        if f and f.lower() in avail_lower:
            return avail_lower[f.lower()]
    return ""


def favorites_empty_hint(*, provider: str | None = None) -> str:
    p = (provider or "").strip()
    if p:
        return f"No favorites for {p} yet — pick a model and tap ★"
    return FAVORITES_EMPTY_HINT


def filter_model_rows(rows: list[dict[str, Any]], query: str) -> list[dict[str, Any]]:
    """Case-insensitive substring filter over provider + model_id (+ owner)."""
    q = (query or "").strip().lower()
    if not q:
        return list(rows)
    out: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        hay = " ".join(
            [
                str(row.get("provider") or ""),
                str(row.get("model_id") or ""),
                str(row.get("owned_by") or ""),
            ]
        ).lower()
        if q in hay:
            out.append(row)
    return out


def _usage_sort_key(row: dict[str, Any]) -> float:
    raw = row.get("usage_remaining")
    if raw is None:
        raw = row.get("remaining")
    if raw is None and isinstance(row.get("usage"), dict):
        raw = row["usage"].get("remaining") or row["usage"].get("limit")
    try:
        return float(raw)
    except (TypeError, ValueError):
        return -1.0


def _ctx_sort_key(row: dict[str, Any]) -> int:
    raw = row.get("context_length")
    if raw is None:
        meta = row.get("models_dev") if isinstance(row.get("models_dev"), dict) else {}
        raw = meta.get("context_length")
    try:
        return int(raw)
    except (TypeError, ValueError):
        return -1


def sort_model_rows(
    rows: list[dict[str, Any]],
    column: str,
    *,
    reverse: bool = False,
    favorites: dict[str, list[str]] | None = None,
) -> list[dict[str, Any]]:
    """Sort Models tree rows. Clicking a heading again inverts via ``reverse``."""
    fav = favorites or {}
    col = (column or "").strip().lower()
    items = [r for r in rows if isinstance(r, dict)]

    def starred(r: dict[str, Any]) -> int:
        return 0 if is_favorited(fav, str(r.get("provider") or ""), str(r.get("model_id") or "")) else 1

    if col == "ctx":
        items.sort(key=_ctx_sort_key, reverse=not reverse)  # default largest→smallest
    elif col in ("provider", "owner"):
        key_name = "provider" if col == "provider" else "owned_by"
        items.sort(key=lambda r: str(r.get(key_name) or "").lower(), reverse=reverse)
    elif col == "model":
        items.sort(
            key=lambda r: (starred(r), str(r.get("model_id") or "").lower()),
            reverse=reverse,
        )
    elif col == "lastok":
        items.sort(
            key=lambda r: str(
                r.get("last_ok_at") or r.get("last_used_at") or r.get("fetched_at") or ""
            ),
            reverse=not reverse,  # default newest first
        )
    elif col == "exhausted":
        items.sort(key=lambda r: 0 if r.get("exhausted") else 1, reverse=reverse)
    elif col == "usage":
        items.sort(key=_usage_sort_key, reverse=not reverse)
    elif col == "cost":
        items.sort(key=lambda r: str(format_cost_cell(r)), reverse=reverse)
    elif col == "ok":
        items.sort(key=lambda r: str(r.get("health_status") or r.get("activation_status") or ""), reverse=reverse)
    else:
        items.sort(key=lambda r: str(r.get(col) or "").lower(), reverse=reverse)
    return items


def filter_secret_rows(secrets: list[dict[str, Any]], query: str) -> list[dict[str, Any]]:
    """Case-insensitive substring filter over key / project / notes / endpoint."""
    q = (query or "").strip().lower()
    if not q:
        return list(secrets)
    out: list[dict[str, Any]] = []
    for sec in secrets:
        if not isinstance(sec, dict):
            continue
        hay = " ".join(
            [
                str(sec.get("key_name") or ""),
                str(sec.get("project") or ""),
                str(sec.get("description") or ""),
                str(sec.get("endpoint") or ""),
            ]
        ).lower()
        if q in hay:
            out.append(sec)
    return out


def providers_from_models(models: list[Any]) -> list[str]:
    """Unique sorted provider ids from Models/OK rows."""
    seen: set[str] = set()
    out: list[str] = []
    for row in models or []:
        if not isinstance(row, dict):
            continue
        p = str(row.get("provider") or "").strip()
        if not p or p.lower() in seen:
            continue
        seen.add(p.lower())
        out.append(p)
    out.sort(key=str.lower)
    return out


def route_combo_values(providers: list[str], *, free_tier: bool = False) -> list[str]:
    """Combobox choices: Auto first (locked label on free tier), then fixed providers."""
    auto = _ROUTE_AUTO_LOCKED if free_tier else _ROUTE_AUTO_LABEL
    return [auto, *providers]


def parse_route_combo(label: str) -> tuple[str, str | None]:
    """Return (route_mode, fixed_provider|None) from combobox display text."""
    text = (label or "").strip()
    low = text.lower()
    if (
        not text
        or low == _ROUTE_AUTO_LABEL.lower()
        or low == _ROUTE_AUTO_LOCKED.lower()
    ):
        return "auto", None
    return "fixed", text


def composer_return_should_send(state: int) -> bool:
    """Tk event state: Shift mask 0x0001 → False (newline); else True (send)."""
    return (int(state) & 0x0001) == 0


_HISTORY_BUCKET_LABELS = {
    "today": "Day",
    "yesterday": "Yesterday",
    "last7": "Weekly",
    "last30": "Monthly (last 30 days)",
    "older": "Older",
    "archived": "Archived",
}

_COMPOSER_SEND_HINT = "Enter to send · Shift+Enter for newline"
_HISTORY_RAIL_WIDTH = _DEFAULT_HISTORY_WIDTH
_HISTORY_ROW_H = 22
_HISTORY_ICON_ARCHIVE = "⬇"
_HISTORY_ICON_RESTORE = "↑"
_HISTORY_ICON_EXPORT = "⇪"
_HISTORY_ICON_DELETE = "×"
# Canvas yview "units" per mouse-wheel notch (row-sized when yscrollincrement is set).
_HISTORY_WHEEL_UNITS = 3
# Bindtag prepended so wheel routing runs *before* Text/ttk class handlers (Windows focus quirk).
_HISTORY_WHEEL_TAG = "PowerCoreHistoryWheel"


def history_wheel_scroll_steps(delta: int, *, units_per_notch: int = _HISTORY_WHEEL_UNITS) -> int:
    """Map Windows/macOS MouseWheel ``event.delta`` to canvas ``yview_scroll`` steps.

    High-resolution mice often report |delta| < 120; those must still move ≥1 notch.
    Positive delta = wheel up = scroll content down (negative yview steps).
    """
    d = int(delta or 0)
    if d == 0:
        return 0
    notches = int(-d / 120)
    if notches == 0:
        notches = -1 if d > 0 else 1
    return notches * max(1, int(units_per_notch))


def widget_is_under(ancestor: tk.Misc, widget: tk.Misc | None) -> bool:
    """True if ``widget`` is ``ancestor`` or a descendant of it."""
    w: tk.Misc | None = widget
    while w is not None:
        if w == ancestor:
            return True
        w = getattr(w, "master", None)  # type: ignore[assignment]
    return False



def _chat_iso_now() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class QuickAskPane(ttk.Frame):
    """Notebook tab: Vincent mini-chat (route, favorites, transcript, settings)."""

    def __init__(
        self,
        master: tk.Misc,
        *,
        http_json: HttpJson | None = None,
        http_ndjson: Callable[..., Any] | None = None,
        colors: dict[str, str] | None = None,
        style_prefix: str = "PC",
    ) -> None:
        super().__init__(master, style=f"{style_prefix}.TFrame")
        if http_json is None:
            raise ValueError("http_json required")
        self._http = http_json
        if http_ndjson is not None:
            self._http_ndjson = http_ndjson
        else:
            try:
                from tray.vault_tray import iter_http_ndjson as _ndjson

                self._http_ndjson = _ndjson
            except Exception:
                self._http_ndjson = None
        self._pc = colors or {
            "bg": "#0a0a0b",
            "elevated": "#121214",
            "overlay": "#1a1a1e",
            "menu_hover": "#1a1f35",
            "chrome": "#2a2a30",
            "fg": "#f4f4f5",
            "muted": "#a1a1aa",
            "subtle": "#71717a",
            "accent": "#22d3ee",
            "ok": "#34d399",
            "warn": "#fbbf24",
            "danger": "#fb7185",
            "violet": "#a78bfa",
        }
        self._style_prefix = style_prefix
        self._owned = False
        self._busy = False
        self._transcript_empty = True
        self._messages: list[dict[str, str]] = []
        self._favorites: dict[str, list[str]] = {}
        self._providers: list[str] = []
        self._provider_defaults: dict[str, str] = {}
        self._llm_key_count = 0
        self._models: list[dict[str, Any]] = []
        self._prefs: dict[str, Any] = {
            "route_mode": "auto",
            "fixed_provider": None,
            "fixed_model_id": None,
            "fallback_to_auto": True,
            "custom_instructions": "",
            "system_prompt_override": None,
        }
        self._upsell_url = "https://powercore.app/products/view/?slug=rotator"
        self._suppress_route_trace = False
        self._chip_buttons: list[ttk.Button] = []
        self._history_state: dict[str, Any] = chat_history.empty_state()
        self._active_chat_id: str | None = None
        self._ask_generation: int = 0
        self._history_expanded = True
        self._history_row_widgets: list[tk.Misc] = []
        self._action_buttons: list[Any] = []  # legacy alias; use _action_tag_list
        self._stream_job: Any = None
        self._stream_turn_start: str | None = None
        self._stream_body_start: str | None = None
        self._stream_buffer: str = ""
        self._stream_pos: int = 0
        self._stream_pending_badge: str = ""
        self._stream_finalize_cb: Callable[[], None] | None = None
        self._stream_awaiting_first_delta = False
        # Prefer /ask/stream when NDJSON client is available; falls back on failure.
        self._prefer_ask_stream = True
        self._think_parser: ThinkingStreamParser | None = None
        self._thinking_buffer = ""
        self._thinking_started = False
        self._think_job: Any = None
        self._think_phase = 0
        self._vincent_popped = False
        self._pop_backdrop: tk.Toplevel | None = None
        self._dock_placeholder: ttk.Label | None = None
        self._pop_insert: str = "end"

        self._stack = ttk.Frame(self, style=f"{style_prefix}.TFrame")
        self._stack.pack(fill="both", expand=True)

        # Legacy whole-tab upsell (kept unused — free Single shows the chat body).
        self._upsell = ttk.Frame(self._stack, style=f"{style_prefix}.TFrame")
        ttk.Label(
            self._upsell,
            text="Rotator unlocks Auto failover",
            style="Section.TLabel",
        ).pack(anchor="w", padx=8, pady=(12, 4))
        ttk.Label(
            self._upsell,
            text="Free Vincent uses one Vault key at a time. Buy Rotator for Auto failover, Models/OK, and favorites.",
            style="Muted.TLabel",
            wraplength=420,
        ).pack(anchor="w", padx=8, pady=2)
        ttk.Button(
            self._upsell,
            text="Open Rotator",
            style="Accent.TButton",
            command=self._open_upsell,
        ).pack(anchor="w", padx=8, pady=(10, 8))

        self._body = ttk.Frame(self._stack, style=f"{style_prefix}.TFrame")
        self._body.pack(fill="both", expand=True)

        # Route row
        route_row = ttk.Frame(self._body, style=f"{style_prefix}.TFrame")
        route_row.pack(fill="x", padx=8, pady=(8, 2))
        ttk.Label(route_row, text="Route", style="Muted.TLabel").pack(side="left", padx=(0, 6))
        self.route_var = tk.StringVar(value=_ROUTE_AUTO_LABEL)
        self.route_combo = PowerCoreChromeDropdown(
            route_row,
            textvariable=self.route_var,
            values=route_combo_values([]),
            state="readonly",
            width=22,
            colors=self._pc,
        )
        self.route_combo.pack(side="left", padx=(0, 8))
        self.route_combo.bind("<<ComboboxSelected>>", self._on_route_changed)

        ttk.Label(route_row, text="Model", style="Muted.TLabel").pack(side="left", padx=(4, 4))
        self.model_var = tk.StringVar(value="")
        self.model_combo = PowerCoreChromeDropdown(
            route_row,
            textvariable=self.model_var,
            values=[],
            width=36,
            state="disabled",
            colors=self._pc,
        )
        self.model_combo.pack(side="left", fill="x", expand=True, padx=(0, 4))
        self.model_combo.bind("<<ComboboxSelected>>", self._on_model_changed)
        self.model_combo.bind("<FocusOut>", lambda _e: self._persist_route_prefs())
        self.star_btn = ttk.Button(
            route_row,
            text="☆",
            width=3,
            style="PC.TButton",
            command=self.toggle_star_current_model,
        )
        self.star_btn.pack(side="left")
        bind_chrome_tooltip(self.star_btn, "Favorite", colors=self._pc)
        self._pop_btn = ttk.Button(
            route_row,
            text="↗",
            width=3,
            style="PC.TButton",
            command=self._pop_out_vincent,
        )
        self._pop_btn.pack(side="left", padx=(4, 0))
        bind_chrome_tooltip(self._pop_btn, "Pop out Vincent", colors=self._pc)

        self.fallback_var = tk.BooleanVar(value=True)
        self.fallback_cb = PowerCoreChromeCheck(
            self._body,
            text="Fall back to Auto if fixed fails",
            variable=self.fallback_var,
            command=self._on_fallback_toggled,
            colors=self._pc,
        )
        # No hard pins: a chosen model is a preference and the Rotator always
        # takes over when it fails, so the opt-out is not shown. Free tier keeps False (Auto is locked there).

        # Favorites chips
        ttk.Label(self._body, text="Favorites", style="Section.TLabel").pack(anchor="w", padx=8, pady=(4, 2))
        self._chips_frame = ttk.Frame(self._body, style=f"{style_prefix}.TFrame")
        self._chips_frame.pack(fill="x", padx=8, pady=(0, 2))
        self.favorites_hint = ttk.Label(
            self._body,
            text=FAVORITES_EMPTY_HINT,
            style="Muted.TLabel",
            wraplength=420,
        )
        self.favorites_hint.pack(anchor="w", padx=8, pady=(0, 4))

        # Below favorites: history rail (left) + Conversation/Message (right).
        ui_prefs = load_chat_ui_prefs()
        self._history_expanded = bool(ui_prefs.get("history_expanded", True))
        self._ui_history_width = int(ui_prefs.get("history_width") or _DEFAULT_HISTORY_WIDTH)
        self._ui_composer_height = int(
            ui_prefs.get("composer_height") or _DEFAULT_COMPOSER_PANE_H
        )
        self._history_in_paned = False

        self._split = ttk.Frame(self._body, style=f"{style_prefix}.TFrame")
        self._split.pack(fill="both", expand=True, padx=4, pady=(2, 0))

        # Chevron outside the horizontal sash so collapse still works.
        self._history_outer = ttk.Frame(self._split, style=f"{style_prefix}.TFrame")
        self._history_outer.pack(side="left", fill="y", padx=(4, 0))

        self._history_chevron = tk.Label(
            self._history_outer,
            text="‹",
            bg=self._pc["bg"],
            fg=self._pc["muted"],
            font=ui_font(12),
            cursor="hand2",
            padx=4,
        )
        self._history_chevron.pack(side="left", fill="y")
        self._history_chevron.bind("<Button-1>", lambda _e: self._toggle_history())
        bind_chrome_tooltip(self._history_chevron, "Chats", colors=self._pc)

        self._h_paned = tk.PanedWindow(
            self._split,
            orient=tk.HORIZONTAL,
            sashwidth=5,
            sashrelief="flat",
            bd=0,
            bg=self._pc["bg"],
            sashpad=0,
            showhandle=False,
            opaqueresize=True,
        )
        self._h_paned.pack(side="left", fill="both", expand=True, padx=(0, 2))

        elev = self._pc["elevated"]
        # Rail width comes from sash (persisted); height fills the paned pane.
        self._history_wrap = tk.Frame(
            self._h_paned,
            bg=elev,
            width=self._ui_history_width,
            height=PANEL_H_LIST,
            highlightthickness=0,
            bd=0,
        )
        self._history_wrap.pack_propagate(False)
        self._history_wrap.configure(width=self._ui_history_width, height=PANEL_H_LIST)

        tk.Label(
            self._history_wrap,
            text="Chats",
            bg=elev,
            fg=self._pc.get("subtle", self._pc["muted"]),
            font=ui_font(9),
            anchor="w",
        ).pack(anchor="w", padx=6, pady=(4, 2))
        self._history_search_var = tk.StringVar(value="")
        self._history_search = ttk.Entry(
            self._history_wrap,
            textvariable=self._history_search_var,
            style="PC.TEntry",
        )
        self._history_search.pack(fill="x", padx=6, pady=(0, 4))
        try:
            self._history_search_var.trace_add("write", lambda *_a: self._repaint_history_rail())
        except Exception:
            pass
        bind_chrome_tooltip(self._history_search, "Search previous chats", colors=self._pc)
        self._new_chat_btn = PowerCoreChromeButton(
            self._history_wrap,
            text="New chat",
            accent=False,
            command=self._new_chat,
            colors=self._pc,
            surface=elev,
            padx=8,
            pady=3,
        )
        self._new_chat_btn.pack(anchor="w", padx=6, pady=(0, 4))
        bind_chrome_tooltip(self._new_chat_btn, "New chat", colors=self._pc)

        # Canvas + inner Frame — Text embeds overlap hit-targets on lower rows
        # (chrome highlight stuck mid-list + OS selection blue). Packed rows don't.
        hist_host = tk.Frame(self._history_wrap, bg=elev, highlightthickness=0, bd=0)
        hist_host.pack(fill="both", expand=True, padx=(4, 0), pady=(0, 4))
        self._history_canvas = tk.Canvas(
            hist_host,
            bg=elev,
            highlightthickness=0,
            bd=0,
            width=1,
            height=1,
            cursor="arrow",
            yscrollincrement=_HISTORY_ROW_H,
        )
        self._history_scrollbar = PowerCoreChromeScrollbar(
            hist_host,
            command=self._history_canvas.yview,
            colors=self._pc,
        )
        self._history_scrollbar.pack(side="right", fill="y", padx=(0, 4))
        self._history_canvas.pack(side="left", fill="both", expand=True)
        self._history_canvas.configure(yscrollcommand=self._history_scrollbar.set)

        self._history_inner = tk.Frame(
            self._history_canvas,
            bg=elev,
            highlightthickness=0,
            bd=0,
        )
        self._history_canvas_window = self._history_canvas.create_window(
            (0, 0),
            window=self._history_inner,
            anchor="nw",
        )
        self._history_inner.bind("<Configure>", self._on_history_inner_configure, add="+")
        self._history_canvas.bind("<Configure>", self._on_history_canvas_configure, add="+")
        self._history_canvas.bind("<Button-1>", self._on_history_canvas_click, add="+")

        # Windows: wheel goes to focused widget — grab focus while pointer is over Chats.
        self._history_wrap.bind("<Enter>", self._on_history_rail_enter, add="+")
        for host in (self._history_wrap, hist_host, self._history_canvas, self._history_inner):
            host.bind("<MouseWheel>", self._on_history_canvas_mousewheel, add="+")
            host.bind("<Button-4>", self._on_history_canvas_mousewheel, add="+")
            host.bind("<Button-5>", self._on_history_canvas_mousewheel, add="+")
        self._history_id_by_index: list[str] = []
        # Back-compat aliases (older Text path).
        self._history_text = self._history_canvas
        self._history_listbox = None
        self._history_list = self._history_inner
        self._hist_list_host = self._history_canvas
        self._history_row_widgets = []

        self._split.bind("<Configure>", lambda _e: self._sync_history_rail_height())
        self.after_idle(self._sync_history_rail_height)
        self.after(120, self._repaint_history_rail)

        self._chat_wrap = ttk.Frame(self._h_paned, style=f"{style_prefix}.TFrame")

        self._v_paned = tk.PanedWindow(
            self._chat_wrap,
            orient=tk.VERTICAL,
            sashwidth=5,
            sashrelief="flat",
            bd=0,
            bg=self._pc["bg"],
            sashpad=0,
            showhandle=False,
            opaqueresize=True,
        )
        self._v_paned.pack(fill="both", expand=True, padx=4)

        # Upper pane — conversation (dominant).
        self._conv_column = ttk.Frame(self._v_paned, style=f"{style_prefix}.TFrame")
        self._conv_column.columnconfigure(0, weight=1)
        self._conv_column.rowconfigure(1, weight=1)

        conv_head = ttk.Frame(self._conv_column, style=f"{style_prefix}.TFrame")
        conv_head.grid(row=0, column=0, sticky="ew", pady=(0, 2))
        tk.Label(
            conv_head,
            text="Chat",
            bg=self._pc["bg"],
            fg=self._pc.get("subtle", self._pc["muted"]),
            font=ui_font(9),
        ).pack(side="left")
        self._conv_expand_btn = tk.Label(
            conv_head,
            text="⤢",
            bg=self._pc["bg"],
            fg=self._pc["accent"],
            font=ui_font(10),
            cursor="hand2",
            padx=6,
        )
        self._conv_expand_btn.pack(side="right")
        self._conv_expand_btn.bind("<Button-1>", lambda _e: self._toggle_panel_expand("conversation"))
        bind_chrome_tooltip(self._conv_expand_btn, "Expand chat", colors=self._pc)

        self._transcript_panel = PowerCoreChromePanel(
            self._conv_column,
            colors=self._pc,
            radius=10,
            pad=4,
            height=PANEL_H_CONVERSATION,
        )
        self._transcript_panel.grid(row=1, column=0, sticky="nsew")
        self._transcript_panel.set_expanded(True)

        def _fill_transcript_height(_event: object | None = None) -> None:
            try:
                total = max(self._conv_column.winfo_height(), 2)
                head_h = max(conv_head.winfo_height(), 18)
                target = max(total - head_h - 2, 96)
                panel = self._transcript_panel
                if abs(panel.winfo_height() - target) > 2:
                    panel._default_height = target
                    panel.configure(height=target)
            except tk.TclError:
                pass

        self._conv_column.bind("<Configure>", _fill_transcript_height)
        self.transcript = tk.Text(
            self._transcript_panel.body,
            height=12,
            wrap="word",
            bg=self._pc["elevated"],
            fg=self._pc["fg"],
            insertbackground=self._pc["fg"],
            relief="flat",
            bd=0,
            font=ui_font(9),
            highlightthickness=0,
            state="normal",
            padx=2,
            pady=2,
            spacing1=0,
            spacing2=0,
            spacing3=1,
        )
        self.transcript.pack(side="left", fill="both", expand=True)
        # Stay state=normal forever — disabled Text ignores tag clicks on Windows,
        # which hid Copy/Fork/Redo. Keys are blocked instead (Ctrl+C / Ctrl+A ok).
        self.transcript.bind("<Key>", self._on_transcript_key, add="+")
        tscroll = PowerCoreChromeScrollbar(
            self._transcript_panel.body,
            command=self.transcript.yview,
            colors=self._pc,
        )
        tscroll.pack(side="right", fill="y", padx=(1, 1), pady=1)
        self.transcript.configure(yscrollcommand=tscroll.set)
        # Compact tray density: minimal turn gaps so more completion fits (PX-049).
        self.transcript.tag_configure(
            "user",
            foreground=self._pc["accent"],
            font=ui_font(9, "bold"),
            spacing1=1,
            spacing2=0,
            spacing3=2,
        )
        self.transcript.tag_configure(
            "assistant",
            foreground=self._pc["fg"],
            font=ui_font(9),
            spacing1=1,
            spacing2=0,
            spacing3=1,
        )
        self.transcript.tag_configure("hop", foreground=self._pc["violet"], font=ui_font(8))
        self.transcript.tag_configure("error", foreground=self._pc["danger"])
        self.transcript.tag_configure(
            "meta",
            foreground=self._pc["muted"],
            font=ui_font(8),
            spacing1=0,
            spacing2=0,
            spacing3=1,
        )
        self.transcript.tag_configure(
            "placeholder",
            foreground=self._pc.get("subtle", self._pc["muted"]),
            font=ui_font(9, "italic"),
        )
        self.transcript.tag_configure(
            "action_bar",
            foreground=self._pc["muted"],
            font=ui_font(8),
            spacing1=2,
            spacing2=0,
            spacing3=2,
        )
        self.transcript.tag_configure(
            "action_bar_disabled",
            foreground=self._pc.get("subtle", self._pc["muted"]),
            font=ui_font(8),
        )
        configure_markdown_tags(self.transcript, self._pc)
        self._action_handlers: dict[str, Callable[[], Any]] = {}
        self._action_tag_list: list[str] = []
        self._action_seq = 0

        # Lower pane — Ask composer (sash-resizable; height persisted).
        self._composer_wrap = ttk.Frame(self._v_paned, style=f"{style_prefix}.TFrame")
        msg_head = ttk.Frame(self._composer_wrap, style=f"{style_prefix}.TFrame")
        msg_head.pack(fill="x", pady=(2, 2), padx=4)
        tk.Label(
            msg_head,
            text="Ask anything",
            bg=self._pc["bg"],
            fg=self._pc.get("subtle", self._pc["muted"]),
            font=ui_font(9),
        ).pack(side="left")
        self._msg_expand_btn = tk.Label(
            msg_head,
            text="⤢",
            bg=self._pc["bg"],
            fg=self._pc["muted"],
            font=ui_font(10),
            cursor="hand2",
            padx=6,
        )
        self._msg_expand_btn.pack(side="right")
        self._msg_expand_btn.bind("<Button-1>", lambda _e: self._toggle_panel_expand("message"))
        bind_chrome_tooltip(self._msg_expand_btn, "Expand ask", colors=self._pc)

        self._composer_panel = PowerCoreChromePanel(
            self._composer_wrap,
            colors=self._pc,
            radius=12,
            pad=6,
            height=_COMPOSER_PANEL_H,
        )
        # Always fill the sash pane — otherwise _sync clamps to default height and the
        # Ask chrome slides with the border instead of growing/shrinking with Chat.
        self._composer_panel.set_expanded(True)
        self._composer_panel.pack(fill="both", expand=True, padx=4, pady=(0, 4))
        elev_c = self._pc["elevated"]
        composer_row = tk.Frame(self._composer_panel.body, bg=elev_c, highlightthickness=0, bd=0)
        composer_row.pack(fill="both", expand=True)
        # Pack Send first so it keeps its slot at the default Vault size (Text expand
        # otherwise starves the button and it only appears after a width stretch).
        self.send_btn = PowerCoreChromeButton(
            composer_row,
            text="Send",
            accent=True,
            command=self.send_ask,
            colors=self._pc,
            surface=elev_c,
            padx=12,
            pady=6,
        )
        self.send_btn.pack(side="right", padx=(6, 2), pady=4, anchor="se")
        bind_chrome_tooltip(self.send_btn, "Send", colors=self._pc)
        self.attach_btn = PowerCoreChromeButton(
            composer_row,
            text="Attach",
            command=self._pick_attachment,
            colors=self._pc,
            surface=elev_c,
            padx=8,
            pady=6,
        )
        self.attach_btn.pack(side="right", padx=(0, 2), pady=4, anchor="se")
        bind_chrome_tooltip(self.attach_btn, "Attach an image or text file", colors=self._pc)
        self._pending_image_url: str | None = None
        self.composer = tk.Text(
            composer_row,
            height=2,
            wrap="word",
            bg=elev_c,
            fg=self._pc["fg"],
            insertbackground=self._pc["fg"],
            relief="flat",
            bd=0,
            font=ui_font(10),
            highlightthickness=0,
            padx=4,
            pady=4,
        )
        self.composer.pack(side="left", fill="both", expand=True)
        self.composer.bind("<Return>", self._on_composer_return)
        self.composer.bind("<KP_Enter>", self._on_composer_return)
        self.composer.bind("<Control-Return>", self._on_composer_return)
        self.composer.bind("<<Paste>>", self._on_composer_paste, add="+")

        def _fill_composer_height(_event: object | None = None) -> None:
            try:
                total = max(self._composer_wrap.winfo_height(), 2)
                head_h = max(msg_head.winfo_height(), 18)
                target = max(total - head_h - 8, _COMPOSER_PANEL_H)
                panel = self._composer_panel
                if abs(panel.winfo_height() - target) > 2:
                    panel._default_height = target
                    panel.configure(height=target)
            except tk.TclError:
                pass

        self._composer_wrap.bind("<Configure>", _fill_composer_height)

        self._v_paned.add(self._conv_column, minsize=_CONV_PANE_MIN, stretch="always")
        self._v_paned.add(
            self._composer_wrap,
            minsize=_COMPOSER_PANE_MIN,
            height=self._ui_composer_height,
            stretch="always",
        )
        self._h_paned.add(
            self._history_wrap,
            minsize=_HISTORY_PANE_MIN,
            width=self._ui_history_width,
        )
        self._h_paned.add(self._chat_wrap, minsize=_CHAT_PANE_MIN)
        self._history_in_paned = True
        self._h_paned.bind("<ButtonRelease-1>", self._on_h_sash_release, add="+")
        self._v_paned.bind("<ButtonRelease-1>", self._on_v_sash_release, add="+")
        self.after_idle(self._restore_pane_sashes)

        # Status kept for internal configure() calls (route/star) — not shown under Ask.
        self.status_label = ttk.Label(self._chat_wrap, text="", style="Muted.TLabel")

        self._apply_history_expanded()
        # Load disk history immediately so the rail is populated before first reload race.
        try:
            self._load_chat_history()
        except Exception:
            self._show_transcript_placeholder()

        # Cover Chat/Ask/combos: wheel follows pointer over Chats, not keyboard focus.
        self.after_idle(self._install_history_wheel_routing)

        self._show_upsell()

    def _toggle_panel_expand(self, which: str) -> None:
        """Sash shortcuts — Chat and Ask always share one vertical split (coupled)."""
        try:
            total_h = max(int(self._v_paned.winfo_height()), 2)
        except tk.TclError:
            total_h = 400
        # Keep both chrome panels filling their sash hosts (never lock to default height).
        self._transcript_panel.set_expanded(True)
        self._composer_panel.set_expanded(True)
        if which == "conversation":
            # Maximize Chat → Ask to minsize.
            try:
                self._v_paned.sash_place(0, 0, max(total_h - _COMPOSER_PANE_MIN, _CONV_PANE_MIN))
            except tk.TclError:
                pass
            self._conv_expand_btn.configure(fg=self._pc["accent"])
            self._msg_expand_btn.configure(fg=self._pc["muted"])
        else:
            # Maximize Ask → Chat to minsize.
            try:
                self._v_paned.sash_place(0, 0, _CONV_PANE_MIN)
            except tk.TclError:
                pass
            self._msg_expand_btn.configure(fg=self._pc["accent"])
            self._conv_expand_btn.configure(fg=self._pc["muted"])
        self.after_idle(self._on_v_sash_release)

    def _on_composer_return(self, event: tk.Event) -> str | None:
        if composer_return_should_send(int(getattr(event, "state", 0) or 0)):
            self.send_ask()
            return "break"
        return None

    def _clear_ask_busy(self) -> None:
        """Always re-enable Send / Enter after an ask finishes or is abandoned."""
        self._busy = False
        try:
            self.send_btn.configure(state="normal")
        except tk.TclError:
            pass
        self._set_action_buttons_enabled(True)

    def _recover_stale_ask_lock(self) -> bool:
        """If busy is stuck with no live stream, unlock so Enter can send again."""
        if not self._busy:
            return False
        awaiting = bool(getattr(self, "_stream_awaiting_first_delta", False))
        think_job = getattr(self, "_think_job", None)
        stream_job = getattr(self, "_stream_job", None)
        if awaiting or think_job is not None or stream_job is not None:
            return False
        self._clear_ask_busy()
        return True

    def _toggle_history(self) -> None:
        self._history_expanded = not self._history_expanded
        self._apply_history_expanded()
        save_chat_ui_prefs({"history_expanded": self._history_expanded})

    def _sync_history_scroll(self, _event: object | None = None) -> None:
        # Text manages its own scrollregion via embedded windows.
        return

    def _on_history_canvas_configure(self, event: object | None = None) -> None:
        """Keep the inner frame as wide as the canvas so row titles don't clip."""
        try:
            width = int(getattr(event, "width", 0) or self._history_canvas.winfo_width())
        except tk.TclError:
            return
        if width < 8:
            return
        try:
            self._history_canvas.itemconfigure(self._history_canvas_window, width=width)
        except tk.TclError:
            pass

    def _on_history_inner_configure(self, _event: object | None = None) -> None:
        try:
            self._history_canvas.configure(scrollregion=self._history_canvas.bbox("all"))
        except tk.TclError:
            pass

    def _on_history_text_configure(self, event: object | None = None) -> None:
        # Back-compat alias — rail is Canvas now.
        self._on_history_canvas_configure(event)

    def _on_history_rail_enter(self, _event: object | None = None) -> None:
        """Take focus so Windows delivers MouseWheel here instead of Chat/Ask."""
        try:
            self._history_canvas.focus_set()
        except tk.TclError:
            pass

    def _clear_history_text_selection(self, _event: object | None = None) -> str | None:
        """No-op: Canvas rail has no Text ``sel`` tag."""
        return "break"

    def _on_history_canvas_click(self, _event: Any = None) -> str | None:
        try:
            self._history_canvas.focus_set()
        except tk.TclError:
            pass
        return "break"

    def _on_history_text_click(self, event: Any) -> str | None:
        return self._on_history_canvas_click(event)

    def _on_history_canvas_mousewheel(self, event: Any) -> str | None:
        """Scroll the Chats canvas by row; always consume while over the rail."""
        delta = int(getattr(event, "delta", 0) or 0)
        num = int(getattr(event, "num", 0) or 0)
        if delta == 0 and num in (4, 5):
            delta = 120 if num == 4 else -120
        steps = history_wheel_scroll_steps(delta, units_per_notch=1)
        if not steps:
            return "break"
        try:
            self._history_canvas.yview_scroll(steps, "units")
        except tk.TclError:
            pass
        return "break"

    def _on_history_text_mousewheel(self, event: Any) -> str | None:
        return self._on_history_canvas_mousewheel(event)

    def _pointer_over_history_rail(self) -> bool:
        try:
            if not self._history_expanded or not self._history_wrap.winfo_ismapped():
                return False
            x, y = self.winfo_pointerxy()
            under = self.winfo_containing(x, y)
        except tk.TclError:
            return False
        return widget_is_under(self._history_wrap, under)

    def _route_mousewheel(self, event: Any) -> str | None:
        """Steal wheel from Chat/Ask when the pointer is over Chats."""
        if not self._pointer_over_history_rail():
            return None
        return self._on_history_text_mousewheel(event)

    def _install_history_wheel_routing(self) -> None:
        """Prepend bindtag so Chat/Ask Text handlers lose to Chats when pointer is over the rail."""
        try:
            top = self.winfo_toplevel()
        except tk.TclError:
            return
        if not getattr(self, "_history_wheel_class_bound", False):
            try:
                top.bind_class(_HISTORY_WHEEL_TAG, "<MouseWheel>", self._route_mousewheel)
                top.bind_class(_HISTORY_WHEEL_TAG, "<Button-4>", self._route_mousewheel)
                top.bind_class(_HISTORY_WHEEL_TAG, "<Button-5>", self._route_mousewheel)
            except tk.TclError:
                pass
            self._history_wheel_class_bound = True
        # Tag Chat + Ask + the rest of the pane (not needed on history_text itself).
        self._prepend_history_wheel_tag(self)

    def _prepend_history_wheel_tag(self, widget: tk.Misc) -> None:
        try:
            tags = list(widget.bindtags())
        except tk.TclError:
            return
        if _HISTORY_WHEEL_TAG not in tags:
            try:
                widget.bindtags((_HISTORY_WHEEL_TAG, *tags))
            except tk.TclError:
                return
        try:
            children = list(widget.winfo_children())
        except tk.TclError:
            return
        for child in children:
            self._prepend_history_wheel_tag(child)

    def _on_history_mousewheel(self, event: Any) -> str | None:
        return self._on_history_text_mousewheel(event)

    def _sync_history_rail_height(self, _event: object | None = None) -> None:
        """Keep the Chats rail tall enough to show titled conversation rows."""
        try:
            h = int(self._split.winfo_height())
            if h < 80:
                h = PANEL_H_LIST
            # Width is owned by the horizontal sash when the rail is in the paned.
            if getattr(self, "_history_in_paned", False) and self._history_expanded:
                self._history_wrap.configure(height=h)
            else:
                self._history_wrap.configure(width=_HISTORY_RAIL_WIDTH, height=h)
        except tk.TclError:
            pass

    def _on_h_sash_release(self, _event: object | None = None) -> None:
        if not self._history_expanded:
            return
        try:
            w = int(self._history_wrap.winfo_width())
        except tk.TclError:
            return
        if w < _HISTORY_PANE_MIN:
            return
        self._ui_history_width = w
        save_chat_ui_prefs({"history_width": w})

    def _on_v_sash_release(self, _event: object | None = None) -> None:
        try:
            h = int(self._composer_wrap.winfo_height())
        except tk.TclError:
            return
        if h < _COMPOSER_PANE_MIN:
            return
        self._ui_composer_height = h
        save_chat_ui_prefs({"composer_height": h})

    def _restore_pane_sashes(self) -> None:
        """Apply persisted history width / composer height after first geometry settle."""
        try:
            if self._history_expanded and getattr(self, "_history_in_paned", False):
                total_w = max(int(self._h_paned.winfo_width()), 2)
                sash_x = min(
                    max(self._ui_history_width, _HISTORY_PANE_MIN),
                    max(total_w - _CHAT_PANE_MIN, _HISTORY_PANE_MIN),
                )
                self._h_paned.sash_place(0, sash_x, 0)
            total_h = max(int(self._v_paned.winfo_height()), 2)
            sash_y = max(
                total_h - max(self._ui_composer_height, _COMPOSER_PANE_MIN),
                _CONV_PANE_MIN,
            )
            self._v_paned.sash_place(0, 0, sash_y)
        except tk.TclError:
            pass
        # Second pass once the window has real size (idle can still be ~1px).
        self.after(80, self._restore_pane_sashes_late)

    def _restore_pane_sashes_late(self) -> None:
        try:
            if self._history_expanded and getattr(self, "_history_in_paned", False):
                total_w = max(int(self._h_paned.winfo_width()), 2)
                if total_w > _HISTORY_PANE_MIN + _CHAT_PANE_MIN:
                    sash_x = min(
                        max(self._ui_history_width, _HISTORY_PANE_MIN),
                        total_w - _CHAT_PANE_MIN,
                    )
                    self._h_paned.sash_place(0, sash_x, 0)
            total_h = max(int(self._v_paned.winfo_height()), 2)
            if total_h > _CONV_PANE_MIN + _COMPOSER_PANE_MIN:
                sash_y = max(
                    total_h - max(self._ui_composer_height, _COMPOSER_PANE_MIN),
                    _CONV_PANE_MIN,
                )
                self._v_paned.sash_place(0, 0, sash_y)
        except tk.TclError:
            pass

    def _apply_history_expanded(self) -> None:
        if self._history_expanded:
            if not getattr(self, "_history_in_paned", False):
                try:
                    self._h_paned.insert(
                        0,
                        self._history_wrap,
                        minsize=_HISTORY_PANE_MIN,
                        width=self._ui_history_width,
                    )
                    self._history_in_paned = True
                except tk.TclError:
                    pass
            self._history_chevron.configure(text="‹", fg=self._pc["accent"])
            self.after_idle(self._sync_history_rail_height)
            self.after_idle(self._repaint_history_rail)
            self.after_idle(self._restore_pane_sashes)
        else:
            if getattr(self, "_history_in_paned", False):
                try:
                    self._ui_history_width = max(
                        _HISTORY_PANE_MIN, int(self._history_wrap.winfo_width())
                    )
                    save_chat_ui_prefs({"history_width": self._ui_history_width})
                except tk.TclError:
                    pass
                try:
                    self._h_paned.forget(self._history_wrap)
                except tk.TclError:
                    pass
                self._history_in_paned = False
            self._history_chevron.configure(text="›", fg=self._pc["muted"])

    def _clear_history_rows(self) -> None:
        for child in list(self._history_inner.winfo_children()):
            try:
                child.destroy()
            except tk.TclError:
                pass
        self._history_row_widgets = []
        self._history_id_by_index = []
        try:
            self._history_canvas.configure(scrollregion=(0, 0, 0, 0))
            self._history_canvas.yview_moveto(0)
        except tk.TclError:
            pass

    def _embed_history_row(self, widget: tk.Misc) -> None:
        """Pack a row into the canvas inner frame (hit-test safe; no Text embeds)."""
        try:
            widget.pack(in_=self._history_inner, fill="x", anchor="w")
        except tk.TclError:
            try:
                widget.pack(fill="x", anchor="w")
            except tk.TclError:
                return
        self._bind_history_row_wheel(widget)
        self._history_row_widgets.append(widget)
        try:
            self._history_canvas.configure(scrollregion=self._history_canvas.bbox("all"))
        except tk.TclError:
            pass

    def _bind_history_row_wheel(self, widget: tk.Misc) -> None:
        """Row frames steal Windows MouseWheel — forward every notch to the canvas."""

        def _wheel(event: Any) -> str | None:
            return self._on_history_canvas_mousewheel(event)

        def _enter(_e: object | None = None) -> None:
            try:
                self._history_canvas.focus_set()
            except tk.TclError:
                pass

        try:
            widget.bind("<MouseWheel>", _wheel, add="+")
            widget.bind("<Button-4>", _wheel, add="+")
            widget.bind("<Button-5>", _wheel, add="+")
            widget.bind("<Enter>", _enter, add="+")
        except tk.TclError:
            return
        try:
            children = list(widget.winfo_children())
        except tk.TclError:
            return
        for child in children:
            self._bind_history_row_wheel(child)

    def _history_row_bg(self, *, active: bool = False, hover: bool = False) -> str:
        if active:
            return self._pc.get("menu_hover", "#1a1f35")
        if hover:
            return self._pc.get("overlay", "#1a1a1e")
        return self._pc["elevated"]

    def _bind_history_row_hover(self, row: tk.Frame, *, is_active: bool) -> None:
        """Hover paint; idle/hover colors refresh when active chat changes (no rebind stack)."""
        self._set_history_row_chrome(row, active=is_active)
        if getattr(row, "_pc_hover_bound", False):
            return

        def _enter(_e: object | None = None, r: tk.Frame = row) -> None:
            bg = getattr(r, "_pc_bg_hover", None)
            if bg:
                self._paint_history_row_bg(r, bg)

        def _leave(_e: object | None = None, r: tk.Frame = row) -> None:
            try:
                x, y = r.winfo_pointerxy()
                under = r.winfo_containing(x, y)
                if under is not None and widget_is_under(r, under):
                    return
            except tk.TclError:
                pass
            bg = getattr(r, "_pc_bg_idle", None)
            if bg:
                self._paint_history_row_bg(r, bg)

        row.bind("<Enter>", _enter, add="+")
        row.bind("<Leave>", _leave, add="+")
        for child in row.winfo_children():
            child.bind("<Enter>", _enter, add="+")
            child.bind("<Leave>", _leave, add="+")
        row._pc_hover_bound = True

    def _paint_history_row_bg(self, row: tk.Frame, bg: str) -> None:
        try:
            row.configure(bg=bg)
            for child in row.winfo_children():
                child.configure(bg=bg)
        except tk.TclError:
            pass

    def _set_history_row_chrome(self, row: tk.Frame, *, active: bool) -> None:
        """Apply active/idle chrome to one rail row (bg + title color)."""
        bg = self._history_row_bg(active=active)
        hover = self._history_row_bg(active=active, hover=True)
        fg = self._pc["accent"] if active else self._pc["fg"]
        muted = self._pc.get("subtle") or self._pc.get("muted") or "#71717a"
        row._pc_is_active = active
        row._pc_bg_idle = bg
        row._pc_bg_hover = hover
        try:
            row.configure(bg=bg)
            for child in row.winfo_children():
                child.configure(bg=bg)
                if isinstance(child, tk.Label):
                    text = str(child.cget("text") or "")
                    if text in (
                        _HISTORY_ICON_DELETE,
                        _HISTORY_ICON_ARCHIVE,
                        _HISTORY_ICON_RESTORE,
                        _HISTORY_ICON_EXPORT,
                    ):
                        child.configure(fg=muted)
                    else:
                        child.configure(fg=fg)
        except tk.TclError:
            pass

    def _sync_history_active_styles(self) -> None:
        """Move the chromatic active highlight without destroying rail rows."""
        active_id = self._active_chat_id
        for row in list(getattr(self, "_history_row_widgets", []) or []):
            cid = getattr(row, "_pc_chat_id", None)
            if not isinstance(cid, str) or not cid:
                continue
            self._set_history_row_chrome(row, active=bool(cid == active_id))

    def _add_history_header(self, label: str) -> None:
        elev = self._pc["elevated"]
        muted = self._pc.get("subtle") or self._pc.get("muted") or "#71717a"
        hdr = tk.Label(
            self._history_inner,
            text=f"— {label} —",
            bg=elev,
            fg=muted,
            font=ui_font(8),
            anchor="w",
            padx=4,
            pady=1,
        )
        self._embed_history_row(hdr)
        self._history_id_by_index.append("")

    def _add_history_chat_row(self, chat: dict[str, Any], *, archived: bool = False) -> None:
        cid = str(chat.get("id") or "")
        title = str(chat.get("title") or "New chat")
        if len(title) > 28:
            title = title[:25] + "…"
        is_active = bool(cid and cid == self._active_chat_id)
        bg = self._history_row_bg(active=is_active)
        fg = self._pc["accent"] if is_active else self._pc["fg"]
        muted = self._pc.get("subtle") or self._pc.get("muted") or "#71717a"

        row = tk.Frame(self._history_inner, bg=bg, height=_HISTORY_ROW_H)
        row.pack_propagate(False)
        row._pc_chat_id = cid  # used by in-place active highlight sync

        # Right-side icons first so title expands into remaining space.
        # Visual order L→R: title · archive · export · delete
        del_btn = tk.Label(
            row,
            text=_HISTORY_ICON_DELETE,
            bg=bg,
            fg=muted,
            font=ui_font(10),
            cursor="hand2",
            padx=3,
        )
        del_btn.pack(side="right")

        def _on_del(_e: object | None = None, i: str = cid) -> str:
            self.after_idle(lambda chat_id=i: self._delete_history_chat(chat_id))
            return "break"

        del_btn.bind("<Button-1>", _on_del)

        export_btn = tk.Label(
            row,
            text=_HISTORY_ICON_EXPORT,
            bg=bg,
            fg=muted,
            font=ui_font(9),
            cursor="hand2",
            padx=3,
        )
        export_btn.pack(side="right")

        def _on_export(_e: object | None = None, i: str = cid) -> str:
            self.after_idle(lambda chat_id=i: self._export_history_chat(chat_id))
            return "break"

        export_btn.bind("<Button-1>", _on_export)

        arch_glyph = _HISTORY_ICON_RESTORE if archived else _HISTORY_ICON_ARCHIVE
        arch_tip = "Restore" if archived else "Archive"
        arch_btn = tk.Label(
            row,
            text=arch_glyph,
            bg=bg,
            fg=muted,
            font=ui_font(9),
            cursor="hand2",
            padx=3,
        )
        arch_btn.pack(side="right")

        def _on_arch(_e: object | None = None, i: str = cid, a: bool = archived) -> str:
            if a:
                self.after_idle(lambda chat_id=i: self._unarchive_history_chat(chat_id))
            else:
                self.after_idle(lambda chat_id=i: self._archive_history_chat(chat_id))
            return "break"

        arch_btn.bind("<Button-1>", _on_arch)

        title_lbl = tk.Label(
            row,
            text=title,
            bg=bg,
            fg=fg,
            font=ui_font(9),
            anchor="w",
            cursor="hand2",
            padx=4,
        )
        title_lbl.pack(side="left", fill="both", expand=True)

        def _on_select(_e: object | None = None, i: str = cid) -> str:
            if i:
                self.after_idle(lambda chat_id=i: self._select_chat(chat_id))
            return "break"

        title_lbl.bind("<Button-1>", _on_select)
        row.bind("<Button-1>", _on_select)

        self._bind_history_row_hover(row, is_active=is_active)

        bind_chrome_tooltip(arch_btn, arch_tip, colors=self._pc)
        bind_chrome_tooltip(export_btn, "Export", colors=self._pc)
        bind_chrome_tooltip(del_btn, "Delete", colors=self._pc)

        self._embed_history_row(row)
        self._history_id_by_index.append(cid)

    def _set_history_status(self, text: str) -> None:
        try:
            self.status_label.configure(text=text, foreground=self._pc["muted"])
        except tk.TclError:
            pass

    def _repaint_history_rail(self) -> None:
        mem_chats = list(self._history_state.get("chats") or [])
        try:
            disk = chat_history.load_history()
            disk_chats = list(disk.get("chats") or [])
            if disk_chats:
                self._history_state = {
                    **disk,
                    "activeChatId": self._active_chat_id,
                }
            elif mem_chats:
                self._history_state = {
                    **self._history_state,
                    "activeChatId": self._active_chat_id,
                    "chats": mem_chats,
                }
        except Exception:
            if mem_chats:
                self._history_state = {
                    **self._history_state,
                    "activeChatId": self._active_chat_id,
                    "chats": mem_chats,
                }
        try:
            self._sync_history_rail_height()
        except tk.TclError:
            pass

        q = ""
        try:
            q = str(getattr(self, "_history_search_var", None) and self._history_search_var.get() or "").strip()
        except Exception:
            q = ""
        try:
            self._clear_history_rows()
        except tk.TclError:
            return
        if q:
            hits = chat_history.search_chats(self._history_state, q, limit=40)
            if not hits:
                empty = tk.Label(
                    self._history_inner,
                    text="(No matches)",
                    bg=self._pc["elevated"],
                    fg=self._pc.get("subtle") or self._pc["muted"],
                    font=ui_font(9),
                    anchor="w",
                    padx=6,
                    pady=6,
                )
                self._embed_history_row(empty)
                self._prepend_history_wheel_tag(self._history_wrap)
                self.after_idle(self._on_history_canvas_configure)
                return
            self._add_history_header("Matches")
            for chat in hits:
                self._add_history_chat_row(chat, archived=bool(chat.get("archived")))
            self._prepend_history_wheel_tag(self._history_wrap)
            try:
                self._history_canvas.yview_moveto(0)
            except tk.TclError:
                pass
            self.after_idle(self._on_history_canvas_configure)
            self.after_idle(self._on_history_inner_configure)
            return

        summaries = chat_summaries_from_state(self._history_state)
        active, archived = split_active_and_archived(summaries)
        buckets = group_chats_by_recency(active)
        if not buckets and not archived:
            empty = tk.Label(
                self._history_inner,
                text="(No chats yet)",
                bg=self._pc["elevated"],
                fg=self._pc.get("subtle") or self._pc["muted"],
                font=ui_font(9),
                anchor="w",
                padx=6,
                pady=6,
            )
            self._embed_history_row(empty)
            self._prepend_history_wheel_tag(self._history_wrap)
            self.after_idle(self._on_history_canvas_configure)
            return
        for bucket in buckets:
            label = _HISTORY_BUCKET_LABELS.get(bucket["id"], bucket["id"])
            self._add_history_header(label)
            for chat in bucket["chats"]:
                self._add_history_chat_row(chat, archived=False)
        if archived:
            self._add_history_header(_HISTORY_BUCKET_LABELS["archived"])
            for chat in archived:
                self._add_history_chat_row(chat, archived=True)
        self._prepend_history_wheel_tag(self._history_wrap)
        try:
            self._history_canvas.yview_moveto(0)
        except tk.TclError:
            pass
        self.after_idle(self._on_history_canvas_configure)
        self.after_idle(self._on_history_inner_configure)

    def _restore_history_chat_selection(self) -> None:
        """Re-paint so the active chat row keeps accent styling."""
        self._repaint_history_rail()

    def _on_history_listbox_select(self, _event: object | None = None) -> None:
        # Kept for older call sites; row clicks call ``_select_chat`` directly.
        return

    def _blank_after_history_remove(self, removed_id: str) -> None:
        """If the removed/archived chat was open, clear the conversation panel."""
        if self._active_chat_id != removed_id:
            return
        self._ask_generation = int(getattr(self, "_ask_generation", 0)) + 1
        try:
            self._cancel_stream_job()
        except Exception:
            pass
        self._messages = []
        self._active_chat_id = None
        try:
            self._show_transcript_placeholder()
        except tk.TclError:
            pass

    def _archive_history_chat(self, chat_id: str) -> None:
        if not chat_id:
            return
        state = chat_history.archive_chat(self._history_state, chat_id)
        try:
            chat_history.save_history(state)
        except OSError:
            self._set_history_status("Could not archive chat.")
            return
        self._history_state = state
        self._blank_after_history_remove(chat_id)
        self._repaint_history_rail()
        self._set_history_status("Chat archived")

    def _unarchive_history_chat(self, chat_id: str) -> None:
        if not chat_id:
            return
        state = chat_history.unarchive_chat(self._history_state, chat_id)
        try:
            chat_history.save_history(state)
        except OSError:
            self._set_history_status("Could not restore chat.")
            return
        self._history_state = state
        self._repaint_history_rail()
        self._set_history_status("Chat restored")

    def _export_history_chat(self, chat_id: str) -> None:
        """Save As markdown via native explorer — keeps Vault open (chrome modal)."""
        if not chat_id:
            return
        chat = next(
            (c for c in (self._history_state.get("chats") or []) if c.get("id") == chat_id),
            None,
        )
        if not isinstance(chat, dict):
            self._set_history_status("Chat not found.")
            return
        # Same stem as Hub / zip export — never raw UUID or bare /run skill id.
        default_name = f"{chat_history.export_basename_for_chat(chat)}.md"
        top = self.winfo_toplevel()
        begin = getattr(top, "begin_chrome_modal", None)
        end = getattr(top, "end_chrome_modal", None)
        if callable(begin):
            try:
                begin()
            except Exception:
                pass
        try:
            path = filedialog.asksaveasfilename(
                parent=top,
                title="Export chat",
                defaultextension=".md",
                filetypes=[
                    ("Markdown", "*.md"),
                    ("Text", "*.txt"),
                    ("All files", "*.*"),
                ],
                initialfile=default_name,
            )
        finally:
            if callable(end):
                try:
                    end()
                except Exception:
                    pass
        if not path:
            return
        body = chat_history.format_chat_markdown(chat)
        try:
            Path(path).write_text(body, encoding="utf-8")
        except OSError:
            self._set_history_status("Could not export chat.")
            return
        self._set_history_status("Chat exported")

    def _delete_history_chat(self, chat_id: str) -> None:
        if not chat_id:
            return
        title = next(
            (
                str(c.get("title") or "chat")
                for c in (self._history_state.get("chats") or [])
                if c.get("id") == chat_id
            ),
            "chat",
        )
        if not ask_yes_no(
            self,
            "Delete chat",
            f'Delete "{title}"? This cannot be undone.',
            colors=self._pc,
        ):
            return
        state = chat_history.delete_chat(self._history_state, chat_id)
        try:
            chat_history.save_history(state)
        except OSError:
            self._set_history_status("Could not delete chat.")
            return
        self._history_state = state
        self._blank_after_history_remove(chat_id)
        self._repaint_history_rail()
        self._set_history_status("Chat deleted")

    def _load_chat_history(self) -> None:
        state = chat_history.load_history()
        self._history_state = state
        self._active_chat_id = state.get("activeChatId")
        chat = next(
            (c for c in state.get("chats") or [] if c.get("id") == self._active_chat_id),
            None,
        )
        if chat and isinstance(chat.get("messages"), list):
            self._messages = [
                {"role": str(m.get("role") or ""), "content": str(m.get("content") or "")}
                for m in chat["messages"]
                if isinstance(m, dict)
            ]
            self._render_transcript_from_messages()
            self._apply_chat_route(chat)
        else:
            self._messages = []
            self._show_transcript_placeholder()
        self._sync_history_rail_height()
        self._repaint_history_rail()

    def _route_snapshot(self) -> tuple[str | None, str | None]:
        """Current fixed provider/model from the Route/Model combos (if fixed)."""
        ov = self._current_route_override()
        if str(ov.get("route_mode") or "") != "fixed":
            return None, None
        prov = str(ov.get("provider") or "").strip() or None
        mid = str(ov.get("model_id") or "").strip() or None
        return prov, mid

    def _apply_chat_route(self, chat: dict[str, Any]) -> None:
        """Restore Route/Model from a chat's lastProvider/lastModel."""
        prov = str(chat.get("lastProvider") or "").strip()
        mid = str(chat.get("lastModel") or "").strip()
        if not prov or not mid:
            return
        self._suppress_route_trace = True
        try:
            if prov not in self._providers:
                self._providers = sorted({*self._providers, prov}, key=str.lower)
                self.route_combo.configure(
                    values=route_combo_values(self._providers, free_tier=not self._owned)
                )
            self.route_var.set(prov)
            self._sync_model_combo(preferred_model=mid)
            if mid and is_favorited(self._favorites, prov, mid):
                self.model_var.set(f"{_MODEL_FAV_PREFIX}{mid}")
            else:
                self.model_var.set(mid)
            self._sync_fixed_widgets()
            self._refresh_star_button()
        finally:
            self._suppress_route_trace = False
        # Persist so the next ask uses this chat's model even if daemon prefs lagged.
        self._persist_route_prefs()
        try:
            self.status_label.configure(
                text=f"Model: {mid}",
                foreground=self._pc["muted"],
            )
        except tk.TclError:
            pass

    def _upsert_messages_to_history(
        self,
        messages: list[dict[str, str]],
        *,
        chat_id: str | None = None,
        force_retitle: bool = False,
        last_provider: str | None = None,
        last_model: str | None = None,
    ) -> str:
        """Write ``messages`` into history.json and memory. Returns chat id."""
        if not messages:
            raise ValueError("messages required")
        cid = chat_id or self._active_chat_id or str(uuid.uuid4())
        existing = next(
            (c for c in (self._history_state.get("chats") or []) if c.get("id") == cid),
            None,
        )
        derived = chat_history.title_from_messages(messages)
        prior_title = str((existing or {}).get("title") or "").strip()
        if force_retitle and derived != "New chat":
            title = derived
        else:
            title = derived if derived != "New chat" else (prior_title or "New chat")
        snap_prov, snap_mid = self._route_snapshot()
        prov = (last_provider or snap_prov or (existing or {}).get("lastProvider") or "")
        mid = (last_model or snap_mid or (existing or {}).get("lastModel") or "")
        chat = {
            "id": cid,
            "title": title,
            "messages": list(messages),
            "createdAt": (existing or {}).get("createdAt") or _chat_iso_now(),
            "updatedAt": _chat_iso_now(),
            "source": (existing or {}).get("source") or "vault",
        }
        if (existing or {}).get("archived"):
            chat["archived"] = True
        if str(prov).strip():
            chat["lastProvider"] = str(prov).strip()
        if str(mid).strip():
            chat["lastModel"] = str(mid).strip()
        state = chat_history.upsert_chat(self._history_state, chat)
        state = chat_history.enforce_cap(state)
        chat_history.save_history(state)
        self._history_state = state
        return cid

    def _persist_active_chat(self, *, force_retitle: bool = False) -> str | None:
        """Upsert current messages into history.json. Returns chat id, or None if empty."""
        if not self._messages:
            return None
        chat_id = self._upsert_messages_to_history(
            list(self._messages),
            chat_id=self._active_chat_id,
            force_retitle=force_retitle,
        )
        self._active_chat_id = chat_id
        self._repaint_history_rail()
        return chat_id

    def _ensure_history_rail_open(self) -> None:
        """Show the Chats sidebar so a just-parked conversation is visible."""
        if not self._history_expanded:
            self._history_expanded = True
            self._apply_history_expanded()
            try:
                save_chat_ui_prefs({"history_expanded": True})
            except Exception:
                pass
        self._sync_history_rail_height()

    def _new_chat(self) -> None:
        """Park the current conversation into the Chats rail + disk, then open a blank Ask."""
        snap_messages = [
            {"role": str(m.get("role") or ""), "content": str(m.get("content") or "")}
            for m in (self._messages or [])
            if isinstance(m, dict) and str(m.get("content") or "").strip()
        ]
        snap_id = self._active_chat_id or str(uuid.uuid4())

        # Invalidate any in-flight ask so a late reply cannot repaint this screen.
        self._ask_generation = int(getattr(self, "_ask_generation", 0)) + 1
        try:
            self._cancel_stream_job()
        except Exception:
            pass
        self._stream_turn_start = None
        self._stream_body_start = None
        self._stream_awaiting_first_delta = False
        self._thinking_started = False
        self._thinking_buffer = ""
        self._think_parser = None
        self._clear_ask_busy()

        # Clear Chat panel first — never block blanking on disk / rail paint.
        self._messages = []
        self._active_chat_id = None
        try:
            self._show_transcript_placeholder()
        except tk.TclError:
            pass

        parked = False
        if snap_messages:
            try:
                self._upsert_messages_to_history(
                    snap_messages,
                    chat_id=snap_id,
                    force_retitle=True,
                )
                parked = True
            except Exception:
                try:
                    self.status_label.configure(
                        text="Could not save chat to disk.",
                        foreground=self._pc["danger"],
                    )
                except tk.TclError:
                    pass

        self._history_state = chat_history.set_active_chat(self._history_state, None)
        try:
            chat_history.save_history(self._history_state)
        except OSError:
            pass

        try:
            self._ensure_history_rail_open()
            self._sync_history_rail_height()
            self._repaint_history_rail()
        except Exception:
            pass
        if parked:
            try:
                self.status_label.configure(text="New chat", foreground=self._pc["muted"])
            except tk.TclError:
                pass
        try:
            self.composer.focus_set()
        except tk.TclError:
            pass

    def _select_chat(self, chat_id: str) -> None:
        if chat_id and chat_id == self._active_chat_id:
            # Still refresh chrome in case hover left the row looking wrong.
            self._sync_history_active_styles()
            return
        chat = next(
            (c for c in (self._history_state.get("chats") or []) if c.get("id") == chat_id),
            None,
        )
        if chat is None:
            return
        # Park current transcript; in-flight completion still persists via ask_chat_id.
        try:
            if self._messages:
                self._persist_active_chat()
        except Exception:
            pass
        # Invalidate UI stream for the chat we're leaving — do not block rail clicks while busy.
        self._ask_generation = int(getattr(self, "_ask_generation", 0)) + 1
        try:
            self._cancel_stream_job()
        except Exception:
            pass
        self._stream_turn_start = None
        self._stream_body_start = None
        self._stream_awaiting_first_delta = False
        self._thinking_started = False
        self._thinking_buffer = ""
        self._think_parser = None
        self._clear_ask_busy()

        self._active_chat_id = chat_id
        self._history_state = chat_history.set_active_chat(self._history_state, chat_id)
        try:
            chat_history.save_history(self._history_state)
        except OSError:
            pass
        # Move chromatic highlight first (in-place — never destroy the clicked row).
        self._sync_history_active_styles()
        msgs = chat.get("messages") or []
        self._messages = []
        for m in msgs:
            if not isinstance(m, dict):
                continue
            row = {
                "role": str(m.get("role") or ""),
                "content": str(m.get("content") or ""),
            }
            if m.get("thinking"):
                row["thinking"] = str(m.get("thinking") or "")
            if m.get("at"):
                row["at"] = str(m.get("at") or "")
            self._messages.append(row)
        try:
            self._render_transcript_from_messages()
            self._apply_chat_route(chat)
        except Exception:
            # Keep highlight/active even if a long completion fails to render.
            try:
                self.status_label.configure(
                    text="Could not fully load chat",
                    foreground=self._pc["warn"],
                )
            except tk.TclError:
                pass

    def _render_transcript_from_messages(self) -> None:
        """Rebuild Conversation from ``self._messages`` (markdown for assistants)."""
        self._cancel_stream_job()
        self._stream_turn_start = None
        self._stream_body_start = None
        self._clear_action_handlers()
        if not self._messages:
            self._show_transcript_placeholder()
            return
        self.transcript.configure(state="normal")
        self.transcript.delete("1.0", tk.END)
        self._transcript_empty = False
        for idx, msg in enumerate(self._messages):
            role = str(msg.get("role") or "")
            content = redact_secrets_in_text(str(msg.get("content") or ""))
            if role == "user":
                if idx > 0:
                    self.transcript.insert(tk.END, "\n")
                self.transcript.insert(tk.END, f"You: {content}\n", "user")
            elif role == "assistant":
                self.transcript.insert(tk.END, "Ask:\n", "assistant")
                insert_markdown(self.transcript, content, base_tag="assistant")
                if not content.endswith("\n"):
                    self.transcript.insert(tk.END, "\n")
                self._embed_assistant_actions(idx, content)
            else:
                self.transcript.insert(tk.END, f"{content}\n", "meta")
        self.transcript.see(tk.END)
        self._lock_transcript()

    def _append_assistant_markdown(self, content: str) -> None:
        self.transcript.configure(state="normal")
        if getattr(self, "_transcript_empty", False):
            self.transcript.delete("1.0", tk.END)
            self._transcript_empty = False
        self.transcript.insert(tk.END, "Ask:\n", "assistant")
        insert_markdown(self.transcript, content, base_tag="assistant")
        if not content.endswith("\n"):
            self.transcript.insert(tk.END, "\n")
        index = len(self._messages) - 1
        self._embed_assistant_actions(index, content)
        self.transcript.see(tk.END)
        self._lock_transcript()

    def _on_transcript_key(self, event: tk.Event) -> str | None:
        """Block typing in Chat; allow Ctrl+C / Ctrl+A for selection copy."""
        state = int(getattr(event, "state", 0) or 0)
        key = str(getattr(event, "keysym", "") or "").lower()
        if (state & 0x4) and key in ("c", "a"):
            return None
        return "break"

    def _lock_transcript(self) -> None:
        """Finish a Chat write. Keep state=normal so Copy/Fork/Redo tags receive clicks."""
        try:
            self.transcript.configure(state="normal")
        except tk.TclError:
            pass

    def _clear_action_handlers(self) -> None:
        for tag in list(getattr(self, "_action_tag_list", []) or []):
            try:
                self.transcript.tag_unbind(tag, "<Button-1>")
                self.transcript.tag_unbind(tag, "<Enter>")
                self.transcript.tag_unbind(tag, "<Leave>")
                self.transcript.tag_delete(tag)
            except tk.TclError:
                pass
        self._action_handlers = {}
        self._action_tag_list = []
        self._action_buttons = []

    def _embed_assistant_actions(self, index: int, content: str) -> None:
        """Insert clickable Copy / Fork / Redo as Text tags (not window embeds).

        ``window_create`` under a Canvas-hosted Text is unreliable on Windows —
        embeds paint blank. Tagged text always shows.
        """
        from tray.powercore_chrome_widgets import PowerCoreChromeTooltip

        muted = self._pc.get("muted") or "#a1a1aa"
        # Gap between answer body and the action row.
        self.transcript.insert(tk.END, "\n", "action_bar")
        enabled = not self._busy
        # Icon-chip labels (Tk Text cannot host SVG; tooltips carry the words).
        specs = (
            ("⎘", "Copy", lambda c=content: self._copy_assistant_reply(c)),
            ("⑂", "Fork", lambda i=index: self._fork_from_assistant(i)),
            ("↻", "Redo", lambda i=index: self._redo_from_assistant(i)),
        )
        tip_mgr = PowerCoreChromeTooltip.for_widget(self.transcript, colors=self._pc)
        for i, (label, tip_label, cmd) in enumerate(specs):
            self._action_seq = int(getattr(self, "_action_seq", 0)) + 1
            tag = f"qa_act_{self._action_seq}"
            style = "action_bar" if enabled else "action_bar_disabled"
            self.transcript.tag_configure(
                tag,
                foreground=muted if enabled else self._pc.get("subtle", muted),
                font=ui_font(11),
            )
            self._action_handlers[tag] = cmd
            self._action_tag_list.append(tag)

            def _click(
                _event: object | None = None,
                t: str = tag,
            ) -> str:
                if self._busy:
                    return "break"
                action = self._action_handlers.get(t)
                if callable(action):
                    action()
                return "break"

            def _enter(
                event: Any,
                t: str = tag,
                tip: str = tip_label,
            ) -> None:
                if self._busy:
                    return
                try:
                    self.transcript.configure(cursor="hand2")
                    self.transcript.tag_configure(t, foreground=self._pc["fg"])
                except tk.TclError:
                    pass
                tip_mgr.schedule_at(
                    self.transcript,
                    tip,
                    x_root=int(getattr(event, "x_root", 0) or 0),
                    y_root=int(getattr(event, "y_root", 0) or 0),
                )

            def _leave(
                _event: object | None = None,
                t: str = tag,
            ) -> None:
                tip_mgr.cancel()
                try:
                    self.transcript.configure(cursor="xterm")
                    fg = muted if not self._busy else self._pc.get("subtle", muted)
                    self.transcript.tag_configure(t, foreground=fg)
                except tk.TclError:
                    pass

            self.transcript.tag_bind(tag, "<Button-1>", _click)
            self.transcript.tag_bind(tag, "<Enter>", _enter)
            self.transcript.tag_bind(tag, "<Leave>", _leave)
            if i:
                self.transcript.insert(tk.END, "  ", style)
            self.transcript.insert(tk.END, label, (style, tag))
        at_raw = ""
        try:
            if 0 <= index < len(self._messages):
                at_raw = str(self._messages[index].get("at") or "")
        except Exception:
            at_raw = ""
        ago = format_ago(at_raw) if at_raw else ""
        if ago:
            self.transcript.insert(tk.END, "  ", "action_bar")
            self.transcript.insert(tk.END, ago, "action_bar")
        self.transcript.insert(tk.END, "\n", "action_bar")

    def _set_action_buttons_enabled(self, enabled: bool) -> None:
        muted = self._pc.get("muted") or "#a1a1aa"
        subtle = self._pc.get("subtle", muted)
        fg = muted if enabled else subtle
        for tag in list(getattr(self, "_action_tag_list", []) or []):
            try:
                self.transcript.tag_configure(tag, foreground=fg)
            except tk.TclError:
                continue

    def _cancel_stream_job(self) -> None:
        job = self._stream_job
        self._stream_job = None
        if job is not None:
            try:
                self.after_cancel(job)
            except (tk.TclError, ValueError):
                pass
        think = self._think_job
        self._think_job = None
        if think is not None:
            try:
                self.after_cancel(think)
            except (tk.TclError, ValueError):
                pass

    def _begin_streaming_assistant(self) -> None:
        """Open an Ask turn with an animated Thinking… line until tokens arrive."""
        self._cancel_stream_job()
        self._think_parser = ThinkingStreamParser()
        self._thinking_buffer = ""
        self._thinking_started = False
        self.transcript.configure(state="normal")
        if getattr(self, "_transcript_empty", False):
            self.transcript.delete("1.0", tk.END)
            self._transcript_empty = False
        self._stream_turn_start = self.transcript.index("end-1c")
        self.transcript.insert(tk.END, "Ask:\n", "assistant")
        # Sticky mark so Thinking… replace never drifts into append-only overflow.
        try:
            self.transcript.mark_set("pc_stream_body", "end-1c")
            self.transcript.mark_gravity("pc_stream_body", tk.LEFT)
        except tk.TclError:
            pass
        self._stream_body_start = "pc_stream_body"
        self._think_phase = 0
        self.transcript.insert(tk.END, "Thinking", "meta")
        self._stream_awaiting_first_delta = True
        self._stream_buffer = ""
        self.transcript.see(tk.END)
        self._lock_transcript()
        self._tick_thinking_animation()

    def _tick_thinking_animation(self) -> None:
        if not self._stream_awaiting_first_delta or not self._stream_body_start:
            self._think_job = None
            return
        if self._thinking_started:
            # Real thought tokens are already on screen — stop the placeholder.
            self._think_job = None
            return
        dots = "." * (self._think_phase % 4)
        self._think_phase += 1
        try:
            self.transcript.configure(state="normal")
            self.transcript.delete(self._stream_body_start, tk.END)
            self.transcript.insert(self._stream_body_start, f"Thinking{dots}", "meta")
            self.transcript.see(tk.END)
            self._lock_transcript()
        except tk.TclError:
            self._think_job = None
            return
        self._think_job = self.after(420, self._tick_thinking_animation)

    def _clear_streaming_turn(self) -> None:
        self._cancel_stream_job()
        start = self._stream_turn_start
        self._stream_turn_start = None
        self._stream_body_start = None
        self._stream_awaiting_first_delta = False
        self._thinking_started = False
        self._thinking_buffer = ""
        self._think_parser = None
        if not start:
            return
        self.transcript.configure(state="normal")
        try:
            self.transcript.delete(start, tk.END)
        except tk.TclError:
            pass
        self._lock_transcript()

    def _stop_thinking_placeholder(self) -> None:
        if self._think_job is not None:
            try:
                self.after_cancel(self._think_job)
            except (tk.TclError, ValueError):
                pass
            self._think_job = None

    def _append_live_thinking(self, text: str) -> None:
        """Show real model self-talk instead of the empty Thinking… spinner."""
        if not text:
            return
        if int(getattr(self, "_live_ask_generation", -1)) != int(
            getattr(self, "_ask_generation", 0)
        ):
            return
        self._stop_thinking_placeholder()
        self.transcript.configure(state="normal")
        if self._stream_awaiting_first_delta and not self._thinking_started:
            body = self._stream_body_start
            if body:
                try:
                    self.transcript.delete(body, tk.END)
                except tk.TclError:
                    pass
            self.transcript.insert(tk.END, "Thinking:\n", "meta")
            self._thinking_started = True
            try:
                self.transcript.mark_set("pc_stream_body", "end-1c")
                self.transcript.mark_gravity("pc_stream_body", tk.LEFT)
            except tk.TclError:
                pass
        self._thinking_buffer += text
        self.transcript.insert(tk.END, text, "meta")
        self.transcript.see(tk.END)
        self._lock_transcript()

    def _append_live_delta(self, text: str) -> None:
        if not text:
            return
        if int(getattr(self, "_live_ask_generation", -1)) != int(
            getattr(self, "_ask_generation", 0)
        ):
            return
        self._stop_thinking_placeholder()
        self.transcript.configure(state="normal")
        if self._stream_awaiting_first_delta:
            body = self._stream_body_start
            if body and not self._thinking_started:
                try:
                    self.transcript.delete(body, tk.END)
                except tk.TclError:
                    pass
            elif self._thinking_started:
                self.transcript.insert(tk.END, "\n", "meta")
            self._stream_awaiting_first_delta = False
            try:
                self.transcript.mark_set("pc_stream_body", "end-1c")
                self.transcript.mark_gravity("pc_stream_body", tk.LEFT)
                self._stream_body_start = "pc_stream_body"
            except tk.TclError:
                self._stream_body_start = self.transcript.index("end-1c")
        self._stream_buffer += text
        self.transcript.insert(tk.END, text, "assistant")
        self.transcript.see(tk.END)
        self._lock_transcript()

    def _finish_live_stream(
        self,
        *,
        content: str,
        badge: str = "",
        on_done: Callable[[], None] | None = None,
    ) -> None:
        """Polish streamed plain text into markdown + action row."""
        self._cancel_stream_job()
        fin = finalize_assistant_reply(content)
        answer = fin.answer
        thinking = fin.thinking or self._thinking_buffer
        body_start = self._stream_turn_start or self._stream_body_start
        self.transcript.configure(state="normal")
        if body_start:
            try:
                self.transcript.delete(body_start, tk.END)
            except tk.TclError:
                pass
        self.transcript.insert(tk.END, "Ask:\n", "assistant")
        if thinking.strip():
            self.transcript.insert(tk.END, "Thinking:\n", "meta")
            self.transcript.insert(tk.END, thinking.strip() + "\n", "meta")
        insert_markdown(self.transcript, answer, base_tag="assistant")
        if not answer.endswith("\n"):
            self.transcript.insert(tk.END, "\n")
        index = len(self._messages) - 1
        try:
            self._busy = False
            self._embed_assistant_actions(index, answer)
            _ = badge
            self.transcript.see(tk.END)
            self._lock_transcript()
        finally:
            self._stream_turn_start = None
            self._stream_body_start = None
            self._stream_awaiting_first_delta = False
            self._thinking_started = False
            self._thinking_buffer = ""
            self._think_parser = None
            self._clear_ask_busy()
        if on_done is not None:
            try:
                on_done()
            except Exception:
                pass

    def _reveal_assistant_reply(
        self,
        content: str,
        *,
        badge: str = "",
        on_done: Callable[[], None] | None = None,
    ) -> None:
        """Fallback: chunk a completed reply when live stream is unavailable."""
        self._cancel_stream_job()
        self._clear_streaming_turn()
        # Keep full content (incl. think fences) for finalize; typewriter shows
        # answer only so `<think>` tags never scrub across the panel.
        fin = finalize_assistant_reply(content)
        display = fin.answer
        self._stream_buffer = content
        self._stream_display = display
        self._stream_pos = 0
        self._stream_pending_badge = badge
        self._stream_finalize_cb = on_done
        self.transcript.configure(state="normal")
        self._stream_turn_start = self.transcript.index("end-1c")
        self.transcript.insert(tk.END, "Ask:\n", "assistant")
        if fin.thinking.strip():
            self.transcript.insert(tk.END, "Thinking:\n", "meta")
            self.transcript.insert(tk.END, fin.thinking.strip() + "\n", "meta")
        self._stream_body_start = self.transcript.index("end-1c")
        self.transcript.see(tk.END)
        self._lock_transcript()
        self._tick_assistant_stream()

    def _tick_assistant_stream(self) -> None:
        buf = getattr(self, "_stream_display", None) or self._stream_buffer
        pos = self._stream_pos
        if pos >= len(buf):
            self._finalize_assistant_stream()
            return
        chunk_size = 28 if len(buf) > 400 else 18
        chunk = buf[pos : pos + chunk_size]
        self._stream_pos = pos + len(chunk)
        self.transcript.configure(state="normal")
        self.transcript.insert(tk.END, chunk, "assistant")
        self.transcript.see(tk.END)
        self._lock_transcript()
        delay_ms = 8 if len(buf) > 1200 else 14
        self._stream_job = self.after(delay_ms, self._tick_assistant_stream)

    def _finalize_assistant_stream(self) -> None:
        self._stream_job = None
        content = self._stream_buffer
        badge = self._stream_pending_badge
        on_done = self._stream_finalize_cb
        self._stream_finalize_cb = None
        self._finish_live_stream(content=content, badge=badge, on_done=on_done)

    def _copy_assistant_reply(self, content: str) -> None:
        if self._busy:
            return
        try:
            self.clipboard_clear()
            self.clipboard_append(content)
            self.status_label.configure(text="Copied", foreground=self._pc["ok"])
        except Exception as exc:
            self.status_label.configure(text=str(exc), foreground=self._pc["danger"])

    def _fork_from_assistant(self, index: int) -> None:
        if self._busy:
            return
        if index < 0 or index >= len(self._messages):
            return
        if self._messages[index].get("role") != "assistant":
            return
        try:
            self._persist_active_chat()
        except OSError as exc:
            self.status_label.configure(
                text=f"Fork failed (save): {exc}",
                foreground=self._pc["danger"],
            )
            return
        chat_id = self._active_chat_id
        if not chat_id:
            return
        state = chat_history.fork_chat(self._history_state, chat_id, through_index=index)
        try:
            chat_history.save_history(state)
        except OSError as exc:
            self.status_label.configure(
                text=f"Fork failed (save): {exc}",
                foreground=self._pc["danger"],
            )
            return
        self._history_state = state
        new_id = state.get("activeChatId")
        if not isinstance(new_id, str):
            return
        self._select_chat(new_id)
        self.status_label.configure(text="Forked chat", foreground=self._pc["ok"])

    def _redo_from_assistant(self, index: int) -> None:
        if self._busy:
            return
        if index < 0 or index >= len(self._messages):
            return
        if self._messages[index].get("role") != "assistant":
            return
        truncated, prior = redo_truncate(self._messages, index)
        if prior is None:
            return
        self._messages = truncated
        self._render_transcript_from_messages()
        try:
            self._persist_active_chat()
        except OSError as exc:
            self.status_label.configure(
                text=f"Redo save failed: {exc}",
                foreground=self._pc["warn"],
            )
        self._run_ask_with_messages()

    def _open_upsell(self) -> None:
        try:
            webbrowser.open(self._upsell_url)
        except Exception:
            messagebox.showinfo("Vincent", self._upsell_url)

    def _show_upsell(self) -> None:
        self._body.pack_forget()
        self._upsell.pack(fill="both", expand=True)

    def _show_body(self) -> None:
        self._upsell.pack_forget()
        self._body.pack(fill="both", expand=True)

    def on_tab_selected(self) -> None:
        self.reload()

    def _err_text(self, body: dict, code: int) -> str:
        detail = body.get("detail") if isinstance(body, dict) else None
        if isinstance(detail, dict):
            return str(detail.get("error") or detail)
        if isinstance(body, dict) and body.get("error"):
            return str(body["error"])
        return f"HTTP {code}"

    def reload(self) -> None:
        if self._busy:
            return
        self._busy = True
        self.status_label.configure(text="Loading…", foreground=self._pc["muted"])

        def work() -> None:
            code_e, ent = self._http("GET", "/v1/rotator/entitlement", None)
            owned = bool(code_e == 200 and ent.get("owned"))
            prefs: dict[str, Any] = dict(self._prefs)
            favorites: dict[str, list[str]] = {}
            providers: list[str] = []
            models: list[dict[str, Any]] = []
            provider_defaults: dict[str, str] = {}
            llm_key_count = 0
            err: str | None = None
            if code_e == 200 and ent.get("suite_upsell_url"):
                self._upsell_url = str(ent["suite_upsell_url"])
            if owned:
                code_p, body_p = self._http("GET", "/v1/rotator/prefs", None)
                code_f, body_f = self._http("GET", "/v1/rotator/favorites", None)
                code_m, body_m = self._http("GET", "/v1/rotator/models", None)
                if code_p == 200 and isinstance(body_p.get("prefs"), dict):
                    prefs = body_p["prefs"]
                elif code_p != 200:
                    err = self._err_text(body_p, code_p)
                if code_f == 200 and isinstance(body_f.get("favorites"), dict):
                    favorites = {
                        str(k): [str(x) for x in v]
                        for k, v in body_f["favorites"].items()
                        if isinstance(v, list)
                    }
                if code_m == 200:
                    models = [r for r in (body_m.get("models") or []) if isinstance(r, dict)]
                    providers = providers_from_models(models)
                elif code_m != 200 and not err:
                    err = self._err_text(body_m, code_m)
            else:
                code_q, body_q = self._http("GET", "/v1/quickask/providers", None)
                if code_q == 200 and isinstance(body_q, dict):
                    if body_q.get("rotator_upsell"):
                        self._upsell_url = str(body_q["rotator_upsell"])
                    llm_key_count = int(body_q.get("llm_key_count") or 0)
                    for row in body_q.get("providers") or []:
                        if not isinstance(row, dict):
                            continue
                        p = str(row.get("provider") or "").strip()
                        if not p:
                            continue
                        providers.append(p)
                        dm = row.get("default_model")
                        if dm:
                            provider_defaults[p] = str(dm).strip()
                    prefs = {
                        **prefs,
                        "route_mode": "fixed",
                        "fixed_provider": providers[0] if providers else None,
                        "fixed_model_id": (
                            provider_defaults.get(providers[0]) if providers else None
                        ),
                        "fallback_to_auto": False,
                    }
                elif code_q != 200:
                    err = self._err_text(body_q, code_q)

            self.after(
                0,
                lambda: self._apply_reload(
                    owned,
                    prefs,
                    favorites,
                    providers,
                    models,
                    err,
                    provider_defaults=provider_defaults,
                    llm_key_count=llm_key_count,
                ),
            )

        threading.Thread(target=work, daemon=True).start()

    def _apply_reload(
        self,
        owned: bool,
        prefs: dict[str, Any],
        favorites: dict[str, list[str]],
        providers: list[str],
        models: list[dict[str, Any]],
        err: str | None,
        *,
        provider_defaults: dict[str, str] | None = None,
        llm_key_count: int = 0,
    ) -> None:
        self._busy = False
        self._owned = owned
        self._provider_defaults = dict(provider_defaults or {})
        self._llm_key_count = int(llm_key_count or 0)
        self._show_body()
        self._prefs = dict(prefs)
        self._favorites = favorites if owned else {}
        self._providers = providers
        self._models = list(models)
        # Ensure fixed provider appears in combo even before models refresh.
        fp = prefs.get("fixed_provider")
        if isinstance(fp, str) and fp.strip() and fp.strip() not in self._providers:
            self._providers = sorted({*self._providers, fp.strip()}, key=str.lower)

        free_tier = not owned
        self._suppress_route_trace = True
        try:
            self.route_combo.configure(
                values=route_combo_values(self._providers, free_tier=free_tier)
            )
            mode = prefs.get("route_mode") or ("fixed" if free_tier else "auto")
            if mode == "fixed" and prefs.get("fixed_provider"):
                self.route_var.set(str(prefs["fixed_provider"]).strip())
            elif free_tier and self._providers:
                self.route_var.set(self._providers[0])
            else:
                self.route_var.set(_ROUTE_AUTO_LOCKED if free_tier else _ROUTE_AUTO_LABEL)
            mid = prefs.get("fixed_model_id")
            if not mid and free_tier:
                prov = self._selected_provider()
                mid = self._provider_defaults.get(prov or "") if prov else ""
            self._sync_model_combo(preferred_model=str(mid).strip() if mid else "")
            self.fallback_var.set(not free_tier)  # no hard pins: a stored False is not honoured
        finally:
            self._suppress_route_trace = False

        self._repaint_favorites()
        self._sync_fixed_widgets()
        self._refresh_star_button()
        self._load_chat_history()
        if err:
            self.status_label.configure(text=err, foreground=self._pc["danger"])
        elif free_tier and self._llm_key_count >= 2:
            self.status_label.configure(
                text=f"Single mode · Rotator pools your {self._llm_key_count} keys",
                foreground=self._pc["violet"],
            )
        elif free_tier:
            self.status_label.configure(
                text="Single mode (BYOK) · Auto needs Rotator",
                foreground=self._pc["muted"],
            )
        else:
            self.status_label.configure(text="Ready", foreground=self._pc["muted"])

    def _selected_provider(self) -> str | None:
        mode, provider = parse_route_combo(self.route_var.get())
        if mode != "fixed":
            return None
        return provider

    def _current_model_id(self) -> str:
        return parse_model_combo_label(self.model_var.get())

    def _favorited_ids_for(self, provider: str | None) -> list[str]:
        if not provider:
            return []
        raw = self._favorites.get(provider) or []
        if not isinstance(raw, list):
            # Case-insensitive key match (API scopes are usually exact).
            for k, v in self._favorites.items():
                if str(k).strip().lower() == provider.lower() and isinstance(v, list):
                    raw = v
                    break
            else:
                return []
        return [str(x).strip() for x in raw if str(x).strip()]

    def _sync_model_combo(self, *, preferred_model: str | None = None) -> None:
        """Rebuild Model dropdown for the current Route provider."""
        provider = self._selected_provider()
        if not provider:
            self.model_combo.configure(values=[])
            self.model_var.set("")
            return
        available = model_ids_for_provider(self._models, provider)
        default = self._provider_defaults.get(provider)
        if default and default not in available:
            available = [default, *available]
        favs = self._favorited_ids_for(provider) if self._owned else []
        labels = model_combo_values(available, favs)
        if not labels and default:
            labels = [default]
            available = [default]
        self.model_combo.configure(values=labels)
        want = preferred_model if preferred_model is not None else self._current_model_id()
        if not want and default:
            want = default
        chosen = resolve_model_for_provider(want, available, favs) if available else (want or "")
        if chosen and self._owned and is_favorited(self._favorites, provider, chosen):
            self.model_var.set(f"{_MODEL_FAV_PREFIX}{chosen}")
        else:
            self.model_var.set(chosen or "")

    def _refresh_star_button(self) -> None:
        provider = self._selected_provider()
        mid = self._current_model_id()
        if provider and mid and is_favorited(self._favorites, provider, mid):
            self.star_btn.configure(text="★")
        else:
            self.star_btn.configure(text="☆")

    def _repaint_favorites(self) -> None:
        for btn in self._chip_buttons:
            btn.destroy()
        self._chip_buttons.clear()
        provider = self._selected_provider()
        chips = favorite_chip_items(self._favorites, provider=provider)
        if not chips:
            self.favorites_hint.configure(text=favorites_empty_hint(provider=provider))
            self.favorites_hint.pack(anchor="w", padx=8, pady=(0, 4))
            return
        self.favorites_hint.pack_forget()
        for chip_provider, model_id, label in chips:
            btn = ttk.Button(
                self._chips_frame,
                text=f"★ {label}" if provider else label,
                style="PC.TButton",
                command=lambda p=chip_provider, m=model_id: self._select_favorite(p, m),
            )
            btn.pack(side="left", padx=(0, 4), pady=2)
            self._chip_buttons.append(btn)

    def _sync_fixed_widgets(self) -> None:
        mode, _ = parse_route_combo(self.route_var.get())
        state = "normal" if mode == "fixed" else "disabled"
        try:
            self.model_combo.configure(state=state)
            self.fallback_cb.configure(state=state)
            self.star_btn.configure(state=state)
        except tk.TclError:
            pass

    def _provider_hop_armed(self, provider: str | None) -> bool:
        """True when Rotator pool has a keyed hop for ``provider``."""
        pid = (provider or "").strip().lower()
        if not pid:
            return False
        try:
            from vault.rotator.pool import list_llm_hops

            for hop in list_llm_hops():
                if str(hop.get("provider") or "").strip().lower() != pid:
                    continue
                if hop.get("has_key") is False:
                    return False
                return True
        except Exception:
            return True  # fail open — daemon ask still enforces
        return False

    def _current_route_override(self) -> dict[str, Any]:
        mode, provider = parse_route_combo(self.route_var.get())
        mid = self._current_model_id() or None
        # Auto UI must never inherit a stale "fallback off" checkbox into the wire.
        if mode == "auto":
            fallback = True
        else:
            fallback = bool(self.fallback_var.get())
            # Owned Rotator: missing fixed hop → fall back to Auto instead of hard-fail.
            if self._owned and provider and not self._provider_hop_armed(provider):
                fallback = True
        return {
            "route_mode": mode,
            "provider": provider,
            "model_id": mid if mode == "fixed" else None,
            "fallback_to_auto": fallback,
        }

    def _prefs_patch_from_ui(self) -> dict[str, Any]:
        mode, provider = parse_route_combo(self.route_var.get())
        mid = self._current_model_id() or None
        patch: dict[str, Any] = {
            "route_mode": mode,
            "fixed_provider": provider,
            "fixed_model_id": mid if mode == "fixed" else None,
            "fallback_to_auto": bool(self.fallback_var.get()),
        }
        # Auto → content-risk + phase routing on; fixed → both off.
        # Prefer jev for decide when enabling Auto (heuristic still wins if stub).
        if mode == "auto":
            patch["content_route"] = True
            patch["phase_routing"] = True
            try:
                from vault.rotator.prefs import get_prefs

                if (get_prefs().get("decide_provider") or "stub") == "stub":
                    patch["decide_provider"] = "jev"
            except Exception:
                patch["decide_provider"] = "jev"
        else:
            patch["content_route"] = False
            patch["phase_routing"] = False
        return patch

    def _on_route_changed(self, _event: object | None = None) -> None:
        if self._suppress_route_trace:
            return
        mode, _provider = parse_route_combo(self.route_var.get())
        if not self._owned and mode == "auto":
            self._open_upsell()
            self._suppress_route_trace = True
            try:
                if self._providers:
                    self.route_var.set(self._providers[0])
                else:
                    self.route_var.set(_ROUTE_AUTO_LOCKED)
            finally:
                self._suppress_route_trace = False
        self._suppress_route_trace = True
        try:
            self._sync_model_combo(preferred_model="")
        finally:
            self._suppress_route_trace = False
        self._sync_fixed_widgets()
        self._repaint_favorites()
        self._refresh_star_button()
        self._persist_route_prefs()

    def _on_model_changed(self, _event: object | None = None) -> None:
        if self._suppress_route_trace:
            return
        # Normalize label → raw id with ★ if favorited.
        provider = self._selected_provider()
        mid = self._current_model_id()
        self._suppress_route_trace = True
        try:
            if provider and mid and is_favorited(self._favorites, provider, mid):
                self.model_var.set(f"{_MODEL_FAV_PREFIX}{mid}")
            else:
                self.model_var.set(mid)
        finally:
            self._suppress_route_trace = False
        self._refresh_star_button()
        self._persist_route_prefs()

    def _on_fallback_toggled(self) -> None:
        if self._suppress_route_trace:
            return
        self._persist_route_prefs()

    def _persist_route_prefs(self) -> None:
        if not self._owned or self._busy:
            return
        patch = self._prefs_patch_from_ui()

        def work() -> None:
            code, body = self._http("PUT", "/v1/rotator/prefs", patch)

            def done() -> None:
                if code != 200:
                    self.status_label.configure(
                        text=self._err_text(body, code),
                        foreground=self._pc["danger"],
                    )
                    return
                if isinstance(body.get("prefs"), dict):
                    self._prefs = body["prefs"]
                self.status_label.configure(text="Route saved", foreground=self._pc["ok"])

            self.after(0, done)

        threading.Thread(target=work, daemon=True).start()

    def _select_favorite(self, provider: str, model_id: str) -> None:
        self._suppress_route_trace = True
        try:
            if provider not in self._providers:
                self._providers = sorted({*self._providers, provider}, key=str.lower)
                self.route_combo.configure(
                    values=route_combo_values(self._providers, free_tier=not self._owned)
                )
            self.route_var.set(provider)
            self._sync_model_combo(preferred_model=model_id)
        finally:
            self._suppress_route_trace = False
        self._sync_fixed_widgets()
        self._repaint_favorites()
        self._refresh_star_button()
        self._persist_route_prefs()
        self.status_label.configure(
            text=f"Fixed → {provider}/{model_id}",
            foreground=self._pc["ok"],
        )

    def toggle_star_current_model(self) -> None:
        """★ / ☆ the Model currently selected for the fixed Route (notes-app style)."""
        if not self._owned:
            return
        provider = self._selected_provider()
        mid = self._current_model_id()
        if not provider:
            self.status_label.configure(
                text="Pick a provider first, then ★ a model",
                foreground=self._pc["warn"],
            )
            return
        if not mid:
            self.status_label.configure(
                text="Pick a model from the list, then ★",
                foreground=self._pc["warn"],
            )
            return
        try:
            next_map = toggle_favorite_map(self._favorites, provider, mid)
        except ValueError as e:
            self.status_label.configure(text=str(e), foreground=self._pc["danger"])
            return

        def work() -> None:
            code, body = self._http("PUT", "/v1/rotator/favorites", {"favorites": next_map})

            def done() -> None:
                if code != 200:
                    self.status_label.configure(
                        text=self._err_text(body, code),
                        foreground=self._pc["danger"],
                    )
                    return
                favs = body.get("favorites")
                if isinstance(favs, dict):
                    self._favorites = {
                        str(k): [str(x) for x in v]
                        for k, v in favs.items()
                        if isinstance(v, list)
                    }
                else:
                    self._favorites = next_map
                self._suppress_route_trace = True
                try:
                    self._sync_model_combo(preferred_model=mid)
                finally:
                    self._suppress_route_trace = False
                self._repaint_favorites()
                self._refresh_star_button()
                starred = is_favorited(self._favorites, provider, mid)
                self.status_label.configure(
                    text=f"{'Starred' if starred else 'Unstarred'} {model_ref(provider, mid)}",
                    foreground=self._pc["ok"],
                )

            self.after(0, done)

        threading.Thread(target=work, daemon=True).start()

    def apply_prefs_snapshot(self, prefs: dict[str, Any]) -> None:
        """Called when the gear Settings modal saves — keep in-memory prefs fresh."""
        if isinstance(prefs, dict):
            self._prefs = dict(prefs)

    def _pop_out_vincent(self) -> None:
        """Undock Vincent chat into a modal overlay; same widgets so draft stays."""
        if self._vincent_popped:
            try:
                self.tk.call("raise", self._body)
            except tk.TclError:
                pass
            return
        try:
            self._pop_insert = self.composer.index("insert")
        except tk.TclError:
            self._pop_insert = "end"

        self._body.pack_forget()
        self._dock_placeholder = ttk.Label(
            self._stack,
            text="Vincent popped out — Esc or click the dimmed Vault to dock.",
            style="Muted.TLabel",
            wraplength=420,
            justify="left",
        )
        self._dock_placeholder.pack(fill="both", expand=True, padx=16, pady=24)

        try:
            self.tk.call("wm", "manage", self._body)
        except tk.TclError:
            if self._dock_placeholder is not None:
                self._dock_placeholder.destroy()
                self._dock_placeholder = None
            self._body.pack(fill="both", expand=True)
            return

        self._vincent_popped = True
        try:
            self.tk.call("wm", "title", self._body, "Vincent")
            self.tk.call("wm", "geometry", self._body, "720x640")
            self.tk.call(
                "wm",
                "protocol",
                self._body,
                "WM_DELETE_WINDOW",
                self._dock_vincent,
            )
        except tk.TclError:
            pass

        top = self.winfo_toplevel()
        begin = getattr(top, "begin_chrome_modal", None)
        if callable(begin):
            begin()

        try:
            self._pop_backdrop = tk.Toplevel(top)
            self._pop_backdrop.withdraw()
            self._pop_backdrop.overrideredirect(True)
            try:
                self._pop_backdrop.attributes("-alpha", 0.35)
            except tk.TclError:
                pass
            self._pop_backdrop.configure(bg="#000000")
            try:
                self._pop_backdrop.geometry(
                    f"{max(top.winfo_width(), 2)}x{max(top.winfo_height(), 2)}"
                    f"+{top.winfo_rootx()}+{top.winfo_rooty()}"
                )
            except tk.TclError:
                pass
            self._pop_backdrop.deiconify()
            self._pop_backdrop.bind("<Button-1>", lambda _e: self._dock_vincent())
            self._pop_backdrop.bind("<Escape>", lambda _e: self._dock_vincent())
        except tk.TclError:
            self._pop_backdrop = None

        try:
            self.tk.call("wm", "transient", self._body, str(top))
            self.tk.call("raise", self._body)
        except tk.TclError:
            pass
        self._body.bind("<Escape>", self._on_pop_escape, add="+")
        self.after_idle(self._focus_composer_keep_draft)

    def _on_pop_escape(self, _event: object | None = None) -> str | None:
        self._dock_vincent()
        return "break"

    def _dock_vincent(self) -> None:
        """Return popped Vincent to the Vault sidebar without clearing the draft."""
        if not self._vincent_popped:
            return
        self._vincent_popped = False
        try:
            self._body.unbind("<Escape>")
        except tk.TclError:
            pass
        if self._pop_backdrop is not None:
            try:
                self._pop_backdrop.destroy()
            except tk.TclError:
                pass
            self._pop_backdrop = None
        try:
            self.tk.call("wm", "forget", self._body)
        except tk.TclError:
            pass
        if self._dock_placeholder is not None:
            try:
                self._dock_placeholder.destroy()
            except tk.TclError:
                pass
            self._dock_placeholder = None
        self._body.pack(fill="both", expand=True)
        top = self.winfo_toplevel()
        end = getattr(top, "end_chrome_modal", None)
        if callable(end):
            end()
        self.after_idle(self._focus_composer_keep_draft)

    def _focus_composer_keep_draft(self) -> None:
        """Focus Ask at the saved insert mark — do not select-all the draft."""
        try:
            self.composer.focus_set()
            mark = getattr(self, "_pop_insert", None) or "end-1c"
            try:
                self.composer.mark_set("insert", mark)
            except tk.TclError:
                self.composer.mark_set("insert", "end-1c")
            self.composer.see("insert")
        except tk.TclError:
            pass

    def focus_composer(self) -> None:
        """Focus Ask field; highlight draft so Alt+Space lands ready to type."""
        try:
            self.composer.focus_set()
            end = self.composer.index("end-1c")
            if self.composer.compare("1.0", "<", end):
                self.composer.tag_add("sel", "1.0", "end-1c")
            self.composer.mark_set("insert", "end-1c")
        except tk.TclError:
            pass

    def save_settings(self) -> None:
        """Legacy no-op — settings live in the gear modal now."""
        return

    def _show_transcript_placeholder(self) -> None:
        """Empty-state copy so Conversation is not mistaken for a model list."""
        self._cancel_stream_job()
        self._stream_turn_start = None
        self._clear_action_handlers()
        self.transcript.configure(state="normal")
        self.transcript.delete("1.0", tk.END)
        self.transcript.insert(
            "1.0",
            "Replies show up here after you Send.",
            "placeholder",
        )
        self._lock_transcript()
        self._transcript_empty = True

    def _append_transcript(self, text: str, tag: str) -> None:
        self.transcript.configure(state="normal")
        if getattr(self, "_transcript_empty", False):
            self.transcript.delete("1.0", tk.END)
            self._transcript_empty = False
        # Single newline after role lines — tray stays dense (PX-049).
        self.transcript.insert(tk.END, text, tag)
        if not text.endswith("\n"):
            self.transcript.insert(tk.END, "\n", tag)
        self.transcript.see(tk.END)
        self._lock_transcript()

    def _pick_attachment(self) -> None:
        path = filedialog.askopenfilename(
            title="Attach a file",
            filetypes=[
                ("Images and text", "*.png *.jpg *.jpeg *.gif *.webp *.bmp *.md *.txt *.markdown"),
                ("All files", "*.*"),
            ],
        )
        if path:
            self._load_attachment(Path(path))

    def _load_attachment(self, path: Path) -> None:
        suffix = path.suffix.lower()
        if suffix in {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}:
            raw = path.read_bytes()
            if len(raw) > 4_000_000:
                self.status_label.configure(text="Image is over 4 MB", foreground=self._pc["warn"])
                return
            mime = {
                ".png": "image/png",
                ".jpg": "image/jpeg",
                ".jpeg": "image/jpeg",
                ".gif": "image/gif",
                ".webp": "image/webp",
                ".bmp": "image/bmp",
            }[suffix]
            self._pending_image_url = f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"
            self.status_label.configure(text=f"Attached {path.name}", foreground=self._pc["fg"])
            return
        text = path.read_text(encoding="utf-8", errors="replace")[:80_000]
        self.composer.insert("insert", f"\n\n{text}")
        self.status_label.configure(text=f"Inserted {path.name}", foreground=self._pc["fg"])

    def _on_composer_paste(self, _event: object) -> str | None:
        try:
            from PIL import ImageGrab
        except ImportError:
            return None
        grabbed = ImageGrab.grabclipboard()
        if grabbed is None:
            return None
        if isinstance(grabbed, list):
            for item in grabbed:
                p = Path(str(item))
                if p.suffix.lower() in {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}:
                    self._load_attachment(p)
                    return "break"
            return None
        import io

        buf = io.BytesIO()
        grabbed.save(buf, format="PNG")
        raw = buf.getvalue()
        if len(raw) > 4_000_000:
            self.status_label.configure(text="Image is over 4 MB", foreground=self._pc["warn"])
            return "break"
        self._pending_image_url = f"data:image/png;base64,{base64.b64encode(raw).decode('ascii')}"
        self.status_label.configure(text="Attached clipboard image", foreground=self._pc["fg"])
        return "break"

    def _messages_for_ask(self) -> list[dict[str, Any]]:
        messages = [dict(m) for m in self._messages if isinstance(m, dict)]
        image = getattr(self, "_pending_send_image", None)
        if not image or not messages:
            return messages
        for row in reversed(messages):
            if row.get("role") == "user":
                text = str(row.get("content") or "").strip() or "Read the attached image. Transcribe any document as markdown."
                row["content"] = [
                    {"type": "text", "text": text},
                    {"type": "image_url", "image_url": {"url": image}},
                ]
                break
        self._pending_send_image = None
        return messages

    def send_ask(self) -> None:
        if self._busy:
            # Recover a stuck lock (failed finish left busy=True) so Enter works again.
            if not self._recover_stale_ask_lock():
                return
        if not self._owned:
            mode, provider = parse_route_combo(self.route_var.get())
            if mode == "auto" or not provider:
                self.status_label.configure(
                    text="Pick a provider (Auto needs Rotator)",
                    foreground=self._pc["warn"],
                )
                return
        prompt = self.composer.get("1.0", "end-1c").strip()
        image = getattr(self, "_pending_image_url", None)
        if not prompt and not image:
            return
        self.composer.delete("1.0", tk.END)
        self._pending_image_url = None
        self._pending_send_image = image
        # Never leave raw API keys in the visible transcript (Vault names only).
        safe_prompt = redact_secrets_in_text(prompt) if prompt else "[image attached]"
        self._messages.append({"role": "user", "content": safe_prompt})
        self._append_transcript(f"You: {safe_prompt}", "user")
        # Persist immediately so the Chats rail gets a titled row before the reply finishes.
        try:
            self._persist_active_chat()
        except OSError:
            pass
        self._run_ask_with_messages()

    def _run_ask_with_messages(self) -> None:
        """POST current ``_messages`` without reading the composer (send + redo)."""
        if self._busy:
            return
        if not self._owned:
            mode, provider = parse_route_combo(self.route_var.get())
            if mode == "auto" or not provider:
                self.status_label.configure(
                    text="Pick a provider (Auto needs Rotator)",
                    foreground=self._pc["warn"],
                )
                return
        self._busy = True
        if not self._active_chat_id:
            self._active_chat_id = str(uuid.uuid4())
        ask_chat_id = str(self._active_chat_id)
        ask_base_messages = [
            {k: v for k, v in m.items() if k in ("role", "content", "thinking", "at")}
            for m in self._messages
            if isinstance(m, dict)
        ]
        ask_gen = int(getattr(self, "_ask_generation", 0))
        self._live_ask_generation = ask_gen
        self.send_btn.configure(state="disabled")
        self._set_action_buttons_enabled(False)
        self._begin_streaming_assistant()
        route_override = self._current_route_override()
        if (
            self._owned
            and route_override.get("route_mode") == "fixed"
            and route_override.get("provider")
            and not self._provider_hop_armed(str(route_override.get("provider") or ""))
        ):
            # Still send (fallback forced on in override); surface why Auto will take over.
            try:
                self.status_label.configure(
                    text=(
                        f"No key for {route_override.get('provider')} in pool — "
                        "falling back to Auto"
                    ),
                    foreground=self._pc["warn"],
                )
            except tk.TclError:
                pass
        if self._owned:
            payload: dict[str, Any] = {
                "messages": self._messages_for_ask(),
                "route_override": route_override,
            }
            ask_path = "/v1/rotator/ask"
            use_stream = bool(self._prefer_ask_stream and self._http_ndjson)
        else:
            payload = {
                "messages": self._messages_for_ask(),
                "provider": route_override.get("provider") or "",
                "model_id": route_override.get("model_id"),
            }
            ask_path = "/v1/quickask/ask"
            use_stream = False

        def _stale() -> bool:
            return ask_gen != int(getattr(self, "_ask_generation", 0))

        def _assistant_at() -> str:
            return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")

        def _persist_parked(msg: dict[str, str]) -> None:
            try:
                parked = list(ask_base_messages) + [msg]
                self._upsert_messages_to_history(parked, chat_id=ask_chat_id)
                self._repaint_history_rail()
            except Exception:
                pass

        def finish_idle() -> None:
            if _stale():
                return
            self._clear_ask_busy()

        def on_error(
            err: str,
            *,
            locked: bool = False,
            playbook: dict | None = None,
            failover_log: list | None = None,
            hint: str | None = None,
        ) -> None:
            if _stale():
                return
            self._cancel_stream_job()
            self._clear_streaming_turn()
            if locked:
                self._clear_ask_busy()
                self.status_label.configure(
                    text="Rotator required for Auto — opening store",
                    foreground=self._pc["warn"],
                )
                self._open_upsell()
                return
            text = ""
            if isinstance(hint, str) and hint.strip():
                text = hint.strip()
            elif isinstance(playbook, dict) and playbook.get("title"):
                from vault.rotator.error_playbook import format_playbook_text

                text = format_playbook_text(playbook)
            if not text:
                from vault.rotator.error_playbook import format_playbook_text, playbook_for

                text = format_playbook_text(
                    playbook_for(error=err, failover_log=list(failover_log or []))
                ) or f"Error: {err}"
            self._append_transcript(text, "error")
            self._clear_ask_busy()
            try:
                self._persist_active_chat()
            except OSError:
                pass

        def on_success(content: str, hop: dict | None, mode: str) -> None:
            fin = finalize_assistant_reply(content)
            answer = redact_secrets_in_text(fin.answer)
            thinking = redact_secrets_in_text(fin.thinking or self._thinking_buffer)
            msg: dict[str, str] = {
                "role": "assistant",
                "content": answer,
                "at": _assistant_at(),
            }
            if thinking.strip():
                msg["thinking"] = thinking.strip()
            if _stale():
                # Operator switched chats mid-stream — keep the reply on the origin thread.
                _persist_parked(msg)
                return
            self._messages.append(msg)

            def after_reveal() -> None:
                if _stale():
                    _persist_parked(msg)
                    return
                try:
                    self._persist_active_chat()
                except OSError:
                    self._append_transcript(
                        "Reply ok; history save failed.",
                        "error",
                    )

            self._finish_live_stream(
                content=content,
                badge="",
                on_done=after_reveal,
            )

        def _push_stream_text(text: str) -> None:
            parser = self._think_parser
            if parser is None:
                self._append_live_delta(text)
                return
            parts = parser.push(text)
            if parts.thinking_delta:
                self._append_live_thinking(parts.thinking_delta)
            if parts.answer_delta:
                self._append_live_delta(parts.answer_delta)

        def work_stream() -> None:
            ndjson = self._http_ndjson
            if ndjson is None:
                work_oneshot()
                return
            saw_delta = False
            terminal: dict[str, Any] | None = None
            http_code = 200
            try:
                for code, event in ndjson(
                    "POST", "/v1/rotator/ask/stream", payload, _ASK_TIMEOUT_S
                ):
                    if _stale():
                        return
                    http_code = int(code or 0)
                    if not isinstance(event, dict):
                        continue
                    if http_code == 402 or event.get("error") == "rotator_locked":
                        self.after(0, lambda: on_error("rotator_locked", locked=True))
                        return
                    # Old daemon without /ask/stream (404) or other pre-delta
                    # transport failures → classic one-shot ask, not a hard error.
                    if http_code not in (0, 200) and event.get("type") not in (
                        "delta",
                        "done",
                        "error",
                    ):
                        if not saw_delta:
                            self._prefer_ask_stream = False
                            work_oneshot()
                            return
                        err = self._err_text(event, http_code)
                        self.after(0, lambda e=err: on_error(e))
                        return
                    etype = str(event.get("type") or "")
                    if etype == "delta":
                        text = str(event.get("text") or "")
                        if text:
                            saw_delta = True
                            self._prefer_ask_stream = True
                            self.after(0, lambda t=text: _push_stream_text(t))
                    elif etype in ("done", "error"):
                        terminal = event
                        break
                    elif event.get("error") and etype != "delta":
                        terminal = {"type": "error", **event}
                        break
            except Exception as exc:
                self.after(0, lambda m=str(exc): on_error(m))
                return

            if terminal is None:
                if saw_delta and (self._stream_buffer or self._thinking_buffer):
                    raw = ""
                    if self._think_parser is not None:
                        finished = self._think_parser.finish()
                        raw = (
                            f"<think>{finished.thinking}</think>{finished.answer}"
                            if finished.thinking
                            else finished.answer
                        ) or self._stream_buffer
                    else:
                        raw = self._stream_buffer
                    terminal = {
                        "type": "done",
                        "ok": True,
                        "content": raw,
                        "hop": None,
                        "mode": route_override.get("route_mode") or "",
                    }
                else:
                    # Stream endpoint missing / empty — fall back to one-shot.
                    work_oneshot()
                    return

            def done_stream() -> None:
                if _stale():
                    return
                assert terminal is not None
                if terminal.get("type") == "error" or not terminal.get("ok", True):
                    err = str(terminal.get("error") or "ask failed")
                    pb = terminal.get("playbook") if isinstance(terminal.get("playbook"), dict) else None
                    fl = terminal.get("failover_log") if isinstance(terminal.get("failover_log"), list) else None
                    ht = str(terminal.get("hint") or "") or None
                    on_error(err, playbook=pb, failover_log=fl, hint=ht)
                    return
                content = str(terminal.get("content") or self._stream_buffer or "")
                if self._think_parser is not None and content:
                    finished = self._think_parser.finish()
                    if finished.thinking or finished.answer:
                        content = (
                            f"<think>{finished.thinking}</think>{finished.answer}"
                            if finished.thinking
                            else finished.answer
                        ) or content
                if not content.strip() and self._thinking_buffer.strip():
                    # Model only streamed thought — surface it rather than hang.
                    content = f"<think>{self._thinking_buffer}</think>"
                if not content.strip():
                    on_error("empty response")
                    return
                hop = terminal.get("hop") if isinstance(terminal.get("hop"), dict) else None
                mode = str(terminal.get("mode") or route_override.get("route_mode") or "")
                on_success(content, hop, mode)

            self.after(0, done_stream)

        def work_oneshot() -> None:
            try:
                try:
                    code, body = self._http("POST", ask_path, payload, _ASK_TIMEOUT_S)
                except TypeError:
                    code, body = self._http("POST", ask_path, payload)
            except Exception as exc:
                self.after(0, lambda m=str(exc): on_error(m))
                return

            def done() -> None:
                if _stale():
                    return
                if code == 402 or (isinstance(body, dict) and body.get("error") == "rotator_locked"):
                    on_error("rotator_locked", locked=True)
                    return
                if code != 200:
                    err_txt = self._err_text(body, code)
                    pb = body.get("playbook") if isinstance(body, dict) and isinstance(body.get("playbook"), dict) else None
                    fl = body.get("failover_log") if isinstance(body, dict) and isinstance(body.get("failover_log"), list) else None
                    ht = str(body.get("hint") or "") if isinstance(body, dict) else ""
                    on_error(err_txt, playbook=pb, failover_log=fl, hint=ht or None)
                    return
                ok = bool(body.get("ok"))
                content = str(body.get("content") or "")
                hop = body.get("hop") if isinstance(body.get("hop"), dict) else None
                pitch = str(body.get("rotator_pitch") or "").strip() if isinstance(body, dict) else ""
                nudge = str(body.get("rotator_nudge") or "").strip() if isinstance(body, dict) else ""
                if ok and content:
                    # Soft typewriter reveal (PX-048) — then polish to markdown.
                    fin = finalize_assistant_reply(content)
                    answer = fin.answer
                    thinking = fin.thinking
                    msg: dict[str, str] = {
                        "role": "assistant",
                        "content": answer,
                        "at": _assistant_at(),
                    }
                    if thinking.strip():
                        msg["thinking"] = thinking.strip()
                    if _stale():
                        _persist_parked(msg)
                        finish_idle()
                        return
                    self._messages.append(msg)

                    def after_oneshot_reveal() -> None:
                        if _stale():
                            _persist_parked(msg)
                            return
                        if pitch:
                            self.status_label.configure(
                                text=pitch, foreground=self._pc["violet"]
                            )
                        elif nudge:
                            self.status_label.configure(
                                text=nudge, foreground=self._pc["muted"]
                            )
                        hop_prov = str((hop or {}).get("provider") or "") or None
                        hop_mid = str((hop or {}).get("model_id") or "") or None
                        try:
                            cid = self._upsert_messages_to_history(
                                list(self._messages),
                                chat_id=self._active_chat_id,
                                last_provider=hop_prov,
                                last_model=hop_mid,
                            )
                            self._active_chat_id = cid
                            self._history_state = chat_history.set_active_chat(
                                self._history_state, cid
                            )
                            chat_history.save_history(self._history_state)
                            self._repaint_history_rail()
                        except Exception:
                            self._append_transcript(
                                "Reply ok; history save failed.",
                                "error",
                            )

                    self._reveal_assistant_reply(
                        content, on_done=after_oneshot_reveal
                    )
                else:
                    err_msg = str(body.get("error") or "ask failed")
                    if pitch:
                        err_msg = f"{err_msg} — {pitch}"
                    pb = body.get("playbook") if isinstance(body.get("playbook"), dict) else None
                    fl = body.get("failover_log") if isinstance(body.get("failover_log"), list) else None
                    ht = str(body.get("hint") or "") or None
                    on_error(err_msg, playbook=pb, failover_log=fl, hint=ht)

            self.after(0, done)

        threading.Thread(
            target=work_stream if use_stream else work_oneshot,
            daemon=True,
        ).start()




