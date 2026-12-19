"""PowerCore Vault tray — secret CRUD + Vincent + Products, Chrome theme."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from vault.runtime_defaults import apply_dev_entitlement_default  # noqa: E402

apply_dev_entitlement_default()

VAULT_URL = (os.getenv("POWERCORE_VAULT_URL") or "http://127.0.0.1:18792").rstrip("/")
BRAND = _ROOT / "design" / "brand"

from tray.powercore_chrome import (
    PC as _PC_TOKENS,
    PANEL_H_LIST,
    configure_pc_ttk_fields,
    mono_font,
    ui_font,
)
from tray.powercore_chrome_widgets import (
    PowerCoreChromeButton,
    PowerCoreChromePanel,
    PowerCoreChromeScrollbar,
    ask_yes_no,
    bind_chrome_tooltip,
    pack_reserved_vertical_scrollbar,
)

# PowerCore Chrome tokens (design/powercore-chrome.tokens.css) — shared with Hub tray menu.
PC = dict(_PC_TOKENS)

try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
except ImportError as e:
    raise SystemExit(f"tkinter required for tray UI: {e}") from e

from tray.win_dark_titlebar import apply_dark_titlebar  # noqa: E402
from tray.win_app_icon import apply_tk_window_icon, set_process_app_id  # noqa: E402
from tray.win_raise import raise_toplevel  # noqa: E402
from tray.rotator_panes import QuickAskPane, filter_secret_rows  # noqa: E402

# Floor so action rows never clip (Models actions + footer + chrome).
_MIN_W = 720
_MIN_H = 640


def http_json(
    method: str,
    path: str,
    body: dict | None = None,
    timeout: float = 12.0,
) -> tuple[int, dict]:
    data = None
    headers = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(
        VAULT_URL + path,
        data=data,
        headers=headers,
        method=method,
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8")
        try:
            payload = json.loads(raw)
        except Exception:
            payload = {"error": raw}
        if isinstance(payload, dict) and "error" not in payload:
            # FastAPI uses ``detail``; normalize for UI callers.
            detail = payload.get("detail")
            if isinstance(detail, str):
                payload = {**payload, "error": detail}
            elif detail is not None:
                payload = {**payload, "error": str(detail)}
        return e.code, payload if isinstance(payload, dict) else {"error": str(payload)}
    except Exception as e:
        return 0, {"error": str(e)}


def http_error_text(code: int, data: Any, *, path: str = "") -> str:
    """Human-readable HTTP failure for messageboxes."""
    if isinstance(data, dict):
        err = data.get("error") or data.get("detail") or data.get("message")
        if err:
            text = str(err)
        else:
            text = f"HTTP {code}"
    else:
        text = str(data or code)
    if code == 404 and "vault" in (path or "").lower():
        return (
            f"{text}\n\nThe Vault service is outdated (missing {path or '/v1/vaults'}).\n"
            "Click Restart service, then try again."
        )
    return text


def iter_http_ndjson(
    method: str,
    path: str,
    body: dict | None = None,
    timeout: float = 120.0,
):
    """Yield decoded JSON objects from an NDJSON HTTP response body."""
    data = None
    headers = {"Accept": "application/x-ndjson, application/json"}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(
        VAULT_URL + path,
        data=data,
        headers=headers,
        method=method,
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            while True:
                line = resp.readline()
                if not line:
                    break
                text = line.decode("utf-8").strip()
                if not text:
                    continue
                try:
                    yield 200, json.loads(text)
                except json.JSONDecodeError:
                    yield 200, {"type": "error", "error": f"bad ndjson: {text[:120]}"}
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8")
        try:
            payload = json.loads(raw)
        except Exception:
            payload = {"error": raw}
        yield e.code, payload if isinstance(payload, dict) else {"error": str(payload)}
    except Exception as e:
        yield 0, {"type": "error", "error": str(e)}


class SecretDialog(tk.Toplevel):
    """Add / edit API key with secret + endpoint + description + snippet extract."""

    def __init__(
        self,
        master: tk.Tk,
        *,
        title: str,
        initial: dict[str, Any] | None = None,
        reveal_value: str | None = None,
        reveal_secret: str | None = None,
        reveal_extra_secrets: list[str] | None = None,
        initial_snippet: str | None = None,
        on_save,
    ) -> None:
        super().__init__(master)
        # Extra secret bodies (rows 2..N) are only re-sent when we know them:
        # a new card, or an edit whose reveal succeeded. Otherwise leave them alone.
        self._extras_known = (not initial) or reveal_extra_secrets is not None
        self._reveal_extras = [str(v or "") for v in (reveal_extra_secrets or [])]
        self.title(title)
        self.configure(bg=PC["bg"])
        self.resizable(False, False)
        self.transient(master)
        self.grab_set()
        self._on_save = on_save
        self._initial = initial or {}
        self._project_user_edited = bool(self._initial.get("project"))
        self._key_user_edited = bool(self._initial.get("key_name"))
        self._had_secret = bool(self._initial.get("has_secret")) or bool(
            (reveal_secret or "").strip()
        )
        # Never feed multiline / huge clipboard into the masked Entry (Tk paints black).
        safe_reveal = ""
        if reveal_value and not initial_snippet:
            try:
                from vault.snippet_parse import MAX_TOKEN_ENTRY_CHARS

                rv = str(reveal_value)
                if "\n" not in rv and "\r" not in rv and len(rv) <= MAX_TOKEN_ENTRY_CHARS:
                    safe_reveal = rv
            except Exception:
                safe_reveal = ""
        safe_secret = ""
        if reveal_secret and not initial_snippet:
            try:
                from vault.snippet_parse import MAX_TOKEN_ENTRY_CHARS

                rs = str(reveal_secret)
                if "\n" not in rs and "\r" not in rs and len(rs) <= MAX_TOKEN_ENTRY_CHARS:
                    safe_secret = rs
            except Exception:
                safe_secret = ""
        # Paired secret exists but is too big / multiline for the Entry: never
        # treat its blank row as "operator cleared it".
        self._secret_withheld = bool((reveal_secret or "").strip()) and not safe_secret
        if self._secret_withheld:
            # Positional row→slot mapping is unknowable without row 1's body.
            self._extras_known = False
        try:
            from vault.snippet_parse import MAX_TOKEN_ENTRY_CHARS as _max_chars
        except Exception:
            _max_chars = 8000
        if any(
            "\n" in v or "\r" in v or len(v) > _max_chars for v in self._reveal_extras
        ):
            self._extras_known = False
            self._reveal_extras = []
        begin = getattr(master, "begin_chrome_modal", None)
        if callable(begin):
            begin()
        self.bind("<Destroy>", self._on_destroy_chrome, add="+")

        apply_dark_titlebar(self)

        pad = {"padx": 14, "pady": 4}
        from tray.clearable_entry import wrap_clearable_entry

        ttk.Label(self, text="Key name", style="Section.TLabel").grid(row=0, column=0, sticky="w", **pad)
        self.key_var = tk.StringVar(value=self._initial.get("key_name") or "")
        key_fr, self.key_entry, _ = wrap_clearable_entry(
            self, self.key_var, colors=PC, width=42
        )
        key_fr.grid(row=1, column=0, columnspan=2, sticky="ew", **pad)

        ttk.Label(self, text="Vault", style="Section.TLabel").grid(row=2, column=0, sticky="w", **pad)
        initial_project = self._initial.get("project") or "default"
        if not self._initial and safe_reveal.strip():
            try:
                from vault.suggest import suggest_project

                initial_project = suggest_project(value=safe_reveal) or "default"
            except Exception:
                pass
        self.project_var = tk.StringVar(value=initial_project)
        proj_fr, self.project_entry, _ = wrap_clearable_entry(
            self, self.project_var, colors=PC, width=42
        )
        proj_fr.grid(row=3, column=0, columnspan=2, sticky="ew", **pad)

        # Layout (PX / v1): Notes where extract used to sit; extract at bottom.
        ttk.Label(self, text="Notes / description", style="Section.TLabel").grid(
            row=4, column=0, sticky="w", **pad
        )
        self.desc = tk.Text(
            self,
            height=3,
            width=42,
            bg=PC["elevated"],
            fg=PC["fg"],
            insertbackground=PC["fg"],
            relief="flat",
            bd=0,
            font=ui_font(9),
            highlightthickness=0,
        )
        self.desc.grid(row=5, column=0, columnspan=2, sticky="ew", padx=14, pady=4)
        if self._initial.get("description"):
            self.desc.insert("1.0", self._initial["description"])

        ttk.Label(self, text="API key / token", style="Section.TLabel").grid(
            row=6, column=0, sticky="w", **pad
        )
        self.value_var = tk.StringVar(value=safe_reveal)
        val_fr, self.value_entry, _ = wrap_clearable_entry(
            self, self.value_var, colors=PC, width=42, show="•"
        )
        val_fr.grid(row=7, column=0, columnspan=2, sticky="ew", **pad)
        if initial and reveal_value is None:
            ttk.Label(
                self,
                text="Leave blank to keep the current value",
                style="Muted.TLabel",
            ).grid(row=8, column=0, columnspan=2, sticky="w", padx=14)

        # Additive field rows (api / secret / endpoint). Unused kinds stay hidden.
        ttk.Label(self, text="Fields", style="Section.TLabel").grid(
            row=9, column=0, sticky="w", **pad
        )
        self._fields_host = ttk.Frame(self, style="PC.TFrame")
        self._fields_host.grid(row=10, column=0, columnspan=2, sticky="ew", padx=14, pady=4)
        self._field_rows: list[dict[str, Any]] = []
        add_row = ttk.Frame(self, style="PC.TFrame")
        add_row.grid(row=11, column=0, columnspan=2, sticky="ew", padx=14, pady=(0, 4))
        ttk.Button(
            add_row, text="Add API", style="PC.TButton", command=lambda: self._add_field("api")
        ).pack(side="left", padx=(0, 4))
        ttk.Button(
            add_row,
            text="Add secret",
            style="PC.TButton",
            command=lambda: self._add_field("secret"),
        ).pack(side="left", padx=(0, 4))
        ttk.Button(
            add_row,
            text="Add endpoint",
            style="PC.TButton",
            command=lambda: self._add_field("endpoint"),
        ).pack(side="left")
        # Compat: first secret / endpoint still drive CredMan + legacy columns.
        self.secret_var = tk.StringVar(value=safe_secret)
        self.endpoint_var = tk.StringVar(value=self._initial.get("endpoint") or "")
        self._seed_field_rows(safe_secret)

        ttk.Label(
            self,
            text="Paste curl / Python / TypeScript / .env",
            style="Section.TLabel",
        ).grid(row=12, column=0, sticky="w", **pad)
        self.snippet = tk.Text(
            self,
            height=5,
            width=42,
            bg=PC["elevated"],
            fg=PC["fg"],
            insertbackground=PC["fg"],
            relief="flat",
            bd=0,
            font=mono_font(9),
            highlightthickness=0,
            wrap="word",
        )
        self.snippet.grid(row=13, column=0, columnspan=2, sticky="ew", padx=14, pady=4)
        snip_row = ttk.Frame(self, style="PC.TFrame")
        snip_row.grid(row=14, column=0, columnspan=2, sticky="ew", padx=14, pady=(0, 4))
        ttk.Button(
            snip_row,
            text="Extract key",
            style="PC.TButton",
            command=self._extract_snippet,
        ).pack(side="left")
        self.snip_status = ttk.Label(snip_row, text="", style="Muted.TLabel")
        self.snip_status.pack(side="left", padx=(10, 0))

        btns = ttk.Frame(self, style="PC.TFrame")
        btns.grid(row=15, column=0, columnspan=2, sticky="ew", padx=14, pady=(10, 14))
        ttk.Button(btns, text="Cancel", style="PC.TButton", command=self.destroy).pack(
            side="right", padx=4
        )
        ttk.Button(btns, text="Save", style="Accent.TButton", command=self._save).pack(side="right")

        self.bind("<Escape>", lambda _e: self.destroy())
        for entry in (self.key_entry, self.project_entry, self.value_entry):
            entry.bind("<Return>", self._on_return)
            entry.bind("<KP_Enter>", self._on_return)
        self.bind("<Return>", self._on_return)
        self.bind("<KP_Enter>", self._on_return)
        self.snippet.bind("<<Paste>>", self._on_snippet_paste, add="+")
        self.snippet.bind("<Control-v>", self._on_snippet_paste, add="+")
        self.snippet.bind("<Control-V>", self._on_snippet_paste, add="+")

        self.project_var.trace_add("write", self._on_project_typed)
        self.key_var.trace_add("write", self._on_key_typed)
        self.value_var.trace_add("write", lambda *_: self._maybe_autofill_project())
        self.endpoint_var.trace_add("write", lambda *_: self._maybe_autofill_project())
        if initial_snippet and str(initial_snippet).strip():
            self.snippet.insert("1.0", str(initial_snippet).strip())
            self.after(40, self._extract_snippet)
        self.after(50, self._focus_key_name)

    def _on_destroy_chrome(self, _event: Any = None) -> None:
        if str(_event.widget) != str(self):
            return
        end = getattr(self.master, "end_chrome_modal", None)
        if callable(end):
            end()

    def _seed_field_rows(self, safe_secret: str) -> None:
        from vault.secret_fields import legacy_to_fields, normalize_fields

        existing = normalize_fields(self._initial.get("fields"))
        if not existing:
            existing = legacy_to_fields(
                endpoint=self._initial.get("endpoint"),
                has_secret=bool(self._had_secret or safe_secret),
            )
        # Secret rows are positional: row 1 = paired secret, rows 2..N = extras.
        bodies = [safe_secret] + list(self._reveal_extras)
        secret_rows = [r for r in existing if r.get("kind") == "secret"]
        while len(secret_rows) < len(bodies) and any(bodies[len(secret_rows):]):
            row = {"kind": "secret", "label": "", "value": ""}
            existing.append(row)
            secret_rows.append(row)
        for idx, row in enumerate(secret_rows):
            row["value"] = bodies[idx] if idx < len(bodies) else ""
        if self._extras_known and not self._secret_withheld:
            # Ghost rows: no label and no stored body (e.g. legacy has_secret flag).
            existing = [
                r
                for r in existing
                if not (r.get("kind") == "secret" and not r.get("label") and not r.get("value"))
            ]
        for row in existing:
            self._add_field(
                str(row.get("kind") or "api"),
                label=str(row.get("label") or ""),
                value=str(row.get("value") or ""),
            )

    def _add_field(
        self, kind: str, *, label: str = "", value: str = ""
    ) -> None:
        kind = (kind or "api").strip().lower()
        if kind not in ("api", "secret", "endpoint"):
            return
        titles = {"api": "API", "secret": "Secret", "endpoint": "Endpoint"}
        row_fr = ttk.Frame(self._fields_host, style="PC.TFrame")
        row_fr.pack(fill="x", pady=2)
        ttk.Label(row_fr, text=titles[kind], style="Muted.TLabel", width=9).pack(
            side="left"
        )
        label_var = tk.StringVar(value=label)
        if kind in ("api", "secret"):
            # Per-key title (A7) — short label beside the masked value.
            title_ent = ttk.Entry(
                row_fr, textvariable=label_var, width=12, style="PC.TEntry"
            )
            title_ent.pack(side="left", padx=(0, 4))
        var = tk.StringVar(value=value)
        show = "•" if kind == "secret" else ""
        from tray.clearable_entry import wrap_clearable_entry

        val_wrap, entry, _ = wrap_clearable_entry(
            row_fr, var, colors=PC, width=22, show=show
        )
        val_wrap.pack(side="left", fill="x", expand=True, padx=(4, 4))
        entry.bind("<Return>", self._on_return)
        entry.bind("<KP_Enter>", self._on_return)

        def copy_full(_v: tk.StringVar = var) -> None:
            text = (_v.get() or "").strip()
            if not text:
                return
            try:
                self.clipboard_clear()
                self.clipboard_append(text)
            except tk.TclError:
                pass

        def copy_segment(_v: tk.StringVar = var) -> None:
            from vault.secret_fields import extract_query_secret

            full = (_v.get() or "").strip()
            seg = extract_query_secret(full) or full
            if not seg:
                return
            try:
                self.clipboard_clear()
                self.clipboard_append(seg)
            except tk.TclError:
                pass

        if kind == "endpoint":
            seg_btn = ttk.Button(
                row_fr, text="Key", style="PC.TButton", width=4, command=copy_segment
            )
            seg_btn.pack(side="left", padx=(0, 2))
            tip = ttk.Label(
                row_fr,
                text="(click Key = segment)",
                style="Muted.TLabel",
            )
            tip.pack(side="left", padx=(0, 2))
        ttk.Button(
            row_fr, text="📋", style="PC.TButton", width=3, command=copy_full
        ).pack(side="left", padx=(0, 2))

        def remove(fr: ttk.Frame = row_fr, rec_box: list | None = None) -> None:
            try:
                fr.destroy()
            except tk.TclError:
                pass
            self._field_rows[:] = [r for r in self._field_rows if r.get("frame") is not fr]
            self._sync_legacy_from_fields()

        ttk.Button(row_fr, text="−", style="PC.TButton", width=2, command=remove).pack(
            side="left"
        )
        rec = {
            "kind": kind,
            "var": var,
            "label_var": label_var,
            "frame": row_fr,
            "label": label,
        }
        self._field_rows.append(rec)
        var.trace_add("write", lambda *_: self._sync_legacy_from_fields())
        label_var.trace_add("write", lambda *_: self._sync_legacy_from_fields())
        self._sync_legacy_from_fields()

    def _kept_field_rows(self) -> list[tuple[dict[str, Any], str, str]]:
        """(rec, label, value) for rows worth saving — fully blank rows are dropped."""
        out: list[tuple[dict[str, Any], str, str]] = []
        for rec in self._field_rows:
            kind = rec.get("kind")
            var = rec.get("var")
            if kind not in ("api", "secret", "endpoint") or var is None:
                continue
            val = (var.get() or "").strip()
            label_var = rec.get("label_var")
            lab = (
                (label_var.get() or "").strip()
                if label_var is not None
                else str(rec.get("label") or "")
            )
            if not val and not lab:
                continue
            out.append((rec, lab, val))
        return out

    def _secret_bodies(self) -> list[str]:
        """Positional secret bodies of kept rows: [0] → paired secret, [1:] → extras."""
        return [val for rec, _lab, val in self._kept_field_rows() if rec.get("kind") == "secret"]

    def _collect_fields(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for rec, lab, val in self._kept_field_rows():
            kind = rec.get("kind")
            # Never persist secret bodies into fields_json — CredMan only.
            out.append(
                {
                    "kind": kind,
                    "label": lab,
                    "value": "" if kind == "secret" else val,
                }
            )
        return out

    def _sync_legacy_from_fields(self) -> None:
        from vault.secret_fields import fields_to_legacy

        rows = []
        for rec in self._field_rows:
            var = rec.get("var")
            label_var = rec.get("label_var")
            rows.append(
                {
                    "kind": rec.get("kind"),
                    "label": (label_var.get() if label_var is not None else "") or "",
                    "value": (var.get() if var is not None else "") or "",
                }
            )
        legacy = fields_to_legacy(rows)
        # Mirror removals too: a deleted last endpoint row must not leave the
        # stale value behind for Save to write back.
        self.endpoint_var.set(legacy.get("endpoint") or "")
        bodies = [str(r["value"] or "").strip() for r in rows if r["kind"] == "secret"]
        self.secret_var.set(bodies[0] if bodies else "")

    def _on_project_typed(self, *_args: Any) -> None:
        # Only treat as manual once the operator focuses/edits Vault after open.
        try:
            if self.focus_get() is self.project_entry:
                self._project_user_edited = True
        except tk.TclError:
            pass

    def _on_key_typed(self, *_args: Any) -> None:
        try:
            if self.focus_get() is self.key_entry:
                self._key_user_edited = True
        except tk.TclError:
            pass
        self._maybe_autofill_project()

    def _maybe_autofill_project(self) -> None:
        if self._project_user_edited or self._initial:
            return
        try:
            from vault.suggest import suggest_project

            suggested = suggest_project(
                value=self.value_var.get(),
                key_name=self.key_var.get(),
                endpoint=self.endpoint_var.get(),
            )
        except Exception:
            return
        if not suggested:
            return
        cur = (self.project_var.get() or "").strip() or "default"
        if cur in ("", "default") and suggested != "default":
            self.project_var.set(suggested)

    def _focus_key_name(self) -> None:
        try:
            self.focus_force()
            self.key_entry.focus_set()
            self.key_entry.selection_range(0, "end")
            self.key_entry.icursor("end")
        except tk.TclError:
            pass

    def _snippet_text(self) -> str:
        return self.snippet.get("1.0", "end").strip()

    def _clear_snippet(self) -> None:
        self.snippet.delete("1.0", "end")

    def _on_snippet_paste(self, _event: Any = None) -> None:
        # Let the paste land, then extract (snippet cleared after success).
        self.after(30, self._extract_snippet)

    def _extract_snippet(self) -> None:
        text = self._snippet_text()
        if not text:
            self.snip_status.configure(text="Paste a curl or SDK snippet first")
            return
        try:
            from vault.snippet_parse import looks_like_snippet, mask_secret, parse_secret_snippet
            from vault.suggest import suggest_key, suggest_project
        except Exception as e:
            self.snip_status.configure(text=f"Parser unavailable: {e}")
            return

        # Bare token pasted into snippet box → treat as the key directly
        parsed = parse_secret_snippet(text)
        if not parsed.ok:
            if looks_like_snippet(text):
                self.snip_status.configure(text="No API key found in snippet")
            else:
                self.snip_status.configure(text="No API key found")
            return

        assert parsed.value
        self.value_var.set(parsed.value)
        if parsed.endpoint and not (self.endpoint_var.get() or "").strip():
            self.endpoint_var.set(parsed.endpoint)
            if not any(r.get("kind") == "endpoint" for r in self._field_rows):
                self._add_field("endpoint", value=parsed.endpoint)
            else:
                for rec in self._field_rows:
                    if rec.get("kind") == "endpoint" and rec.get("var"):
                        if not (rec["var"].get() or "").strip():
                            rec["var"].set(parsed.endpoint)
                        break
        suggested = parsed.suggested_key or suggest_key(
            value=parsed.value, page_url=parsed.endpoint or ""
        )
        if suggested and (not self._key_user_edited or not (self.key_var.get() or "").strip()):
            self.key_var.set(suggested)
        if not self._project_user_edited and not self._initial:
            proj = suggest_project(
                value=parsed.value,
                key_name=self.key_var.get(),
                endpoint=self.endpoint_var.get(),
                page_url=parsed.endpoint or "",
            )
            if proj and proj != "default":
                self.project_var.set(proj)
        # Never leave the raw curl (with key) sitting in the dialog or Notes.
        self._clear_snippet()
        self.snip_status.configure(
            text=f"Extracted {mask_secret(parsed.value)} from {parsed.format}"
        )
        self._maybe_autofill_project()

    def _on_return(self, _event: Any = None) -> str | None:
        # Notes / snippet keep Enter as newline; everywhere else Save.
        try:
            focus = self.focus_get()
            if focus is self.desc or focus is self.snippet:
                return None
        except tk.TclError:
            pass
        self._save()
        return "break"

    def _save(self) -> None:
        # Pending snippet? Extract before save so curl never lands in Notes.
        if self._snippet_text():
            self._extract_snippet()
        key = self.key_var.get().strip()
        if not key:
            messagebox.showerror("Vault", "Key name is required.", parent=self)
            return
        value = self.value_var.get().strip()
        if not self._initial and not value:
            messagebox.showerror(
                "Vault",
                "API key value is required — paste a curl/SDK snippet or the token.",
                parent=self,
            )
            return
        desc = self.desc.get("1.0", "end").strip() or None
        self._sync_legacy_from_fields()
        bodies = self._secret_bodies()
        secret = bodies[0] if bodies else ""
        extra_secrets = bodies[1:]
        fields = self._collect_fields()
        # Refuse to save notes that still embed the live token / curl header / secret.
        needles = [(value, "API key"), (secret, "Secret")] + [
            (s, "Secret") for s in extra_secrets
        ]
        for needle, label in needles:
            if desc and needle and needle in desc:
                messagebox.showerror(
                    "Vault",
                    f"Notes still contain the {label}. Remove it from Notes — "
                    "only the token/secret fields are stored encrypted.",
                    parent=self,
                )
                return
        payload: dict[str, Any] = {
            "key": key,
            "project": self.project_var.get().strip() or "default",
            "endpoint": self.endpoint_var.get().strip() or None,
            "description": desc,
            "value": value or None,
            "fields": fields,
        }
        if secret:
            payload["secret"] = secret
        elif self._secret_withheld:
            pass  # paired body never loaded into the dialog — leave it unchanged
        elif self._initial and self._had_secret and not secret:
            # Explicit clear when editing an entry that already had a paired secret.
            payload["secret"] = ""
        if self._extras_known:
            payload["extra_secrets"] = extra_secrets
        # False keeps the dialog open (async conflict confirms).
        keep_open = self._on_save(payload)
        if keep_open is False:
            return
        self.destroy()


class ImportEnvDialog(tk.Toplevel):
    """Preview keepers from a .env file, with Vault dedupe, then import selected."""

    _DEDUPE_LABEL = {
        "new": "NEW",
        "update": "UPDATE",
        "identical": "SAME",
        "value_twin": "DUP value",
    }

    def __init__(
        self,
        master: tk.Tk,
        *,
        content: str,
        source_label: str,
        default_project: str = "default",
        vault_kind: str | None = None,
        on_done,
    ) -> None:
        super().__init__(master)
        self.title(f"Import {source_label}")
        self.configure(bg=PC["bg"])
        self.resizable(True, True)
        self.transient(master)
        self.grab_set()
        self._content = content
        self._source_label = source_label
        self._vault_kind = vault_kind
        self._on_done = on_done
        self._vars: dict[str, tk.BooleanVar] = {}
        self._inner: ttk.Frame | None = None
        self._canvas: tk.Canvas | None = None
        apply_dark_titlebar(self)
        begin = getattr(master, "begin_chrome_modal", None)
        if callable(begin):
            begin()
        self.bind("<Destroy>", self._on_destroy_chrome, add="+")

        pad = {"padx": 14, "pady": 4}
        self.summary_var = tk.StringVar(value="")
        ttk.Label(self, textvariable=self.summary_var, style="Section.TLabel").grid(
            row=0, column=0, columnspan=2, sticky="w", **pad
        )

        proj_row = ttk.Frame(self, style="PC.TFrame")
        proj_row.grid(row=1, column=0, columnspan=2, sticky="ew", padx=14, pady=4)
        ttk.Label(proj_row, text="Vault", style="Muted.TLabel").pack(side="left", padx=(0, 8))
        self.project_var = tk.StringVar(value=default_project)
        self.project_entry = ttk.Entry(
            proj_row, textvariable=self.project_var, width=24, style="PC.TEntry"
        )
        self.project_entry.pack(side="left")
        ttk.Button(proj_row, text="Rescan", style="PC.TButton", command=self._rescan).pack(
            side="left", padx=(8, 0)
        )
        ttk.Label(
            proj_row,
            text="dedupe vs existing · SAME/DUP unchecked by default",
            style="Muted.TLabel",
        ).pack(side="left", padx=(8, 0))

        list_frame = ttk.Frame(self, style="PC.TFrame")
        list_frame.grid(row=2, column=0, columnspan=2, sticky="nsew", padx=14, pady=4)
        self.grid_rowconfigure(2, weight=1)
        self.grid_columnconfigure(0, weight=1)

        self._canvas = tk.Canvas(list_frame, bg=PC["elevated"], highlightthickness=0, height=280)
        scroll = ttk.Scrollbar(list_frame, orient="vertical", command=self._canvas.yview)
        self._inner = ttk.Frame(self._canvas, style="PC.TFrame")
        self._inner.bind(
            "<Configure>",
            lambda e: self._canvas.configure(scrollregion=self._canvas.bbox("all")),
        )
        self._canvas.create_window((0, 0), window=self._inner, anchor="nw")
        self._canvas.configure(yscrollcommand=scroll.set)
        self._canvas.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

        btns = ttk.Frame(self, style="PC.TFrame")
        btns.grid(row=3, column=0, columnspan=2, sticky="ew", padx=14, pady=(8, 14))
        ttk.Button(btns, text="Cancel", style="PC.TButton", command=self.destroy).pack(
            side="right", padx=4
        )
        ttk.Button(btns, text="Import selected", style="Accent.TButton", command=self._import).pack(
            side="right"
        )
        ttk.Button(btns, text="New only", style="PC.TButton", command=self._select_new).pack(
            side="left", padx=4
        )
        ttk.Button(btns, text="All", style="PC.TButton", command=self._select_all).pack(side="left")
        ttk.Button(btns, text="None", style="PC.TButton", command=self._select_none).pack(
            side="left", padx=4
        )
        self.bind("<Escape>", lambda _e: self.destroy())
        self.geometry("620x460")
        self._rescan()

    def _on_destroy_chrome(self, _event: Any = None) -> None:
        if str(_event.widget) != str(self):
            return
        end = getattr(self.master, "end_chrome_modal", None)
        if callable(end):
            end()

    def _rescan(self) -> None:
        from vault.env_import import scan_env_text
        from vault.snippet_parse import mask_secret

        assert self._inner is not None
        for child in self._inner.winfo_children():
            child.destroy()
        self._vars.clear()

        proj = (self.project_var.get() or "").strip() or "default"
        scanned = scan_env_text(
            self._content,
            default_project=proj,
            with_dedupe=True,
            vault_kind=self._vault_kind,
        )
        self._keepers = [c for c in scanned if c.keep]
        skipped = sum(1 for c in scanned if not c.keep)
        counts = {
            "new": sum(1 for c in self._keepers if c.dedupe == "new"),
            "update": sum(1 for c in self._keepers if c.dedupe == "update"),
            "identical": sum(1 for c in self._keepers if c.dedupe == "identical"),
            "value_twin": sum(1 for c in self._keepers if c.dedupe == "value_twin"),
        }
        self.summary_var.set(
            f"{len(self._keepers)} keepers · {skipped} skipped · "
            f"new {counts['new']} · update {counts['update']} · "
            f"same {counts['identical']} · value-dup {counts['value_twin']}"
        )

        if not self._keepers:
            ttk.Label(
                self._inner,
                text="No API keys / secrets found for this vault filter.",
                style="Muted.TLabel",
            ).pack(anchor="w", padx=8, pady=12)
            return

        from tray.powercore_chrome_widgets import PowerCoreChromeCheck

        for c in self._keepers:
            var = tk.BooleanVar(value=bool(c.default_selected))
            self._vars[c.key] = var
            row = ttk.Frame(self._inner, style="PC.TFrame")
            row.pack(fill="x", padx=4, pady=2)
            badge = self._DEDUPE_LABEL.get(c.dedupe, c.dedupe)
            label = f"[{badge}]  {c.key}  ·  {c.suggested_project}"
            if c.is_llm:
                label += "  ·  llm"
            if c.value_twins:
                label += f"  ·  twin→{c.value_twins[0].get('key_name')}"
            label += f"  ·  {mask_secret(c.value)}"
            PowerCoreChromeCheck(row, text=label, variable=var, colors=PC).pack(side="left")

    def _select_all(self) -> None:
        for v in self._vars.values():
            v.set(True)

    def _select_none(self) -> None:
        for v in self._vars.values():
            v.set(False)

    def _select_new(self) -> None:
        for c in self._keepers:
            var = self._vars.get(c.key)
            if var is not None:
                var.set(c.dedupe == "new")

    def _import(self) -> None:
        selected = [k for k, v in self._vars.items() if v.get()]
        if not selected:
            messagebox.showinfo("Vault", "Select at least one key.", parent=self)
            return
        proj = (self.project_var.get() or "").strip()
        body = {
            "content": self._content,
            "keys": selected,
            "project": proj or None,
            "overwrite": True,
            "allow_value_duplicate": True,
            "skip_identical": True,
            "vault_kind": self._vault_kind,
            "dry_run": False,
            "source_label": self._source_label,
        }
        self._on_done(body)
        self.destroy()


class ProductPromoModal(tk.Toplevel):
    """Chrome-style product promo — Buy opens the product page on powercore.app."""

    def __init__(
        self,
        master: tk.Tk,
        *,
        product: dict[str, Any],
        on_shelf_refresh=None,
        on_open_product=None,
    ) -> None:
        super().__init__(master)
        self.title(str(product.get("label") or "PowerCore product"))
        self.configure(bg=PC["bg"])
        self.resizable(False, False)
        self.transient(master)
        self.grab_set()
        self.attributes("-topmost", True)
        self._product = product
        self._on_shelf_refresh = on_shelf_refresh
        self._on_open_product = on_open_product
        apply_dark_titlebar(self)

        pad = {"padx": 16, "pady": 4}
        label = str(product.get("label") or product.get("product_id") or "Product")
        ttk.Label(self, text=label, style="Title.TLabel").grid(
            row=0, column=0, columnspan=2, sticky="w", padx=16, pady=(16, 4)
        )
        tagline = str(product.get("tagline") or "").strip()
        if tagline:
            ttk.Label(self, text=tagline, style="Muted.TLabel", wraplength=360).grid(
                row=1, column=0, columnspan=2, sticky="w", padx=16, pady=(0, 8)
            )
        price = product.get("price_usd")
        if price is not None:
            ttk.Label(self, text=f"${price:g}", style="Section.TLabel").grid(
                row=2, column=0, sticky="w", **pad
            )

        self._status = ttk.Label(self, text="", style="Muted.TLabel", wraplength=360)
        self._status.grid(row=3, column=0, columnspan=2, sticky="w", padx=16, pady=(4, 8))

        btns = ttk.Frame(self, style="PC.TFrame")
        btns.grid(row=4, column=0, columnspan=2, sticky="ew", padx=16, pady=(8, 16))
        ttk.Button(btns, text="Close", style="PC.TButton", command=self.destroy).pack(
            side="right", padx=4
        )
        ttk.Button(
            btns,
            text="View on store",
            style="PC.TButton",
            command=self._view_store,
        ).pack(side="right", padx=4)
        self._buy_btn = ttk.Button(
            btns,
            text="Buy",
            style="Accent.TButton",
            command=self._buy,
        )
        self._buy_btn.pack(side="right", padx=4)
        if not product.get("checkout_ready"):
            self._buy_btn.state(["disabled"])
            self._status.configure(
                text="Checkout is not live for this product yet — open the store page instead."
            )

        self.bind("<Escape>", lambda _e: self.destroy())
        self.after(40, self.focus_force)

    def _view_store(self) -> None:
        url = str(self._product.get("store_url") or "https://powercore.app")
        webbrowser.open(url)

    def _buy(self) -> None:
        pid = str(self._product.get("product_id") or "").strip()
        if not pid:
            return
        self._view_store()
        self.destroy()


class SettingsModal(tk.Toplevel):
    """Gear popout — Window · Security · Vincent · Hotkeys."""

    def __init__(
        self,
        master: tk.Tk,
        *,
        http_json,
        on_saved=None,
        on_open_product=None,
        on_passcode_changed=None,
        on_window_prefs_changed=None,
        initial_page: str | None = None,
    ) -> None:
        super().__init__(master)
        self.title("Vault settings")
        self.configure(bg=PC["bg"])
        self.resizable(True, True)
        self.minsize(560, 520)
        self.geometry(f"{_MIN_W}x{_MIN_H}")
        self.transient(master)
        self.attributes("-topmost", True)
        self._http = http_json
        self._on_saved = on_saved
        self._on_open_product = on_open_product
        self._on_passcode_changed = on_passcode_changed
        self._on_window_prefs_changed = on_window_prefs_changed
        self._wrap_labels: list[tk.Label] = []
        apply_dark_titlebar(self)

        # Footer pinned outside the scroll region so Save/Close never clip.
        footer = ttk.Frame(self, style="PC.TFrame")
        footer.grid(row=1, column=0, sticky="ew", padx=14, pady=(8, 14))
        ttk.Button(footer, text="Close", style="PC.TButton", command=self._request_close).pack(
            side="right", padx=4
        )
        self._save_btn = ttk.Button(footer, text="Save", style="Accent.TButton", command=self._save)
        self._save_btn.pack(side="right")
        self.protocol("WM_DELETE_WINDOW", self._request_close)

        outer = ttk.Frame(self, style="PC.TFrame")
        outer.grid(row=0, column=0, sticky="nsew")
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(0, weight=1)

        canvas = tk.Canvas(outer, bg=PC["bg"], highlightthickness=0, bd=0)
        canvas.grid(row=0, column=0, sticky="nsew")
        scroll = PowerCoreChromeScrollbar(outer, orient="vertical", command=canvas.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        canvas.configure(yscrollcommand=scroll.set)

        self._body = tk.Frame(canvas, bg=PC["bg"], highlightthickness=0, bd=0)
        self._body_id = canvas.create_window((0, 0), window=self._body, anchor="nw")
        self._canvas = canvas

        def _on_body_configure(_e=None) -> None:
            # Never let the scroll region be shorter than the view: a short page (Vincent,
            # Hotkeys) could otherwise be wheel-scrolled down, leaving a blank band at the top.
            bbox = canvas.bbox("all") or (0, 0, 0, 0)
            h = max(int(bbox[3]), int(canvas.winfo_height()))
            canvas.configure(scrollregion=(0, 0, int(bbox[2]), h))
            if int(bbox[3]) <= int(canvas.winfo_height()):
                canvas.yview_moveto(0)

        def _on_canvas_configure(e) -> None:
            w = max(200, int(e.width))
            canvas.itemconfigure(self._body_id, width=w)
            wrap = max(160, w - 36)
            for lab in self._wrap_labels:
                try:
                    lab.configure(wraplength=wrap)
                except tk.TclError:
                    pass
            _on_body_configure()

        self._body.bind("<Configure>", _on_body_configure)
        canvas.bind("<Configure>", _on_canvas_configure)

        def _wheel(event) -> str | None:
            bbox = canvas.bbox("all") or (0, 0, 0, 0)
            if getattr(event, "delta", 0) and int(bbox[3]) > int(canvas.winfo_height()):
                canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
            return "break"

        def _bind_wheel(_e=None) -> None:
            canvas.bind_all("<MouseWheel>", _wheel)

        def _unbind_wheel(_e=None) -> None:
            canvas.unbind_all("<MouseWheel>")

        canvas.bind("<Enter>", _bind_wheel)
        canvas.bind("<Leave>", _unbind_wheel)
        self._body.bind("<Enter>", _bind_wheel)
        self.bind("<Destroy>", lambda e: _unbind_wheel() if e.widget is self else None, add="+")

        row = 0
        tk.Label(
            self._body,
            text="Settings",
            bg=PC["bg"],
            fg=PC["fg"],
            font=ui_font(14, "bold"),
            anchor="w",
        ).grid(row=row, column=0, sticky="ew", padx=14, pady=(14, 6))
        row += 1

        tab_row = tk.Frame(self._body, bg=PC["bg"], highlightthickness=0)
        tab_row.grid(row=row, column=0, sticky="ew", padx=14, pady=(0, 8))
        row += 1
        self._settings_page = "window"
        self._settings_tab_btns: dict[str, tk.Label] = {}
        self._settings_pages: dict[str, tk.Frame] = {}

        pages_host = tk.Frame(self._body, bg=PC["bg"], highlightthickness=0)
        pages_host.grid(row=row, column=0, sticky="nsew", padx=0, pady=0)
        self._body.rowconfigure(row, weight=1)
        row += 1

        window_page = tk.Frame(pages_host, bg=PC["bg"], highlightthickness=0)
        security_page = tk.Frame(pages_host, bg=PC["bg"], highlightthickness=0)
        quick_ask_page = tk.Frame(pages_host, bg=PC["bg"], highlightthickness=0)
        hotkeys_page = tk.Frame(pages_host, bg=PC["bg"], highlightthickness=0)
        self._settings_pages = {
            "window": window_page,
            "security": security_page,
            "quick_ask": quick_ask_page,
            "hotkeys": hotkeys_page,
        }

        for key, label in (
            ("window", "Window"),
            ("security", "Security"),
            ("quick_ask", "Vincent"),
            ("hotkeys", "Hotkeys"),
        ):
            lab = tk.Label(
                tab_row,
                text=label,
                bg=PC["bg"],
                fg=PC["muted"],
                font=ui_font(9, "bold"),
                cursor="hand2",
                padx=10,
                pady=4,
            )
            lab.pack(side="left", padx=(0, 4))
            lab.bind("<Button-1>", lambda _e, k=key: self._select_settings_page(k))
            self._settings_tab_btns[key] = lab

        from tray.settings_window import build_window_page

        build_window_page(
            window_page,
            colors=PC,
            on_changed=self._on_window_prefs_changed,
        ).pack(fill="both", expand=True)

        from tray.settings_security import build_security_page

        build_security_page(
            security_page,
            wrap_labels=self._wrap_labels,
            on_passcode_changed=self._on_passcode_changed,
        )

        qrow = 0
        tk.Label(
            quick_ask_page,
            text="Vincent",
            bg=PC["bg"],
            fg=PC["fg"],
            font=ui_font(10, "bold"),
            anchor="w",
        ).grid(row=qrow, column=0, sticky="ew", padx=14, pady=(8, 2))
        qrow += 1
        qa_hint = tk.Label(
            quick_ask_page,
            text="Saved to the Vincent prefs used on Send.",
            bg=PC["bg"],
            fg=PC["muted"],
            font=ui_font(8),
            anchor="w",
            justify="left",
            wraplength=360,
        )
        qa_hint.grid(row=qrow, column=0, sticky="ew", padx=14, pady=(0, 8))
        self._wrap_labels.append(qa_hint)
        qrow += 1

        instr_row = tk.Frame(quick_ask_page, bg=PC["bg"], highlightthickness=0)
        instr_row.grid(row=qrow, column=0, sticky="ew", padx=14, pady=(4, 2))
        quick_ask_page.columnconfigure(0, weight=1)
        self._instr_prev_btn = ttk.Button(
            instr_row, text="‹", width=3, style="PC.TButton", command=lambda: self._instr_shift(-1)
        )
        self._instr_prev_btn.pack(side="left")
        self._instr_page_var = tk.StringVar(value="1 / 1")
        tk.Label(
            instr_row,
            textvariable=self._instr_page_var,
            bg=PC["bg"],
            fg=PC["muted"],
            font=ui_font(8),
        ).pack(side="left", padx=6)
        self._instr_next_btn = ttk.Button(
            instr_row, text="›", width=3, style="PC.TButton", command=lambda: self._instr_shift(1)
        )
        self._instr_next_btn.pack(side="left")
        self._instr_add_btn = ttk.Button(
            instr_row, text="Add", width=4, style="PC.TButton", command=self._instr_add
        )
        self._instr_add_btn.pack(side="left", padx=(6, 0))
        self._instr_sets: list[dict] = []
        self._instr_index = 0
        qrow += 1

        tk.Label(
            quick_ask_page,
            text="Custom instructions",
            bg=PC["bg"],
            fg=PC["muted"],
            font=ui_font(8),
            anchor="w",
        ).grid(row=qrow, column=0, sticky="ew", padx=14, pady=(4, 2))
        qrow += 1
        self.custom_text = tk.Text(
            quick_ask_page,
            height=7,
            bg=PC["elevated"],
            fg=PC["fg"],
            insertbackground=PC["fg"],
            relief="flat",
            bd=0,
            font=ui_font(9),
            highlightthickness=0,
            wrap="word",
        )
        self.custom_text.grid(row=qrow, column=0, sticky="ew", padx=14, pady=(4, 16))
        quick_ask_page.columnconfigure(0, weight=1)

        from tray.settings_hotkeys import build_hotkeys_page

        build_hotkeys_page(hotkeys_page, colors=PC).pack(fill="both", expand=True)

        self._body.columnconfigure(0, weight=1)
        self._select_settings_page(initial_page or "window")
        self.bind("<Escape>", lambda _e: self._request_close())
        self.after(40, self._load)


    def _request_close(self) -> None:
        self.destroy()


    def _select_settings_page(self, key: str) -> None:
        self._settings_page = key
        for k, frame in self._settings_pages.items():
            frame.pack_forget()
        page = self._settings_pages.get(key)
        if page is not None:
            page.pack(fill="both", expand=True)
        canvas = getattr(self, "_canvas", None)
        if canvas is not None:  # every page starts at its top
            canvas.yview_moveto(0)
        for k, lab in self._settings_tab_btns.items():
            if k == key:
                lab.configure(fg=PC["accent"])
            else:
                lab.configure(fg=PC["muted"])
        save_btn = getattr(self, "_save_btn", None)
        if save_btn is not None and not save_btn.winfo_ismapped():
            save_btn.pack(side="right")

    def _err_text(self, body: dict, code: int) -> str:
        detail = body.get("detail") if isinstance(body, dict) else None
        if isinstance(detail, dict):
            return str(detail.get("error") or detail)
        if isinstance(body, dict) and body.get("error"):
            return str(body["error"])
        return f"HTTP {code}"

    def _instr_flush_fields(self) -> None:
        if not getattr(self, "_instr_sets", None):
            return
        idx = max(0, min(int(getattr(self, "_instr_index", 0) or 0), len(self._instr_sets) - 1))
        cur = self._instr_sets[idx]
        cur["custom_instructions"] = self.custom_text.get("1.0", "end-1c")
        # Preserve stored override/label; UI edits only custom instructions.

    def _instr_show(self, idx: int) -> None:
        if not self._instr_sets:
            return
        self._instr_index = max(0, min(idx, len(self._instr_sets) - 1))
        cur = self._instr_sets[self._instr_index]
        self.custom_text.delete("1.0", tk.END)
        self.custom_text.insert("1.0", str(cur.get("custom_instructions") or ""))
        self._instr_page_var.set(f"{self._instr_index + 1} / {len(self._instr_sets)}")
        try:
            self._instr_prev_btn.configure(state="normal" if self._instr_index > 0 else "disabled")
            self._instr_next_btn.configure(
                state="normal" if self._instr_index < len(self._instr_sets) - 1 else "disabled"
            )
            self._instr_add_btn.configure(
                state="disabled" if len(self._instr_sets) >= 12 else "normal"
            )
        except tk.TclError:
            pass

    def _instr_shift(self, delta: int) -> None:
        if not self._instr_sets:
            return
        self._instr_flush_fields()
        last = max(0, len(self._instr_sets) - 1)
        nxt = max(0, min(self._instr_index + int(delta), last))
        self._instr_show(nxt)

    def _instr_add(self) -> None:
        if not self._instr_sets:
            self._instr_sets = [
                {
                    "id": "set-1",
                    "label": "Set 1",
                    "custom_instructions": "",
                    "system_prompt_override": None,
                }
            ]
        if len(self._instr_sets) >= 12:
            self._instr_show(self._instr_index)
            return
        self._instr_flush_fields()
        self._instr_sets.append(
            {
                "id": f"set-{len(self._instr_sets) + 1}",
                "label": f"Set {len(self._instr_sets) + 1}",
                "custom_instructions": "",
                "system_prompt_override": None,
            }
        )
        self._instr_show(len(self._instr_sets) - 1)

    def _load(self) -> None:
        def work() -> None:
            code_p, prefs_body = self._http("GET", "/v1/rotator/prefs", None)

            def done() -> None:
                if code_p != 200:
                    return
                prefs = (
                    prefs_body.get("prefs")
                    if isinstance(prefs_body.get("prefs"), dict)
                    else {}
                )
                raw_sets = prefs.get("instruction_sets")
                sets: list[dict] = []
                if isinstance(raw_sets, list):
                    for item in raw_sets:
                        if isinstance(item, dict):
                            sets.append(
                                {
                                    "id": str(item.get("id") or f"set-{len(sets) + 1}"),
                                    "label": str(item.get("label") or ""),
                                    "custom_instructions": str(
                                        item.get("custom_instructions") or ""
                                    ),
                                    "system_prompt_override": item.get(
                                        "system_prompt_override"
                                    ),
                                    "when_hints": list(item.get("when_hints") or [])
                                    if isinstance(item.get("when_hints"), list)
                                    else [],
                                    "domains": list(item.get("domains") or [])
                                    if isinstance(item.get("domains"), list)
                                    else [],
                                    "stats": item.get("stats")
                                    if isinstance(item.get("stats"), dict)
                                    else {},
                                }
                            )
                if not sets:
                    sets = [
                        {
                            "id": "set-1",
                            "label": "Set 1",
                            "custom_instructions": str(
                                prefs.get("custom_instructions") or ""
                            ),
                            "system_prompt_override": prefs.get("system_prompt_override"),
                            "when_hints": [],
                            "domains": [],
                            "stats": {},
                        }
                    ]
                try:
                    idx = int(prefs.get("instruction_set_index") or 0)
                except (TypeError, ValueError):
                    idx = 0
                self._instr_sets = sets
                self._instr_show(idx)

            self.after(0, done)

        threading.Thread(target=work, daemon=True).start()

    def _save(self) -> None:
        self._instr_flush_fields()
        cur = (
            self._instr_sets[self._instr_index]
            if self._instr_sets
            else {
                "custom_instructions": self.custom_text.get("1.0", "end-1c"),
                "system_prompt_override": None,
            }
        )
        patch = {
            "custom_instructions": str(cur.get("custom_instructions") or ""),
            "system_prompt_override": cur.get("system_prompt_override") or None,
            "instruction_sets": list(self._instr_sets or []),
            "instruction_set_index": int(getattr(self, "_instr_index", 0) or 0),
        }

        def work() -> None:
            code, body = self._http("PUT", "/v1/rotator/prefs", patch)

            def done() -> None:
                if code != 200:
                    messagebox.showerror("Settings", self._err_text(body, code), parent=self)
                    return
                prefs = body.get("prefs") if isinstance(body.get("prefs"), dict) else patch
                if callable(self._on_saved):
                    self._on_saved(prefs)
                messagebox.showinfo("Settings", "Saved.", parent=self)
                self.destroy()

            self.after(0, done)

        threading.Thread(target=work, daemon=True).start()


def presence_store_url(product_id: str) -> str:
    from vault.store_catalog import product_store_url_for_id

    return product_store_url_for_id(product_id)


def _load_spotlight_photo(path: Path, *, max_height: int = 110) -> tk.PhotoImage | None:
    """Load a PNG for Tk, resizing with Pillow when needed. Never raises."""
    if not path.is_file():
        return None
    try:
        from PIL import Image, ImageTk

        im = Image.open(path)
        if im.mode not in ("RGB", "RGBA"):
            im = im.convert("RGBA")
        if im.height > max_height:
            ratio = max_height / float(im.height)
            im = im.resize(
                (max(1, int(im.width * ratio)), max_height),
                Image.Resampling.LANCZOS,
            )
        return ImageTk.PhotoImage(im)
    except Exception:
        try:
            photo = tk.PhotoImage(file=str(path))
            h = photo.height()
            if h > max_height:
                factor = max(1, h // max_height)
                photo = photo.subsample(factor, factor)
            return photo
        except Exception:
            return None


class SecretViewCard(tk.Toplevel):
    """Post-select API info card — reveal, copy, optional OpenRouter rotate."""

    def __init__(
        self,
        master: tk.Tk,
        *,
        secret: dict[str, Any],
        on_activity: Any = None,
        on_changed: Any = None,
    ) -> None:
        super().__init__(master)
        self.title("API key")
        self.configure(bg=PC["bg"])
        self.resizable(False, False)
        self.transient(master)
        self.grab_set()
        self._secret = secret
        self._sid = str(secret.get("id") or "")
        self._plain: str | None = None
        self._secret_plain: str | None = None
        self._shown = False
        self._secret_shown = False
        self._on_activity = on_activity
        self._on_changed = on_changed
        begin = getattr(master, "begin_chrome_modal", None)
        if callable(begin):
            begin()
        self.bind("<Destroy>", self._on_destroy_chrome, add="+")
        apply_dark_titlebar(self)

        pad = {"padx": 14, "pady": 4}
        key_name = str(secret.get("key_name") or "")
        project = str(secret.get("project") or "default")
        ttk.Label(self, text=key_name or "(unnamed)", style="Section.TLabel").grid(
            row=0, column=0, columnspan=3, sticky="w", **pad
        )
        ttk.Label(self, text=f"Vault · {project}", style="Muted.TLabel").grid(
            row=1, column=0, columnspan=3, sticky="w", padx=14, pady=(0, 6)
        )

        img_frame = ttk.Frame(self, style="PC.TFrame")
        img_frame.grid(row=2, column=0, columnspan=3, sticky="ew", padx=14, pady=(0, 6))
        self._card_photo: Any = None
        self._card_img_label = tk.Label(img_frame, bg=PC["elevated"], text="No card image")
        self._card_img_label.pack(side="left", padx=(0, 10))
        img_btns = ttk.Frame(img_frame, style="PC.TFrame")
        img_btns.pack(side="left", fill="y")
        ttk.Label(img_btns, text="Card image", style="Muted.TLabel").pack(anchor="w")
        ttk.Button(
            img_btns, text="Browse…", style="PC.TButton", command=self._browse_card_image
        ).pack(anchor="w", pady=2)
        ttk.Button(
            img_btns, text="Paste image", style="PC.TButton", command=self._paste_card_image
        ).pack(anchor="w", pady=2)
        ttk.Button(
            img_btns, text="Clear", style="PC.TButton", command=self._clear_card_image
        ).pack(anchor="w", pady=2)
        # Ctrl+V pastes a clipboard image onto the card (same as Paste image).
        self.bind("<Control-v>", self._on_ctrl_v_card_image)
        self.bind("<Control-V>", self._on_ctrl_v_card_image)
        self.after(20, self._refresh_card_image)

        ttk.Label(self, text="API key / token", style="Muted.TLabel").grid(
            row=3, column=0, sticky="w", **pad
        )
        self._value_var = tk.StringVar(value="••••••••••••••••")
        from tray.clearable_entry import wrap_clearable_entry

        val_fr, self._value_entry, _ = wrap_clearable_entry(
            self, self._value_var, colors=PC, width=36, show="•"
        )
        val_fr.grid(row=4, column=0, columnspan=2, sticky="ew", padx=(14, 4), pady=4)

        copy_btn = ttk.Button(
            self, text="📋 Copy", style="Accent.TButton", command=self._copy
        )
        copy_btn.grid(row=4, column=2, sticky="e", padx=(0, 14), pady=4)

        show_row = ttk.Frame(self, style="PC.TFrame")
        show_row.grid(row=5, column=0, columnspan=3, sticky="ew", padx=14, pady=(0, 4))
        self._show_btn = ttk.Button(
            show_row, text="Show", style="PC.TButton", command=self._toggle_show
        )
        self._show_btn.pack(side="left")
        self._status = ttk.Label(show_row, text="", style="Muted.TLabel")
        self._status.pack(side="left", padx=(10, 0))

        ttk.Label(self, text="Secret", style="Muted.TLabel").grid(
            row=6, column=0, sticky="w", **pad
        )
        self._secret_var = tk.StringVar(value="(none)")
        sec_fr, self._secret_entry, _ = wrap_clearable_entry(
            self, self._secret_var, colors=PC, width=36, show=""
        )
        sec_fr.grid(row=7, column=0, columnspan=2, sticky="ew", padx=(14, 4), pady=4)
        self._secret_copy_btn = ttk.Button(
            self, text="📋 Copy", style="PC.TButton", command=self._copy_secret
        )
        self._secret_copy_btn.grid(row=7, column=2, sticky="e", padx=(0, 14), pady=4)
        secret_show_row = ttk.Frame(self, style="PC.TFrame")
        secret_show_row.grid(row=8, column=0, columnspan=3, sticky="ew", padx=14, pady=(0, 4))
        self._secret_show_btn = ttk.Button(
            secret_show_row,
            text="Show secret",
            style="PC.TButton",
            command=self._toggle_secret_show,
        )
        self._secret_show_btn.pack(side="left")

        tags = [str(t).lower() for t in (secret.get("tags") or [])]
        vault_kind = ""
        try:
            from vault import catalog as cat

            v = cat.get_vault(str(secret.get("project") or "default"))
            vault_kind = str((v or {}).get("kind") or "")
        except Exception:
            pass
        self._is_llm_card = vault_kind == "llm" or "llm" in tags

        next_row = 9
        self._endpoint_frame = ttk.Frame(self, style="PC.TFrame")
        self._endpoint_frame.grid(row=next_row, column=0, columnspan=3, sticky="ew", padx=14, pady=4)
        next_row += 1
        self._extra_secret_plain: list[str] = []
        self._render_field_rows()

        self._model_var = tk.StringVar(value=str(secret.get("model") or ""))
        self._model_dd = None
        if self._is_llm_card:
            ttk.Label(self, text="Model", style="Muted.TLabel").grid(
                row=next_row, column=0, sticky="w", **pad
            )
            next_row += 1
            model_row = ttk.Frame(self, style="PC.TFrame")
            model_row.grid(row=next_row, column=0, columnspan=3, sticky="ew", padx=14, pady=4)
            next_row += 1
            try:
                from tray.powercore_chrome_dropdown import PowerCoreChromeDropdown

                self._model_dd = PowerCoreChromeDropdown(
                    model_row,
                    textvariable=self._model_var,
                    values=[self._model_var.get()] if self._model_var.get() else [],
                    width=34,
                )
                self._model_dd.pack(side="left", fill="x", expand=True)
            except Exception:
                ttk.Entry(
                    model_row, textvariable=self._model_var, width=36, style="PC.TEntry"
                ).pack(side="left", fill="x", expand=True)
            ttk.Button(
                model_row, text="Refresh", style="PC.TButton", command=self._refresh_models
            ).pack(side="left", padx=(6, 0))
            self.after(80, self._refresh_models)

        used = (secret.get("last_used_at") or "").strip()
        if used:
            ttk.Label(
                self,
                text=f"Last used: {used}",
                style="Muted.TLabel",
            ).grid(row=next_row, column=0, columnspan=3, sticky="w", **pad)
            next_row += 1

        notes = (secret.get("description") or "").strip()
        if notes:
            ttk.Label(self, text="Notes", style="Muted.TLabel").grid(
                row=next_row, column=0, sticky="w", **pad
            )
            next_row += 1
            note_box = tk.Text(
                self,
                height=3,
                width=42,
                bg=PC["elevated"],
                fg=PC["fg"],
                insertbackground=PC["fg"],
                relief="flat",
                bd=0,
                font=ui_font(9),
                highlightthickness=0,
                wrap="word",
            )
            note_box.grid(row=next_row, column=0, columnspan=3, sticky="ew", padx=14, pady=4)
            next_row += 1
            note_box.insert("1.0", notes)
            note_box.configure(state="disabled")

        btns = ttk.Frame(self, style="PC.TFrame")
        btns.grid(row=next_row, column=0, columnspan=3, sticky="ew", padx=14, pady=(10, 14))
        ttk.Button(btns, text="Close", style="PC.TButton", command=self.destroy).pack(
            side="right", padx=4
        )
        ttk.Button(btns, text="Edit", style="PC.TButton", command=self._edit).pack(
            side="right", padx=4
        )
        self._rotate_btn = ttk.Button(
            btns, text="Rotate (OpenRouter)", style="PC.TButton", command=self._rotate
        )
        # Shown after reveal classifies the secret.
        self._rotate_btn.pack(side="left")
        self._rotate_btn.pack_forget()

        self.bind("<Escape>", lambda _e: self.destroy())
        self.after(30, self._load_value)
        self._bump()

    def _refresh_card_image(self) -> None:
        from vault.card_image import resolve_card_image_path

        path = resolve_card_image_path(self._secret)
        photo = _load_spotlight_photo(path, max_height=96) if path else None
        self._card_photo = photo
        if photo is not None:
            self._card_img_label.configure(image=photo, text="")
        else:
            self._card_img_label.configure(image="", text="No card image")

    def _persist_card_image_name(self, name: str | None) -> None:
        from vault import service as vault_service

        out = vault_service.update_secret(self._sid, card_image=name if name is not None else "")
        if not out.get("ok"):
            messagebox.showerror("Vault", f"Could not save card image: {out.get('error')}")
            return
        self._secret["card_image"] = name or None
        self._refresh_card_image()
        if callable(self._on_changed):
            try:
                self._on_changed()
            except Exception:
                pass

    def _browse_card_image(self) -> None:
        from vault.card_image import save_card_image_file

        path = filedialog.askopenfilename(
            parent=self,
            title="Card image",
            filetypes=[
                ("Images", "*.png *.jpg *.jpeg *.gif *.webp *.bmp"),
                ("All files", "*.*"),
            ],
        )
        if not path:
            return
        try:
            name = save_card_image_file(self._sid, Path(path))
        except Exception as e:
            messagebox.showerror("Vault", f"Could not store image:\n{e}")
            return
        self._persist_card_image_name(name)

    def _paste_card_image(self) -> None:
        from vault.card_image import save_card_image_from_clipboard

        try:
            name = save_card_image_from_clipboard(self._sid)
        except Exception as e:
            messagebox.showerror("Vault", f"Clipboard image failed:\n{e}")
            return
        if not name:
            messagebox.showinfo("Vault", "Clipboard has no image. Copy a PNG/JPEG first.")
            return
        self._persist_card_image_name(name)

    def _on_ctrl_v_card_image(self, _event: Any = None) -> str | None:
        """Prefer clipboard image; leave text paste to focused entries."""
        w = self.focus_get()
        if w is not None and str(w.winfo_class()) in {"Entry", "TEntry", "Text"}:
            return None
        self._paste_card_image()
        return "break"

    def _clear_card_image(self) -> None:
        from vault.card_image import clear_card_image

        clear_card_image(self._sid)
        self._persist_card_image_name("")

    def _on_destroy_chrome(self, _event: Any = None) -> None:
        if str(_event.widget) != str(self):
            return
        end = getattr(self.master, "end_chrome_modal", None)
        if callable(end):
            end()

    def _render_field_rows(self) -> None:
        from vault.secret_fields import extract_query_secret, normalize_fields

        for child in self._endpoint_frame.winfo_children():
            child.destroy()
        fields = normalize_fields(self._secret.get("fields"))
        if not fields and self._secret.get("endpoint"):
            fields = [{"kind": "endpoint", "label": "", "value": str(self._secret["endpoint"])}]
        extras = list(getattr(self, "_extra_secret_plain", None) or [])
        secret_idx = 0
        for row in fields:
            kind = row.get("kind")
            val = str(row.get("value") or "")
            if kind == "secret":
                secret_idx += 1
                if secret_idx == 1:
                    continue  # paired secret UI above
                body = extras[secret_idx - 2] if secret_idx - 2 < len(extras) else ""
                if not body:
                    continue
                self._render_extra_secret_row(str(row.get("label") or ""), body)
                continue
            if kind == "endpoint" and self._is_llm_card:
                continue  # LLM view: model dropdown instead of raw endpoint editors
            if kind == "endpoint" and not val:
                continue
            if kind == "api" and not val:
                continue
            fr = ttk.Frame(self._endpoint_frame, style="PC.TFrame")
            fr.pack(fill="x", pady=2)
            label = "Endpoint" if kind == "endpoint" else "API"
            ttk.Label(fr, text=label, style="Muted.TLabel", width=9).pack(side="left")
            shown = val if kind == "api" else val
            ent = ttk.Entry(fr, width=28, style="PC.TEntry")
            ent.insert(0, shown)
            ent.configure(state="readonly")
            ent.pack(side="left", fill="x", expand=True, padx=(4, 4))

            def copy_full(text: str = val) -> None:
                if not text:
                    return
                try:
                    self.clipboard_clear()
                    self.clipboard_append(text)
                    self._status.configure(text="Copied")
                except tk.TclError:
                    pass

            def copy_seg(text: str = val) -> None:
                seg = extract_query_secret(text) or text
                if not seg:
                    return
                try:
                    self.clipboard_clear()
                    self.clipboard_append(seg)
                    self._status.configure(text="Copied key segment")
                except tk.TclError:
                    pass

            seg = extract_query_secret(val) if kind == "endpoint" else None
            if seg:
                seg_lbl = ttk.Label(
                    fr, text=seg, style="Muted.TLabel", cursor="hand2"
                )
                seg_lbl.pack(side="left", padx=(0, 4))
                seg_lbl.bind("<Button-1>", lambda _e, t=val: copy_seg(t))
            ttk.Button(fr, text="📋", style="PC.TButton", width=3, command=copy_full).pack(
                side="left"
            )

    def _render_extra_secret_row(self, label: str, body: str) -> None:
        """Secret rows 2..N: masked, copy-only (bodies live in CredMan)."""
        fr = ttk.Frame(self._endpoint_frame, style="PC.TFrame")
        fr.pack(fill="x", pady=2)
        ttk.Label(fr, text="Secret", style="Muted.TLabel", width=9).pack(side="left")
        if label:
            ttk.Label(fr, text=label, style="Muted.TLabel").pack(side="left", padx=(0, 4))
        ent = ttk.Entry(fr, width=28, style="PC.TEntry")
        ent.insert(0, "•" * min(24, max(8, len(body))))
        ent.configure(state="readonly")
        ent.pack(side="left", fill="x", expand=True, padx=(4, 4))

        def copy_body(text: str = body) -> None:
            self._bump()
            try:
                self.clipboard_clear()
                self.clipboard_append(text)
                self._status.configure(text="Copied secret")
            except tk.TclError:
                pass

        ttk.Button(fr, text="📋", style="PC.TButton", width=3, command=copy_body).pack(
            side="left"
        )

    def _refresh_models(self) -> None:
        if not self._is_llm_card:
            return
        sid = self._sid
        endpoint = str(self._secret.get("endpoint") or "")
        for row in self._secret.get("fields") or []:
            if isinstance(row, dict) and row.get("kind") == "endpoint" and row.get("value"):
                endpoint = str(row["value"])
                break

        def work() -> None:
            code, data = http_json("POST", f"/v1/secrets/{sid}/reveal")
            key = str((data or {}).get("value") or "") if code == 200 else ""
            models: list[str] = []
            if key and endpoint:
                try:
                    from vault.rotator.index_store import default_fetch_models

                    models = list(default_fetch_models(endpoint, key) or [])
                except Exception:
                    models = []

            def done() -> None:
                cur = (self._model_var.get() or "").strip()
                values = list(dict.fromkeys(([cur] if cur else []) + models))
                if self._model_dd is not None and hasattr(self._model_dd, "configure"):
                    try:
                        self._model_dd.configure(values=values)
                    except Exception:
                        pass
                if values and not cur:
                    self._model_var.set(values[0])
                self._status.configure(
                    text=f"{len(models)} models" if models else "No models listed"
                )
                self._persist_model()

            self.after(0, done)

        threading.Thread(target=work, daemon=True).start()

    def _persist_model(self) -> None:
        model = (self._model_var.get() or "").strip()
        if not model or not self._sid:
            return

        def work() -> None:
            http_json("PATCH", f"/v1/secrets/{self._sid}", {"model": model})

        threading.Thread(target=work, daemon=True).start()

    def _bump(self) -> None:
        if callable(self._on_activity):
            try:
                self._on_activity()
            except Exception:
                pass

    def _load_value(self) -> None:
        sid = self._sid

        def work() -> None:
            code, data = http_json("POST", f"/v1/secrets/{sid}/reveal")

            def done() -> None:
                if code != 200 or not data.get("value"):
                    self._status.configure(text="Could not reveal")
                    return
                self._plain = str(data["value"])
                paired = data.get("secret")
                self._secret_plain = str(paired) if paired else None
                extras = data.get("extra_secrets")
                self._extra_secret_plain = (
                    [str(v or "") for v in extras] if isinstance(extras, list) else []
                )
                if any(self._extra_secret_plain):
                    self._render_field_rows()
                self._apply_mask()
                self._apply_secret_mask()
                try:
                    from vault.providers.openrouter_keys import is_openrouter_secret

                    if is_openrouter_secret(
                        key_name=str(self._secret.get("key_name") or ""),
                        value=self._plain or "",
                        endpoint=str(self._secret.get("endpoint") or ""),
                    ):
                        self._rotate_btn.pack(side="left")
                except Exception:
                    pass
                self._bump()

            self.after(0, done)

        threading.Thread(target=work, daemon=True).start()

    def _apply_mask(self) -> None:
        plain = self._plain or ""
        if self._shown:
            self._value_entry.configure(show="")
            self._value_var.set(plain)
            self._show_btn.configure(text="Hide")
        else:
            self._value_entry.configure(show="•")
            self._value_var.set("•" * min(24, max(8, len(plain))))
            self._show_btn.configure(text="Show")

    def _apply_secret_mask(self) -> None:
        plain = self._secret_plain
        if not plain:
            self._secret_entry.configure(show="")
            self._secret_var.set("(none)")
            self._secret_show_btn.configure(state="disabled")
            self._secret_copy_btn.configure(state="disabled")
            return
        self._secret_show_btn.configure(state="normal")
        self._secret_copy_btn.configure(state="normal")
        if self._secret_shown:
            self._secret_entry.configure(show="")
            self._secret_var.set(plain)
            self._secret_show_btn.configure(text="Hide secret")
        else:
            self._secret_entry.configure(show="•")
            self._secret_var.set("•" * min(24, max(8, len(plain))))
            self._secret_show_btn.configure(text="Show secret")

    def _toggle_show(self) -> None:
        if self._plain is None:
            return
        self._shown = not self._shown
        self._apply_mask()
        self._bump()

    def _toggle_secret_show(self) -> None:
        if not self._secret_plain:
            return
        self._secret_shown = not self._secret_shown
        self._apply_secret_mask()
        self._bump()

    def _copy_secret(self) -> None:
        self._bump()
        if not self._secret_plain:
            self._status.configure(text="No paired secret")
            return
        self.clipboard_clear()
        self.clipboard_append(self._secret_plain)
        self._status.configure(text="Copied secret")

    def _copy(self) -> None:
        self._bump()
        if self._plain:
            self.clipboard_clear()
            self.clipboard_append(self._plain)
            name = self._secret.get("key_name") or "key"
            self._status.configure(text=f"Copied {name}")
            return
        sid = self._sid

        def work() -> None:
            code, data = http_json("POST", f"/v1/secrets/{sid}/reveal")

            def done() -> None:
                if code != 200 or not data.get("value"):
                    messagebox.showerror("Vault", "Could not reveal secret.", parent=self)
                    return
                self._plain = str(data["value"])
                self.clipboard_clear()
                self.clipboard_append(self._plain)
                self._status.configure(text=f"Copied {self._secret.get('key_name')}")
                self._apply_mask()

            self.after(0, done)

        threading.Thread(target=work, daemon=True).start()

    def _edit(self) -> None:
        self._bump()
        edit = getattr(self.master, "edit_secret", None)
        self.destroy()
        if callable(edit):
            self.master.after(40, edit)

    def _rotate(self) -> None:
        self._bump()
        if not ask_yes_no(
            self,
            "Vault",
            "Create a new OpenRouter key, update Vault, and revoke the old one when possible?",
            colors=PC,
        ):
            return
        sid = self._sid
        self._status.configure(text="Rotating…")
        self._rotate_btn.configure(state="disabled")

        def work() -> None:
            code, data = http_json("POST", f"/v1/secrets/{sid}/rotate")

            def done() -> None:
                self._rotate_btn.configure(state="normal")
                if code != 200 or not data.get("ok"):
                    err = data.get("hint") or data.get("error") or data
                    messagebox.showerror("Vault", f"Rotate failed:\n{err}", parent=self)
                    self._status.configure(text="Rotate failed")
                    return
                revoked = data.get("revoked_old")
                note = data.get("revoke_note")
                msg = "Rotated"
                if revoked:
                    msg += " · old key revoked"
                elif note:
                    msg += f" · old key not revoked ({note})"
                self._status.configure(text=msg)
                # Refresh body from reveal
                self._plain = None
                self._shown = False
                self._load_value()
                if callable(self._on_changed):
                    try:
                        self._on_changed()
                    except Exception:
                        pass

            self.after(0, done)

        threading.Thread(target=work, daemon=True).start()


class VaultTrayApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("PowerCore Vault")
        self.configure(bg=PC["bg"])
        self.geometry(f"{_MIN_W}x{_MIN_H}")
        self.minsize(_MIN_W, _MIN_H)
        self._secrets: list[dict[str, Any]] = []
        self._active_tab = "secrets"
        self._tab_btns: dict[str, tk.Label] = {}
        self._settings_win: SettingsModal | None = None
        self._secrets_unlocked = False
        self._secrets_last_activity = 0.0
        self._always_on_top = False
        self._glass_mode = False
        self._close_to_tray = True
        self._chrome_modal_depth = 0
        self._apply_chrome()
        self._set_icon()
        self.after(80, lambda: apply_dark_titlebar(self))

        # Accent hairline
        tk.Frame(self, bg=PC["accent"], height=2).pack(fill="x")

        # Footer first — always reserved; flip control lives lower-right (Reason rack).
        footer_rule = tk.Frame(self, bg=PC["overlay"], height=1)
        footer_rule.pack(side="bottom", fill="x")
        btns = ttk.Frame(self, style="PC.TFrame")
        btns.pack(side="bottom", fill="x", padx=14, pady=10)
        self._footer_front = ttk.Frame(btns, style="PC.TFrame")
        self._footer_front.pack(side="left", fill="x", expand=True)
        ttk.Button(
            self._footer_front, text="Refresh", style="PC.TButton", command=self.refresh
        ).pack(side="left", padx=(0, 4))
        PowerCoreChromeButton(
            self._footer_front,
            text="Capture clipboard",
            accent=True,
            command=self.capture_clipboard,
            colors=PC,
        ).pack(side="left", padx=4)
        self._daemon_online = False
        self._daemon_btn = ttk.Button(
            self._footer_front,
            text="Start service",
            style="PC.TButton",
            command=self._daemon_btn_click,
        )
        self._daemon_btn.pack(side="left", padx=4)
        self._footer = btns

        # Front shell (Vault).
        self._front = tk.Frame(self, bg=PC["bg"], highlightthickness=0, bd=0)
        self._front.pack(side="top", fill="both", expand=True)

        head = ttk.Frame(self._front, style="PC.TFrame")
        head.pack(side="top", fill="x", padx=14, pady=(12, 6))

        title_row = tk.Frame(head, bg=PC["bg"])
        title_row.pack(fill="x")
        if (BRAND / "vault-256.png").is_file() or (BRAND / "icon-32.png").is_file():
            try:
                from PIL import Image, ImageTk

                src = BRAND / "vault-256.png"
                if not src.is_file():
                    src = BRAND / "icon-32.png"
                img = Image.open(src).convert("RGBA").resize((28, 28), Image.Resampling.LANCZOS)
                self._title_photo = ImageTk.PhotoImage(img)
                tk.Label(title_row, image=self._title_photo, bg=PC["bg"]).pack(side="left", padx=(0, 8))
            except Exception:
                pass
        ttk.Label(title_row, text="PowerCore Vault", style="Title.TLabel").pack(side="left")

        self.gear_btn = tk.Label(
            title_row,
            text="⚙",
            bg=PC["bg"],
            fg=PC["muted"],
            font=("Segoe UI Symbol", 14),
            cursor="hand2",
            padx=8,
            pady=2,
        )
        self.gear_btn.pack(side="right")
        self.gear_btn.bind("<Button-1>", lambda _e: self.open_settings())
        self.gear_btn.bind("<Enter>", lambda _e: self.gear_btn.configure(fg=PC["accent"]))
        self.gear_btn.bind("<Leave>", lambda _e: self.gear_btn.configure(fg=PC["muted"]))
        bind_chrome_tooltip(self.gear_btn, "Settings", colors=PC)

        self.pin_btn = tk.Label(
            title_row,
            text="📌",
            bg=PC["bg"],
            fg=PC["muted"],
            font=("Segoe UI Emoji", 12),
            cursor="hand2",
            padx=6,
            pady=2,
        )
        self.pin_btn.pack(side="right")
        self.pin_btn.bind("<Button-1>", lambda _e: self.toggle_pin())
        self.pin_btn.bind("<Enter>", lambda _e: self.pin_btn.configure(fg=PC["accent"]))
        self.pin_btn.bind(
            "<Leave>",
            lambda _e: self.pin_btn.configure(
                fg=PC["accent"] if self._always_on_top else PC["muted"]
            ),
        )
        bind_chrome_tooltip(self.pin_btn, "Pin", colors=PC)

        badge = tk.Label(
            head,
            text="SUITE",
            bg="#1f1830",
            fg=PC["violet"],
            font=ui_font(8, "bold"),
            padx=6,
            pady=1,
        )
        badge.pack(anchor="w", pady=(6, 0))
        self.status = ttk.Label(head, text="Checking Vault service…", style="Muted.TLabel")
        self.status.pack(anchor="w", pady=(6, 0))

        # Flat tab strip — no ttk.Notebook client border (that was the white frame).
        tab_bar = tk.Frame(self._front, bg=PC["bg"], highlightthickness=0, bd=0)
        tab_bar.pack(side="top", fill="x", padx=14, pady=(10, 0))
        for key, label in (
            ("secrets", "Secrets"),
            ("ask", "Vincent"),
            ("products", "Products"),
        ):
            btn = tk.Label(
                tab_bar,
                text=label,
                bg=PC["bg"],
                fg=PC["muted"],
                font=ui_font(9, "bold"),
                padx=12,
                pady=6,
                cursor="hand2",
            )
            btn.pack(side="left")
            btn.bind("<Button-1>", lambda _e, k=key: self._select_tab(k))
            self._tab_btns[key] = btn
        self._tab_underline = tk.Frame(self._front, bg=PC["overlay"], height=1, highlightthickness=0, bd=0)
        self._tab_underline.pack(side="top", fill="x", padx=14)

        self.content = tk.Frame(self._front, bg=PC["bg"], highlightthickness=0, bd=0)
        self.content.pack(side="top", fill="both", expand=True, padx=14, pady=(6, 4))

        # --- Secrets pane ---
        self.secrets_tab = ttk.Frame(self.content, style="PC.TFrame")

        # Actions reserved at bottom of secrets pane
        sec_actions = ttk.Frame(self.secrets_tab, style="PC.TFrame")
        sec_actions.pack(side="bottom", fill="x", padx=4, pady=(4, 2))
        self._secrets_actions = sec_actions
        ttk.Button(sec_actions, text="View", style="PC.TButton", command=self.view_secret).pack(
            side="left", padx=(0, 4)
        )
        ttk.Button(sec_actions, text="Copy", style="PC.TButton", command=self.copy_secret).pack(
            side="left", padx=(0, 4)
        )
        ttk.Button(sec_actions, text="Edit", style="PC.TButton", command=self.edit_secret).pack(
            side="left", padx=4
        )
        ttk.Button(sec_actions, text="Test", style="PC.TButton", command=self.test_secret).pack(
            side="left", padx=4
        )
        ttk.Button(sec_actions, text="Delete", style="PC.TButton", command=self.delete_secret).pack(
            side="left", padx=4
        )

        sec_head = tk.Frame(self.secrets_tab, bg=PC["bg"])
        sec_head.pack(side="top", fill="x", padx=4, pady=(4, 2))
        self._secrets_head = sec_head
        ttk.Label(sec_head, text="Secrets", style="Section.TLabel").pack(side="left")
        ttk.Button(sec_head, text="+ Add key", style="Accent.TButton", command=self.add_secret).pack(
            side="right"
        )
        ttk.Button(
            sec_head, text="Import .env", style="PC.TButton", command=self.import_env_file
        ).pack(side="right", padx=(0, 6))

        vault_row = ttk.Frame(self.secrets_tab, style="PC.TFrame")
        vault_row.pack(side="top", fill="x", padx=4, pady=(2, 2))
        self._secrets_vault_row = vault_row
        ttk.Label(vault_row, text="Vault", style="Muted.TLabel").pack(side="left", padx=(0, 6))
        ttk.Button(vault_row, text="◀", style="PC.TButton", width=3, command=self._vault_prev).pack(
            side="left"
        )
        self._vault_names: list[str] = ["All"]
        self.vault_filter_var = tk.StringVar(value="All")
        self.vault_combo = ttk.Combobox(
            vault_row,
            textvariable=self.vault_filter_var,
            values=self._vault_names,
            state="readonly",
            width=18,
        )
        self.vault_combo.pack(side="left", padx=4)
        self.vault_combo.bind(
            "<<ComboboxSelected>>",
            lambda _e: (self._update_vault_kind_label(), self._repaint_secrets()),
        )
        ttk.Button(vault_row, text="▶", style="PC.TButton", width=3, command=self._vault_next).pack(
            side="left"
        )
        ttk.Button(
            vault_row, text="+ New vault", style="PC.TButton", command=self.create_vault_dialog
        ).pack(side="left", padx=(8, 0))
        self.vault_kind_var = tk.StringVar(value="")
        ttk.Label(vault_row, textvariable=self.vault_kind_var, style="Muted.TLabel").pack(
            side="left", padx=(8, 0)
        )

        search_row = ttk.Frame(self.secrets_tab, style="PC.TFrame")
        search_row.pack(side="top", fill="x", padx=4, pady=(2, 4))
        self._secrets_search_row = search_row
        ttk.Label(search_row, text="Search", style="Muted.TLabel").pack(side="left", padx=(0, 6))
        self.secrets_search_var = tk.StringVar(value="")
        from tray.clearable_entry import wrap_clearable_entry

        search_fr, _search_ent, _ = wrap_clearable_entry(
            search_row, self.secrets_search_var, colors=PC, width=28
        )
        search_fr.pack(side="left", fill="x", expand=True)
        self.secrets_search_var.trace_add("write", lambda *_: self._repaint_secrets())

        list_wrap = tk.Frame(self.secrets_tab, bg=PC["bg"], highlightthickness=0, bd=0)
        list_wrap.pack(fill="both", expand=True, padx=4, pady=2)
        list_panel = PowerCoreChromePanel(list_wrap, colors=PC, height=PANEL_H_LIST)
        list_panel.pack(fill="both", expand=True)
        list_panel.set_expanded(True)

        from tray.powercore_chrome import configure_tree_columns

        cols = ("key", "vault", "note", "used")
        self._secrets_col_widths = (140, 72, 120, 110)
        self.tree = ttk.Treeview(
            list_panel.body,
            columns=cols,
            show="headings",
            selectmode="browse",
            style="PC.Treeview",
            height=10,
        )
        configure_tree_columns(
            self.tree,
            (
                ("key", "Key", self._secrets_col_widths[0]),
                ("vault", "Vault", self._secrets_col_widths[1]),
                ("note", "Notes", self._secrets_col_widths[2]),
                ("used", "Last used", self._secrets_col_widths[3]),
            ),
        )
        self.tree.column("key", stretch=True)
        self.tree.column("note", stretch=True)
        scroll = pack_reserved_vertical_scrollbar(
            list_panel.body, command=self.tree.yview, colors=PC
        )
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.bind("<<TreeviewSelect>>", lambda _e: self._bump_secrets_activity())
        self.tree.bind("<Double-1>", lambda _e: self.view_secret())
        from tray.tree_cell_bind import bind_tree_cell_ellipsis

        self._secrets_cell_bind = bind_tree_cell_ellipsis(
            self.tree,
            cols,
            colors=PC,
            tip_labels=("Key", "Vault", "Notes", "Last used"),
        )

        self._secrets_lock = tk.Frame(self.secrets_tab, bg=PC["bg"], highlightthickness=0)
        self._secrets_unlock_var = tk.StringVar()
        tk.Label(
            self._secrets_lock,
            text="Secrets are locked",
            bg=PC["bg"],
            fg=PC["fg"],
            font=ui_font(11, "bold"),
            anchor="w",
        ).pack(anchor="w", padx=8, pady=(12, 4))
        tk.Label(
            self._secrets_lock,
            text="Enter your local passcode to view and manage secrets.",
            bg=PC["bg"],
            fg=PC["muted"],
            font=ui_font(8),
            anchor="w",
            wraplength=400,
        ).pack(anchor="w", padx=8, pady=(0, 8))
        unlock_entry = ttk.Entry(
            self._secrets_lock,
            textvariable=self._secrets_unlock_var,
            show="•",
            style="PC.TEntry",
            width=28,
        )
        unlock_entry.pack(anchor="w", padx=8, pady=4)
        unlock_entry.bind("<Return>", lambda _e: self._unlock_secrets())
        self._secrets_unlock_entry = unlock_entry
        self._secrets_lock_status = tk.Label(
            self._secrets_lock,
            text="",
            bg=PC["bg"],
            fg=PC["muted"],
            font=ui_font(8),
            anchor="w",
        )
        self._secrets_lock_status.pack(anchor="w", padx=8, pady=4)
        tk.Button(
            self._secrets_lock,
            text="Unlock",
            command=self._unlock_secrets,
            bg=PC["overlay"],
            fg=PC["accent"],
            activebackground=PC["chrome_strong"],
            activeforeground=PC["accent"],
            relief="flat",
            borderwidth=0,
            font=ui_font(8, "bold"),
            padx=12,
            pady=4,
            cursor="hand2",
        ).pack(anchor="w", padx=8, pady=(4, 12))
        self._secrets_list_wrap = list_wrap

        # --- Vincent / Products panes ---
        from tray.products_pane import ProductsPane

        self.quick_ask_pane = QuickAskPane(
            self.content,
            http_json=http_json,
            http_ndjson=iter_http_ndjson,
            colors=PC,
        )
        self.products_pane = ProductsPane(
            self.content,
            colors=PC,
            http_json=http_json,
            on_open_product=self.open_product,
            on_promo=self._open_product_promo,
        )

        self._select_tab("secrets")
        self.after(200, self.refresh)
        self.after(300, self._lock_minsize)
        self.after(400, self._poll_focus_quick_ask)
        # Browser Hub pairing: a worker fetches pending requests; the tick only shows the prompt.
        import queue as _queue

        self._pair_q: _queue.Queue = _queue.Queue()
        self._pair_busy = False
        self._pair_prompting = False
        self._pair_decided: set[str] = set()
        self.after(1500, self._poll_pair_requests)
        self.after(5000, self._poll_secrets_auto_lock)
        self.after(8000, self._startup_update_check)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.bind("<FocusOut>", self._on_root_focus_out, add="+")
        self._install_combobox_glass_guard()
        self.after(50, self._apply_window_prefs_from_disk)

    def _startup_update_check(self) -> None:
        def work() -> None:
            try:
                from vault.updates import startup_notice

                notice = startup_notice()
            except Exception:  # noqa: BLE001 - offline or bad feed: stay quiet
                return
            if notice:
                try:
                    self.after(0, lambda: self._show_update_toast(notice))
                except (tk.TclError, RuntimeError):
                    pass

        threading.Thread(target=work, daemon=True).start()

    def _show_update_toast(self, notice: dict[str, str]) -> None:
        from tray.powercore_toast import show_toast

        show_toast(
            self,
            title=f"PowerCore {notice['version']} is out",
            body=(notice.get("message") or "Click to see what's new and download.")[:200],
            colors=PC,
            duration_ms=15000,
            on_click=lambda: webbrowser.open(notice["url"]),
        )

    def _poll_pair_requests(self) -> None:
        import queue

        try:
            while True:
                self._show_pair_prompt(self._pair_q.get_nowait())
        except queue.Empty:
            pass
        if not self._pair_busy and not self._pair_prompting:
            self._pair_busy = True

            def work() -> None:
                try:
                    code, body = http_json("GET", "/v1/bridge/pair/pending")
                except Exception:  # noqa: BLE001 - service down: try again next tick
                    code, body = 0, {}
                if code == 200 and isinstance(body, dict):
                    self._pair_q.put(list(body.get("pending") or []))
                self._pair_busy = False

            threading.Thread(target=work, daemon=True).start()
        try:
            self.after(2000, self._poll_pair_requests)
        except tk.TclError:
            pass

    def _show_pair_prompt(self, pending: list[dict[str, Any]]) -> None:
        req = next((p for p in pending if p.get("request_id") not in self._pair_decided), None)
        if req is None or self._pair_prompting:
            return
        self._pair_prompting = True
        try:
            self.deiconify()
            self.lift()
            allow = ask_yes_no(
                self,
                "Connect Browser Hub?",
                f"{req.get('client') or 'A browser'} wants to use this Vault "
                "(keys, models and Vincent).\n\n"
                f"Code shown in the browser: {req.get('code')}\n\n"
                "Allow only if you just clicked Connect in Browser Hub and the codes match.",
                colors=PC,
                yes_label="Allow",
                no_label="Deny",
            )
        finally:
            self._pair_prompting = False
        rid = str(req.get("request_id"))
        self._pair_decided.add(rid)
        threading.Thread(
            target=lambda: http_json("POST", "/v1/bridge/pair/decide", {"request_id": rid, "allow": bool(allow)}),
            daemon=True,
        ).start()
        self.status.configure(text="Browser Hub connected" if allow else "Browser Hub connection denied")

    def _on_close(self) -> None:
        from vault.launch_prefs import close_to_tray_enabled, load_launch_prefs

        self._close_to_tray = bool(load_launch_prefs().get("close_to_tray", True))
        if self._close_to_tray or close_to_tray_enabled():
            self.withdraw()
            return
        self.destroy()

    def _apply_window_prefs_from_disk(self, prefs: dict[str, Any] | None = None) -> None:
        from vault.launch_prefs import load_launch_prefs

        data = prefs if isinstance(prefs, dict) else load_launch_prefs()
        self._always_on_top = bool(data.get("always_on_top", False))
        self._glass_mode = bool(data.get("glass_mode", False))
        self._close_to_tray = bool(data.get("close_to_tray", True))
        try:
            self.attributes("-topmost", bool(self._always_on_top))
        except Exception:
            pass
        try:
            self.pin_btn.configure(fg=PC["accent"] if self._always_on_top else PC["muted"])
        except Exception:
            pass
        if data.get("launch_visible") is False and not getattr(self, "_launch_visibility_applied", False):
            self._launch_visibility_applied = True
            try:
                self.withdraw()
            except Exception:
                pass

    def toggle_pin(self) -> None:
        from vault.launch_prefs import load_launch_prefs, save_launch_prefs

        nxt = not self._always_on_top
        saved = save_launch_prefs({**load_launch_prefs(), "always_on_top": nxt})
        self._apply_window_prefs_from_disk(saved)

    def begin_chrome_modal(self) -> None:
        """Hold glass hide while a dark confirm/dialog is open."""
        self._chrome_modal_depth = int(getattr(self, "_chrome_modal_depth", 0)) + 1

    def end_chrome_modal(self) -> None:
        self._chrome_modal_depth = max(0, int(getattr(self, "_chrome_modal_depth", 0)) - 1)

    def _on_root_focus_out(self, event: Any = None) -> None:
        # Debounce: child→child hops settle; glass only hides when nothing in-app is focused.
        self.after(180, self._maybe_glass_hide)

    def _install_combobox_glass_guard(self) -> None:
        """Windows ttk.Combobox popdowns steal focus and used to glass-hide the Vault."""
        if getattr(self, "_combo_glass_guard_installed", False):
            return
        self._combo_glass_guard_installed = True
        self._combo_guard_active = False
        self.bind_class("TCombobox", "<ButtonPress-1>", self._combo_glass_guard, add="+")
        self.bind_class("TCombobox", "<KeyPress-Down>", self._combo_glass_guard, add="+")
        self.bind_class("TCombobox", "<KeyPress-space>", self._combo_glass_guard, add="+")
        self.bind_class("TCombobox", "<<ComboboxSelected>>", self._combo_glass_unguard_later, add="+")
        self.bind_class("TCombobox", "<FocusOut>", self._combo_glass_unguard_later, add="+")
        self.bind_class("TCombobox", "<Escape>", self._combo_glass_unguard_later, add="+")

    def _combo_glass_guard(self, _event: Any = None) -> None:
        if getattr(self, "_combo_guard_active", False):
            return
        self._combo_guard_active = True
        self.begin_chrome_modal()

    def _combo_glass_unguard_later(self, _event: Any = None) -> None:
        # Popdown close is async on Windows — delay before releasing the guard.
        self.after(300, self._combo_glass_unguard)

    def _combo_glass_unguard(self) -> None:
        if not getattr(self, "_combo_guard_active", False):
            return
        self._combo_guard_active = False
        self.end_chrome_modal()

    @staticmethod
    def _glass_exempt_toplevel(win: tk.Misc | None) -> bool:
        """Screen tools strip stays up while Vault glass-hides."""
        if win is None:
            return False
        try:
            top = win.winfo_toplevel()
        except Exception:
            top = win
        return bool(getattr(top, "powercore_glass_exempt", False))

    def _maybe_glass_hide(self) -> None:
        if self._always_on_top or not self._glass_mode:
            return
        if int(getattr(self, "_chrome_modal_depth", 0)) > 0:
            return
        if getattr(self, "_combo_guard_active", False):
            return
        try:
            if self._settings_win is not None and self._settings_win.winfo_exists():
                return
        except Exception:
            pass
        # Modal chrome dialog (grab) — keep Vault visible even if focus looks empty.
        try:
            if self.grab_current() is not None:
                return
        except Exception:
            pass
        try:
            focused = self.focus_get()
            # Focus on Screen tools counts as "away from Vault".
            if focused is not None and not self._glass_exempt_toplevel(focused):
                return
        except Exception:
            pass
        # Combobox / menu popdowns often leave focus_get() empty but Tk still owns focus.
        try:
            abs_focus = str(self.tk.call("focus") or "")
            if abs_focus:
                try:
                    w = self.nametowidget(abs_focus)
                except Exception:
                    w = None
                if w is not None and not self._glass_exempt_toplevel(w):
                    return
                if w is None:
                    # Unknown focus path (native popdown) — keep Vault up.
                    return
        except Exception:
            pass
        # Another toplevel under this app (promo / dialog) still open?
        # Screen tools toolbar is exempt so glass can hide Vault while the strip stays.
        try:
            for child in self.winfo_children():
                if isinstance(child, tk.Toplevel) and child.winfo_exists():
                    if self._glass_exempt_toplevel(child):
                        continue
                    try:
                        if str(child.state()) != "withdrawn":
                            return
                    except Exception:
                        return
        except Exception:
            pass
        try:
            self.withdraw()
        except Exception:
            pass

    def _open_product_promo(self, row: dict[str, Any]) -> None:
        ProductPromoModal(
            self,
            product=row,
            on_shelf_refresh=self.products_pane.refresh,
            on_open_product=self.open_product,
        )


    def _lock_minsize(self) -> None:
        """Keep window from shrinking below the widest button chrome."""
        try:
            self.update_idletasks()
            need_w = max(_MIN_W, self._footer.winfo_reqwidth() + 40)
            need_h = max(_MIN_H, 560)
            self.minsize(need_w, need_h)
            cur_w = self.winfo_width()
            cur_h = self.winfo_height()
            if cur_w < need_w or cur_h < need_h:
                self.geometry(f"{max(cur_w, need_w)}x{max(cur_h, need_h)}")
        except Exception:
            self.minsize(_MIN_W, _MIN_H)

    def _select_tab(self, key: str) -> None:
        if key == "quick_ask":
            key = "ask"
        if key not in ("secrets", "ask", "products"):
            key = "secrets"
        self._active_tab = key
        for k, btn in self._tab_btns.items():
            if k == key:
                btn.configure(fg=PC["accent"])
            else:
                btn.configure(fg=PC["muted"])
        for pane in (
            self.secrets_tab,
            self.quick_ask_pane,
            self.products_pane,
        ):
            pane.pack_forget()
        if key == "secrets":
            self.secrets_tab.pack(fill="both", expand=True)
        elif key == "ask":
            self.quick_ask_pane.pack(fill="both", expand=True)
            self.quick_ask_pane.on_tab_selected()
        else:
            self.products_pane.pack(fill="both", expand=True)
            self.products_pane.on_tab_selected()


    def open_settings(self, *, page: str | None = None) -> None:
        if self._settings_win is not None:
            try:
                if self._settings_win.winfo_exists():
                    self._settings_win.lift()
                    self._settings_win.focus_force()
                    if page:
                        self._settings_win._select_settings_page(page)
                    return
            except Exception:
                pass
        self._settings_win = SettingsModal(
            self,
            http_json=http_json,
            on_saved=self.quick_ask_pane.apply_prefs_snapshot,
            on_open_product=self.open_product,
            on_passcode_changed=self._on_passcode_changed,
            on_window_prefs_changed=self._apply_window_prefs_from_disk,
            initial_page=page,
        )

        win = self._settings_win

        def _clear(event=None) -> None:
            # <Destroy> on a Toplevel also fires for every child widget destroyed inside it (lists are rebuilt
            # all the time). Forgetting the window on those opened a SECOND settings window on the next gear
            # click; closing the top one then revealed a half-built one underneath.
            if event is not None and event.widget is not win:
                return
            if self._settings_win is win:
                self._settings_win = None

        win.bind("<Destroy>", _clear, add="+")

    def _poll_focus_quick_ask(self) -> None:
        try:
            from vault.ui_focus import (
                consume_capture_clipboard_flag,
                consume_focus_quick_ask_flag,
                consume_show_vault_flag,
            )

            tab = consume_show_vault_flag()
            if tab is not None:
                self._raise_vault_window()
                if tab:
                    self._select_tab(tab)
            if consume_focus_quick_ask_flag():
                self._focus_quick_ask()
            if consume_capture_clipboard_flag():
                self._raise_vault_window()
                self._select_tab("secrets")
                # Defer so raise/tab settle before modal grab.
                self.after(80, self.capture_clipboard)
        except Exception:
            pass
        try:
            # 250ms so tray clicks feel snappy when Vault is minimized.
            self.after(250, self._poll_focus_quick_ask)
        except tk.TclError:
            pass

    def _raise_vault_window(self) -> None:
        raise_toplevel(self, keep_topmost=bool(self._always_on_top))
        try:
            self.attributes("-topmost", bool(self._always_on_top))
        except Exception:
            pass


    def _focus_quick_ask(self) -> None:
        self._raise_vault_window()
        self._select_tab("ask")
        try:
            self.quick_ask_pane.focus_composer()
        except Exception:
            pass

    def _set_icon(self) -> None:
        # Brand favicon first; vault/hub ICOs are the same solid mark.
        apply_tk_window_icon(
            self,
            BRAND,
            names=("favicon.ico", "vault.ico", "hub.ico"),
        )

    def _apply_chrome(self) -> None:
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure("PC.TFrame", background=PC["bg"])
        style.configure(
            "Title.TLabel",
            background=PC["bg"],
            foreground=PC["fg"],
            font=ui_font(14, "bold"),
        )
        style.configure(
            "Section.TLabel",
            background=PC["bg"],
            foreground=PC["muted"],
            font=ui_font(9, "bold"),
        )
        style.configure(
            "Muted.TLabel",
            background=PC["bg"],
            foreground=PC["muted"],
            font=ui_font(9),
        )
        style.configure(
            "PC.TLabel",
            background=PC["bg"],
            foreground=PC["fg"],
            font=ui_font(9),
        )
        configure_pc_ttk_fields(style, colors=PC)
        style.configure(
            "PC.TButton",
            background=PC["elevated"],
            foreground=PC["fg"],
            bordercolor=PC["elevated"],
            lightcolor=PC["elevated"],
            darkcolor=PC["elevated"],
            focuscolor=PC["overlay"],
            padding=(8, 4),
            font=ui_font(9),
            relief="flat",
            borderwidth=0,
        )
        style.map(
            "PC.TButton",
            background=[("active", PC["overlay"]), ("pressed", PC["chrome"])],
            foreground=[("active", PC["fg"])],
            bordercolor=[("active", PC["overlay"])],
            lightcolor=[("active", PC["overlay"])],
            darkcolor=[("active", PC["overlay"])],
        )
        style.configure(
            "Accent.TButton",
            background=PC["accent"],
            foreground=PC["bg"],
            bordercolor=PC["accent"],
            lightcolor=PC["accent"],
            darkcolor=PC["accent"],
            focuscolor=PC["accent"],
            padding=(8, 4),
            font=ui_font(9, "bold"),
            relief="flat",
            borderwidth=0,
        )
        style.map(
            "Accent.TButton",
            background=[("active", "#67e8f9")],
            foreground=[("active", PC["bg"])],
        )
        style.configure(
            "PC.Treeview",
            background=PC["elevated"],
            foreground=PC["fg"],
            fieldbackground=PC["elevated"],
            borderwidth=0,
            relief="flat",
            rowheight=26,
            font=mono_font(9),
        )
        style.configure(
            "PC.Treeview.Heading",
            background=PC["overlay"],
            foreground=PC["muted"],
            relief="flat",
            borderwidth=0,
            font=ui_font(8, "bold"),
        )
        style.map(
            "PC.Treeview",
            background=[("selected", PC["overlay"])],
            foreground=[("selected", PC["accent"])],
        )
        style.layout(
            "PC.Treeview",
            [("Treeview.treearea", {"sticky": "nswe"})],
        )
        # Prefer PowerCoreChromeCheck / PowerCoreChromeRadio. ttk fallbacks
        # still get dark + accent map so nothing ships as OS-white toggles.
        style.configure(
            "PC.TCheckbutton",
            background=PC["bg"],
            foreground=PC["muted"],
            focuscolor=PC["bg"],
            indicatorcolor=PC["elevated"],
            indicatorrelief="flat",
            font=ui_font(9),
        )
        style.map(
            "PC.TCheckbutton",
            background=[("active", PC["bg"])],
            foreground=[("selected", PC["fg"]), ("active", PC["fg"])],
            indicatorcolor=[
                ("selected", PC["accent"]),
                ("active", PC["chrome"]),
                ("!selected", PC["elevated"]),
            ],
        )
        style.configure(
            "PC.TRadiobutton",
            background=PC["bg"],
            foreground=PC["muted"],
            focuscolor=PC["bg"],
            indicatorcolor=PC["elevated"],
            indicatorrelief="flat",
            font=ui_font(9),
        )
        style.map(
            "PC.TRadiobutton",
            background=[("active", PC["bg"])],
            foreground=[("selected", PC["fg"]), ("active", PC["fg"])],
            indicatorcolor=[
                ("selected", PC["accent"]),
                ("active", PC["chrome"]),
                ("!selected", PC["elevated"]),
            ],
        )
        style.configure(
            "PC.Vertical.TScrollbar",
            background=PC["overlay"],
            troughcolor=PC["bg"],
            bordercolor=PC["bg"],
            arrowcolor=PC["muted"],
            relief="flat",
            borderwidth=0,
        )

    def _secrets_need_unlock(self) -> bool:
        from vault.passcode import is_enabled, secrets_need_unlock

        return secrets_need_unlock(enabled=is_enabled(), unlocked=self._secrets_unlocked)

    def _on_passcode_changed(self) -> None:
        from vault.passcode import is_enabled

        if is_enabled():
            self._secrets_unlocked = False
        self._repaint_secrets()

    def _bump_secrets_activity(self) -> None:
        self._secrets_last_activity = time.monotonic()

    def _poll_secrets_auto_lock(self) -> None:
        try:
            from vault.launch_prefs import load_launch_prefs
            from vault.passcode import is_enabled

            prefs = load_launch_prefs()
            if (
                prefs.get("secrets_auto_lock")
                and is_enabled()
                and self._secrets_unlocked
            ):
                mins = int(prefs.get("secrets_auto_lock_minutes") or 15)
                mins = max(1, min(120, mins))
                idle = time.monotonic() - float(self._secrets_last_activity or 0)
                if idle >= mins * 60:
                    self._secrets_unlocked = False
                    self._update_secrets_lock_ui()
                    self._repaint_secrets()
                    self.status.configure(
                        text=f"Secrets locked after {mins} min idle",
                        foreground=PC["muted"],
                    )
        except Exception:
            pass
        self.after(15_000, self._poll_secrets_auto_lock)

    def _unlock_secrets(self) -> None:
        from vault.passcode import verify_passcode

        if verify_passcode(self._secrets_unlock_var.get()):
            self._secrets_unlocked = True
            self._bump_secrets_activity()
            self._secrets_unlock_var.set("")
            self._secrets_lock_status.configure(text="")
            self._update_secrets_lock_ui()
            self._repaint_secrets()
            return
        self._secrets_lock_status.configure(text="Incorrect passcode")

    def _update_secrets_lock_ui(self) -> None:
        need = self._secrets_need_unlock()
        chrome = (
            self._secrets_head,
            self._secrets_vault_row,
            self._secrets_search_row,
            self._secrets_actions,
        )
        if need:
            for w in chrome:
                try:
                    w.pack_forget()
                except tk.TclError:
                    pass
            try:
                self._secrets_list_wrap.pack_forget()
            except tk.TclError:
                pass
            self._secrets_lock.pack(fill="both", expand=True, padx=4, pady=8)
            try:
                self._secrets_unlock_entry.focus_set()
            except tk.TclError:
                pass
        else:
            try:
                self._secrets_lock.pack_forget()
            except tk.TclError:
                pass
            self._secrets_actions.pack(side="bottom", fill="x", padx=4, pady=(4, 2))
            self._secrets_head.pack(side="top", fill="x", padx=4, pady=(4, 2))
            self._secrets_vault_row.pack(side="top", fill="x", padx=4, pady=(2, 2))
            self._secrets_search_row.pack(side="top", fill="x", padx=4, pady=(2, 4))
            self._secrets_list_wrap.pack(fill="both", expand=True, padx=4, pady=2)

    def _require_secrets_unlocked(self) -> bool:
        from vault.passcode import is_enabled, may_access_secret_bodies

        if may_access_secret_bodies(
            enabled=is_enabled(), unlocked=self._secrets_unlocked
        ):
            self._bump_secrets_activity()
            return True
        self.status.configure(text="Unlock Secrets first (passcode).")
        self.status.configure(foreground=PC["danger"])
        self._select_tab("secrets")
        return False

    def view_secret(self) -> None:
        if not self._require_secrets_unlocked():
            return
        sec = self._selected_secret()
        if not sec:
            messagebox.showinfo("Vault", "Select a secret first.")
            return
        SecretViewCard(
            self,
            secret=sec,
            on_activity=self._bump_secrets_activity,
            on_changed=self.refresh,
        )

    def _selected_secret(self) -> dict[str, Any] | None:
        sel = self.tree.selection()
        if not sel:
            return None
        sid = sel[0]
        for s in self._secrets:
            if s.get("id") == sid:
                return s
        return None

    def _active_vault_name(self) -> str | None:
        cur = (self.vault_filter_var.get() or "All").strip()
        if not cur or cur == "All":
            return None
        return cur

    def _active_vault_kind(self) -> str | None:
        name = self._active_vault_name()
        if not name:
            return None
        for v in getattr(self, "_vaults_meta", []) or []:
            if v.get("name") == name:
                k = (v.get("kind") or "general").strip()
                return k if k != "general" else None
        return None

    def _vault_prev(self) -> None:
        names = self._vault_names or ["All"]
        cur = self.vault_filter_var.get() or "All"
        try:
            i = names.index(cur)
        except ValueError:
            i = 0
        self.vault_filter_var.set(names[(i - 1) % len(names)])
        self._update_vault_kind_label()
        self._repaint_secrets()

    def _vault_next(self) -> None:
        names = self._vault_names or ["All"]
        cur = self.vault_filter_var.get() or "All"
        try:
            i = names.index(cur)
        except ValueError:
            i = 0
        self.vault_filter_var.set(names[(i + 1) % len(names)])
        self._update_vault_kind_label()
        self._repaint_secrets()

    def _update_vault_kind_label(self) -> None:
        name = self._active_vault_name()
        if not name:
            self.vault_kind_var.set("")
            return
        for v in getattr(self, "_vaults_meta", []) or []:
            if v.get("name") == name:
                kind = v.get("kind") or "general"
                n = v.get("secret_count", 0)
                self.vault_kind_var.set(f"{kind} · {n} keys")
                return
        self.vault_kind_var.set("")

    def _apply_vaults(self, code: int, data: dict) -> None:
        if code != 200:
            return
        vaults = list((data or {}).get("vaults") or [])
        self._vaults_meta = vaults
        names = ["All"] + [str(v.get("name")) for v in vaults if v.get("name")]
        self._vault_names = names
        try:
            self.vault_combo.configure(values=names)
        except tk.TclError:
            pass
        cur = self.vault_filter_var.get() or "All"
        if cur not in names:
            self.vault_filter_var.set("All")
        self._update_vault_kind_label()

    def create_vault_dialog(self) -> None:
        if not self._require_secrets_unlocked():
            return
        dlg = tk.Toplevel(self)
        dlg.title("New vault")
        dlg.configure(bg=PC["bg"])
        dlg.transient(self)
        dlg.grab_set()
        apply_dark_titlebar(dlg)
        self.begin_chrome_modal()

        def _end_modal(_event: Any = None) -> None:
            if _event is not None and str(_event.widget) != str(dlg):
                return
            self.end_chrome_modal()

        dlg.bind("<Destroy>", _end_modal, add="+")

        ttk.Label(dlg, text="Name", style="Section.TLabel").grid(
            row=0, column=0, sticky="w", padx=14, pady=(14, 4)
        )
        name_var = tk.StringVar(value="")
        ttk.Entry(dlg, textvariable=name_var, width=28, style="PC.TEntry").grid(
            row=1, column=0, sticky="ew", padx=14
        )
        ttk.Label(dlg, text="Kind", style="Section.TLabel").grid(
            row=2, column=0, sticky="w", padx=14, pady=(10, 4)
        )
        kind_var = tk.StringVar(value="general")
        # Chrome radios — accent chromatic; avoid Combobox focus bugs in modals.
        from tray.powercore_chrome_widgets import PowerCoreChromeRadio

        kind_frame = ttk.Frame(dlg, style="PC.TFrame")
        kind_frame.grid(row=3, column=0, sticky="ew", padx=14)
        for label, value in (
            ("General", "general"),
            ("API keys", "api_keys"),
            ("Client IDs", "client_ids"),
            ("LLM", "llm"),
        ):
            PowerCoreChromeRadio(
                kind_frame, text=label, value=value, variable=kind_var, colors=PC
            ).pack(side="left", padx=(0, 10))
        ttk.Label(
            dlg,
            text="Kind filters .env imports (API keys vs client ids vs LLM hops).",
            style="Muted.TLabel",
        ).grid(row=4, column=0, sticky="w", padx=14, pady=(4, 8))

        def save() -> None:
            nm = (name_var.get() or "").strip()
            if not nm:
                messagebox.showerror("Vault", "Name is required.", parent=dlg)
                return

            def work() -> None:
                code, data = http_json(
                    "POST",
                    "/v1/vaults",
                    {"name": nm, "label": nm, "kind": kind_var.get() or "general"},
                )

                def done() -> None:
                    if code == 200 and data.get("ok"):
                        vname = (data.get("vault") or {}).get("name") or nm
                        self.vault_filter_var.set(vname)
                        self.status.configure(text=f"Vault created: {vname}", foreground=PC["ok"])
                        dlg.destroy()
                        self.refresh()
                        return
                    err = http_error_text(code, data, path="/v1/vaults")
                    if code == 404:
                        if messagebox.askyesno(
                            "Vault",
                            err + "\n\nRestart the Vault service now?",
                            parent=dlg,
                        ):
                            dlg.destroy()
                            self.reload_daemon()
                        return
                    messagebox.showerror("Vault", f"Could not create:\n{err}", parent=dlg)

                self.after(0, done)

            threading.Thread(target=work, daemon=True).start()

        btns = ttk.Frame(dlg, style="PC.TFrame")
        btns.grid(row=5, column=0, sticky="ew", padx=14, pady=(8, 14))
        ttk.Button(btns, text="Cancel", style="PC.TButton", command=dlg.destroy).pack(
            side="right", padx=4
        )
        ttk.Button(btns, text="Create", style="Accent.TButton", command=save).pack(side="right")

    def _repaint_secrets(self) -> None:
        self._update_secrets_lock_ui()
        self._update_vault_kind_label()
        for item in self.tree.get_children():
            self.tree.delete(item)
        if self._secrets_need_unlock():
            return
        vault = self._active_vault_name()
        rows = self._secrets
        if vault:
            rows = [s for s in rows if (s.get("project") or "default") == vault]
        visible = filter_secret_rows(rows, self.secrets_search_var.get())
        binder = getattr(self, "_secrets_cell_bind", None)
        if binder is not None:
            binder.clear()
        for s in visible:
            note = s.get("description") or s.get("endpoint") or ""
            iid = s.get("id")
            if not iid:
                continue
            used = (s.get("last_used_at") or "").strip()
            if used and "T" in used:
                used = used.replace("T", " ")[:16]
            key_label = str(s.get("key_name") or "")
            if (s.get("card_image") or "").strip():
                key_label = f"🖼 {key_label}" if key_label else "🖼"
            vals = (key_label, s.get("project"), note, used or "—")
            if binder is not None:
                binder.insert("", tk.END, iid=str(iid), values=vals)
            else:
                self.tree.insert("", tk.END, iid=str(iid), values=vals)

    def refresh(self) -> None:
        def work() -> None:
            code, health = http_json("GET", "/health")
            code2, ents = http_json("GET", "/v1/entitlements")
            code3, secrets = http_json("GET", "/v1/secrets")
            code4, vaults = http_json("GET", "/v1/vaults")
            self.after(
                0,
                lambda: self._apply(code, health, code2, ents, code3, secrets, code4, vaults),
            )

        threading.Thread(target=work, daemon=True).start()
        if self._active_tab == "ask":
            self.quick_ask_pane.reload()

    def _apply(
        self,
        code: int,
        health: dict,
        code2: int,
        ents: dict,
        code3: int,
        secrets: dict,
        code4: int = 0,
        vaults: dict | None = None,
    ) -> None:
        if code == 200:
            self.status.configure(text=f"Vault service ok · {health.get('home', '')}")
            self.status.configure(foreground=PC["ok"])
            self._set_daemon_btn_online(True)
        else:
            self.status.configure(
                text=f"Vault service offline — click Start service ({health.get('error', code)})"
            )
            self.status.configure(foreground=PC["danger"])
            self._set_daemon_btn_online(False)

        self._secrets = list((secrets.get("secrets") if code3 == 200 else None) or [])
        if code4 == 200 and vaults is not None:
            self._apply_vaults(code4, vaults)
        self._repaint_secrets()

    def open_product(self, product_id: str) -> None:
        pid = (product_id or "").strip()
        # In-tray products: jump to the matching tab instead of spawning JSON dialogs.
        local_tabs = {
            "vault": "secrets",
        }
        if pid in local_tabs:
            self._select_tab(local_tabs[pid])
            return

        def work() -> None:
            # Always launch on-disk first. Daemon may be down (WinError 10061) or stale.
            err = ""
            launched = False
            try:
                from vault.launch_product import launch_product

                launched = bool(launch_product(pid))
            except Exception as e:
                err = str(e)
                launched = False
            if not launched:
                code, data = http_json("POST", f"/v1/open/{product_id}")
                launched = bool(code == 200 and data.get("launched"))
                if not launched and isinstance(data, dict) and data.get("error"):
                    err = str(data.get("error") or err)
            ok = launched
            msg = (
                f"Could not open {pid}.\n\n"
                "Check that it is installed, or click Start service and try again."
                + (f"\n\n{err}" if err else "")
            )

            def done(success: bool = ok, text: str = msg) -> None:
                if success:
                    return
                messagebox.showinfo("Open", text)

            self.after(0, done)

        threading.Thread(target=work, daemon=True).start()


    def capture_clipboard(self) -> None:
        """Capture clipboard into Add API key (or snippet import)."""
        try:
            value = self.clipboard_get().strip()
        except Exception:
            messagebox.showerror("Vault", "Clipboard empty or unreadable.")
            return
        if not value:
            messagebox.showerror("Vault", "Clipboard empty.")
            return
        if not self._require_secrets_unlocked():
            return
        self._select_tab("secrets")
        try:
            from vault.snippet_parse import plan_clipboard_capture

            plan = plan_clipboard_capture(value)
        except Exception:
            plan = None
        if plan is None or plan.mode == "reject":
            messagebox.showerror("Vault", "Clipboard empty.")
            return
        if plan.mode == "snippet":
            # Curl / SDK / huge paste → snippet box + extract (never masked Entry).
            self.add_secret(initial_snippet=plan.snippet or "")
            return
        self.add_secret(initial_value=plan.token or "")

    def import_env_file(self) -> None:
        """Pick a .env file, preview keepers, import into Vault."""
        if not self._require_secrets_unlocked():
            return
        path = filedialog.askopenfilename(
            parent=self,
            title="Import .env into Vault",
            filetypes=[
                ("Env files", "*.env"),
                ("Env files", ".env*"),
                ("Text", "*.txt"),
                ("All files", "*.*"),
            ],
        )
        if not path:
            return
        try:
            content = Path(path).read_text(encoding="utf-8", errors="replace")
        except OSError as e:
            messagebox.showerror("Vault", f"Could not read file:\n{e}")
            return
        if not content.strip():
            messagebox.showerror("Vault", "File is empty.")
            return

        source_label = Path(path).name
        default_project = self._active_vault_name() or "default"
        vault_kind = self._active_vault_kind()

        def on_done(body: dict[str, Any]) -> None:
            def work() -> None:
                code, data = http_json("POST", "/v1/secrets/import_env", body)

                def finish() -> None:
                    if code == 200 and data.get("ok"):
                        n = data.get("imported", 0)
                        skipped = data.get("skipped_identical", 0)
                        msg = f"Imported {n} keys from {source_label}"
                        if skipped:
                            msg += f" · skipped {skipped} identical"
                        self.status.configure(text=msg, foreground=PC["ok"])
                        self.refresh()
                    elif code == 200:
                        n = data.get("imported", 0)
                        fail = data.get("failed", 0)
                        self.status.configure(
                            text=f"Import partial: {n} ok, {fail} failed",
                            foreground=PC["danger"],
                        )
                        self.refresh()
                        messagebox.showwarning(
                            "Vault",
                            f"Imported {n}, failed {fail}.\nSee CLI for details.",
                        )
                    else:
                        err = data.get("error") if isinstance(data, dict) else code
                        messagebox.showerror("Vault", f"Import failed: {err}")

                self.after(0, finish)

            threading.Thread(target=work, daemon=True).start()

        self._select_tab("secrets")
        ImportEnvDialog(
            self,
            content=content,
            source_label=source_label,
            default_project=default_project,
            vault_kind=vault_kind,
            on_done=on_done,
        )

    def add_secret(
        self,
        *,
        initial_value: str | None = None,
        initial_snippet: str | None = None,
    ) -> None:
        if not self._require_secrets_unlocked():
            return
        dlg_box: dict[str, Any] = {}

        def on_save(payload: dict) -> bool:
            body = {
                "value": payload["value"],
                "key": payload["key"],
                "project": payload["project"],
                "secret_type": "api_key",
                "description": payload.get("description"),
                "endpoint": payload.get("endpoint"),
                "fields": payload.get("fields") or [],
                "overwrite": False,
                "allow_value_duplicate": False,
            }
            if "secret" in payload:
                body["secret"] = payload.get("secret")
            if "extra_secrets" in payload:
                body["extra_secrets"] = payload.get("extra_secrets")

            def work() -> None:
                code, data = http_json("POST", "/v1/secrets/capture", body)
                self.after(
                    0,
                    lambda: self._finish_secret_save(
                        dlg_box.get("dlg"),
                        code,
                        data,
                        body,
                        method="POST",
                        path="/v1/secrets/capture",
                        verb="Added",
                    ),
                )

            threading.Thread(target=work, daemon=True).start()
            return False  # keep dialog until success / cancel

        dlg = SecretDialog(
            self,
            title="Add API key",
            reveal_value=initial_value or "",
            initial_snippet=initial_snippet,
            on_save=on_save,
        )
        dlg_box["dlg"] = dlg

    def edit_secret(self) -> None:
        if not self._require_secrets_unlocked():
            return
        sec = self._selected_secret()
        if not sec:
            messagebox.showinfo("Vault", "Select a secret first.")
            return
        sid = sec["id"]

        def open_dialog(
            reveal_value: str | None,
            reveal_secret: str | None = None,
            reveal_extras: list[str] | None = None,
        ) -> None:
            dlg_box: dict[str, Any] = {}

            def on_save(payload: dict) -> bool:
                body: dict[str, Any] = {
                    "key": payload["key"],
                    "project": payload["project"],
                    "description": payload.get("description"),
                    "endpoint": payload.get("endpoint"),
                    "fields": payload.get("fields") or [],
                    "overwrite": False,
                    "allow_value_duplicate": False,
                }
                if payload.get("value"):
                    body["value"] = payload["value"]
                if "secret" in payload:
                    body["secret"] = payload.get("secret")
                if "extra_secrets" in payload:
                    body["extra_secrets"] = payload.get("extra_secrets")

                def work() -> None:
                    code, data = http_json("PATCH", f"/v1/secrets/{sid}", body)
                    self.after(
                        0,
                        lambda: self._finish_secret_save(
                            dlg_box.get("dlg"),
                            code,
                            data,
                            body,
                            method="PATCH",
                            path=f"/v1/secrets/{sid}",
                            verb="Updated",
                        ),
                    )

                threading.Thread(target=work, daemon=True).start()
                return False

            dlg = SecretDialog(
                self,
                title="Edit API key",
                initial=sec,
                reveal_value=reveal_value,
                reveal_secret=reveal_secret,
                reveal_extra_secrets=reveal_extras,
                on_save=on_save,
            )
            dlg_box["dlg"] = dlg

        def work() -> None:
            code, data = http_json("POST", f"/v1/secrets/{sid}/reveal")
            val = data.get("value") if code == 200 else None
            paired = data.get("secret") if code == 200 else None
            # Absent key (old daemon / failed reveal) → extras unknown → never re-sent.
            raw_extras = data.get("extra_secrets") if code == 200 else None
            extras = (
                [str(v or "") for v in raw_extras] if isinstance(raw_extras, list) else None
            )
            self.after(0, lambda: open_dialog(val, paired, extras))

        threading.Thread(target=work, daemon=True).start()

    @staticmethod
    def _secret_error_detail(data: dict) -> dict:
        detail = data.get("detail")
        if isinstance(detail, dict):
            return detail
        if isinstance(detail, list) and detail:
            first = detail[0]
            return first if isinstance(first, dict) else {"error": str(detail)}
        return data if isinstance(data, dict) else {"error": str(data)}

    def _finish_secret_save(
        self,
        dlg: Any,
        code: int,
        data: dict,
        body: dict[str, Any],
        *,
        method: str,
        path: str,
        verb: str,
    ) -> None:
        detail = self._secret_error_detail(data)
        err = detail.get("error")

        if code in (200, 201) and (data.get("ok") or data.get("meta")):
            try:
                if dlg is not None and dlg.winfo_exists():
                    dlg.destroy()
            except Exception:
                pass
            self._mutation_done(code, data, verb)
            return

        if code == 409 and err == "overwrite_required":
            existing = detail.get("existing") or {}
            name = existing.get("key_name") or body.get("key") or "this key"
            proj = existing.get("project") or body.get("project") or "default"
            if not ask_yes_no(
                dlg if dlg is not None else self,
                "Vault",
                f"“{name}” already exists in vault “{proj}”.\n\nOverwrite the stored API key?",
                colors=PC,
                yes_label="Overwrite",
                no_label="Cancel",
            ):
                return
            body = dict(body)
            body["overwrite"] = True
            body["allow_value_duplicate"] = True
            self._retry_secret_save(dlg, body, method=method, path=path, verb=verb)
            return

        if code == 409 and err == "value_duplicate":
            twins = detail.get("value_twins") or []
            labels = ", ".join(
                f"{t.get('project')}/{t.get('key_name')}" for t in twins[:3] if t
            ) or "another secret"
            if not ask_yes_no(
                dlg if dlg is not None else self,
                "Vault",
                f"This token is already stored as {labels}.\n\nSave it again under a new name anyway?",
                colors=PC,
                yes_label="Save anyway",
                no_label="Cancel",
            ):
                return
            body = dict(body)
            body["allow_value_duplicate"] = True
            self._retry_secret_save(dlg, body, method=method, path=path, verb=verb)
            return

        messagebox.showerror(
            "Vault",
            json.dumps(detail, indent=2) if not isinstance(detail.get("error"), str) else str(
                detail.get("error") or detail
            ),
            parent=dlg if dlg is not None else self,
        )

    def _retry_secret_save(
        self,
        dlg: Any,
        body: dict[str, Any],
        *,
        method: str,
        path: str,
        verb: str,
    ) -> None:
        def work() -> None:
            code, data = http_json(method, path, body)
            self.after(
                0,
                lambda: self._finish_secret_save(
                    dlg, code, data, body, method=method, path=path, verb=verb
                ),
            )

        threading.Thread(target=work, daemon=True).start()

    def copy_secret(self) -> None:
        if not self._require_secrets_unlocked():
            return
        sec = self._selected_secret()
        if not sec:
            messagebox.showinfo("Vault", "Select a secret first.")
            return
        sid = sec["id"]

        def work() -> None:
            code, data = http_json("POST", f"/v1/secrets/{sid}/reveal")

            def done() -> None:
                if code != 200 or not data.get("value"):
                    messagebox.showerror("Vault", "Could not reveal secret.")
                    return
                self.clipboard_clear()
                self.clipboard_append(data["value"])
                self.status.configure(text=f"Copied {sec.get('key_name')}", foreground=PC["ok"])

            self.after(0, done)

        threading.Thread(target=work, daemon=True).start()

    def test_secret(self) -> None:
        if not self._require_secrets_unlocked():
            return
        sec = self._selected_secret()
        if not sec:
            messagebox.showinfo("Vault", "Select a secret first.")
            return
        sid = sec["id"]

        def work() -> None:
            code, data = http_json("POST", f"/v1/secrets/{sid}/test")

            def done() -> None:
                if data.get("tested") is False:
                    messagebox.showinfo(
                        "Vault",
                        data.get("hint") or data.get("reason") or "No endpoint to test.",
                    )
                    return
                if code == 200 and data.get("ok"):
                    messagebox.showinfo(
                        "Vault",
                        f"OK · HTTP {data.get('status')} · {data.get('endpoint')}",
                    )
                else:
                    messagebox.showerror(
                        "Vault",
                        f"Failed · {data.get('status') or code} · {data.get('error') or data}",
                    )

            self.after(0, done)

        threading.Thread(target=work, daemon=True).start()

    def delete_secret(self) -> None:
        if not self._require_secrets_unlocked():
            return
        sec = self._selected_secret()
        if not sec:
            messagebox.showinfo("Vault", "Select a secret first.")
            return
        if not ask_yes_no(self, "Vault", f"Delete {sec.get('key_name')}?", colors=PC):
            return
        sid = sec["id"]

        def work() -> None:
            code, data = http_json("DELETE", f"/v1/secrets/{sid}")
            self.after(0, lambda: self._mutation_done(code, data, "Deleted"))

        threading.Thread(target=work, daemon=True).start()

    def _mutation_done(self, code: int, data: dict, verb: str) -> None:
        if code in (200, 204) and (data.get("ok") is not False):
            self.status.configure(text=f"{verb} successfully", foreground=PC["ok"])
            self.refresh()
            return
        detail = data.get("detail") or data
        messagebox.showerror(
            "Vault",
            json.dumps(detail, indent=2) if not isinstance(detail, str) else detail,
        )

    def start_daemon(self) -> None:
        try:
            from vault.daemon_launch import daemon_child_env, daemon_python_executable
            from vault.paths import ensure_dirs, powercore_root

            ensure_dirs()
            log_path = powercore_root() / "logs" / "vault-daemon.log"
            log_path.parent.mkdir(parents=True, exist_ok=True)
            # Keep handle open for the child process lifetime (not closed here).
            log_f = open(log_path, "a", encoding="utf-8")  # noqa: SIM115
            log_f.write("\n--- start_daemon ---\n")
            log_f.flush()
            py = daemon_python_executable(sys.executable)
            subprocess.Popen(
                [py, "-m", "daemon"],
                cwd=str(_ROOT),
                env=daemon_child_env(),
                stdout=log_f,
                stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            self.status.configure(text="Vault service starting…", foreground=PC["warn"])
            self.after(1500, self.refresh)
        except Exception as e:
            messagebox.showerror("Vault", str(e))

    def _set_daemon_btn_online(self, online: bool) -> None:
        self._daemon_online = bool(online)
        try:
            self._daemon_btn.configure(
                text="Restart service" if self._daemon_online else "Start service"
            )
        except Exception:
            pass

    def _daemon_btn_click(self) -> None:
        if self._daemon_online:
            self.reload_daemon()
        else:
            self.start_daemon()

    def reload_daemon(self) -> None:
        """Stop the Vault daemon process, then start a fresh one (same footer slot)."""
        self.status.configure(text="Vault service restarting…", foreground=PC["warn"])

        def work() -> None:
            err: str | None = None
            try:
                _stop_vault_daemon_processes()
            except Exception as e:
                err = str(e)

            def done() -> None:
                if err:
                    messagebox.showerror("Vault", f"Could not stop the Vault service:\n{err}")
                self.start_daemon()

            self.after(0, done)

        threading.Thread(target=work, daemon=True).start()


def _stop_vault_daemon_processes(*, timeout_s: float = 4.0) -> None:
    """Terminate ``python -m daemon`` processes rooted at this install folder only."""
    import time

    import psutil

    root_s = _ROOT.resolve().as_posix().lower()
    victims: list[Any] = []
    for proc in psutil.process_iter(["pid", "cmdline", "cwd"]):
        try:
            cmd = [str(x) for x in (proc.info.get("cmdline") or [])]
            if not cmd:
                continue
            try:
                mi = cmd.index("-m")
            except ValueError:
                continue
            if mi + 1 >= len(cmd) or cmd[mi + 1].strip() != "daemon":
                continue
            cwd = str(proc.info.get("cwd") or "").replace("\\", "/").lower()
            joined = " ".join(cmd).replace("\\", "/").lower()
            if root_s not in cwd and root_s not in joined:
                continue
            victims.append(proc)
        except (psutil.Error, TypeError, ValueError):
            continue

    for proc in victims:
        try:
            proc.terminate()
        except psutil.Error:
            pass
    deadline = time.time() + timeout_s
    for proc in victims:
        try:
            proc.wait(timeout=max(0.1, deadline - time.time()))
        except psutil.TimeoutExpired:
            try:
                proc.kill()
            except psutil.Error:
                pass
        except psutil.Error:
            pass


def main() -> None:
    # Before any HWND: stop Windows grouping Vault with python.exe on the taskbar.
    set_process_app_id("PowerCore.Vault")
    from vault.single_instance import (
        signal_existing_vault_tray,
        try_acquire_vault_tray_mutex,
    )

    if not try_acquire_vault_tray_mutex():
        # Hub / shortcut / hotkey re-launch — raise the existing window and exit.
        signal_existing_vault_tray()
        return
    app = VaultTrayApp()
    # Re-apply after DWM dark-titlebar settles — WM_SETICON can race create.
    app.after(120, app._set_icon)
    app.mainloop()


if __name__ == "__main__":
    main()
