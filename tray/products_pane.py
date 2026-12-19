"""Vault main-window Products tab — Installed / Available shelf."""

from __future__ import annotations

import threading
import webbrowser
from typing import Any, Callable

try:
    import tkinter as tk
    from tkinter import messagebox
except ImportError as e:  # pragma: no cover
    raise SystemExit(f"tkinter required: {e}") from e

from tray.powercore_chrome import ui_font
from vault.product_presence import friendly_label as friendly_product_label

HttpJson = Callable[..., tuple[int, dict]]

_ACTION_LABELS = {
    "open": "Open",
    "install": "Install",
    "activate": "Activate",
    "uninstall": "Uninstall",
}


class ProductsPane(tk.Frame):
    """Installed vs Available product shelf with Open / Install / Activate."""

    def __init__(
        self,
        master: tk.Misc,
        *,
        colors: dict[str, str],
        http_json: HttpJson,
        on_open_product: Callable[[str], None] | None = None,
        on_promo: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        super().__init__(master, bg=colors["bg"], highlightthickness=0, bd=0)
        self._pc = colors
        self._http = http_json
        self._on_open_product = on_open_product
        self._on_promo = on_promo
        self._store_url = "https://powercore.app"
        self._shelf: dict[str, Any] = {}
        self._wrap_labels: list[tk.Label] = []
        self._loaded_once = False

        tk.Label(
            self,
            text="Products",
            bg=colors["bg"],
            fg=colors["fg"],
            font=ui_font(10, "bold"),
            anchor="w",
        ).pack(fill="x", padx=4, pady=(4, 2))
        self._hint = tk.Label(
            self,
            text="Open installed apps, or Install / Activate anything from the PowerCore catalog.",
            bg=colors["bg"],
            fg=colors["muted"],
            font=ui_font(8),
            anchor="w",
            justify="left",
            wraplength=420,
        )
        self._hint.pack(fill="x", padx=4, pady=(0, 6))
        self._wrap_labels.append(self._hint)
        self._hint_default = self._hint.cget("text")

        tk.Label(
            self,
            text="Installed",
            bg=colors["bg"],
            fg=colors["muted"],
            font=ui_font(8, "bold"),
            anchor="w",
        ).pack(fill="x", padx=4, pady=(6, 2))
        self.installed_frame = tk.Frame(self, bg=colors["bg"], highlightthickness=0)
        self.installed_frame.pack(fill="x", padx=4, pady=(0, 6))

        tk.Label(
            self,
            text="Available",
            bg=colors["bg"],
            fg=colors["muted"],
            font=ui_font(8, "bold"),
            anchor="w",
        ).pack(fill="x", padx=4, pady=(6, 2))
        self.available_frame = tk.Frame(self, bg=colors["bg"], highlightthickness=0)
        self.available_frame.pack(fill="x", padx=4, pady=(0, 6))

        browse = tk.Frame(self, bg=colors["bg"], highlightthickness=0)
        browse.pack(anchor="w", padx=4, pady=(2, 8))
        tk.Button(
            browse,
            text="Browse store",
            command=self._browse_store,
            bg=colors["overlay"],
            fg=colors["accent"],
            activebackground=colors["chrome_strong"],
            activeforeground=colors["accent"],
            relief="flat",
            borderwidth=0,
            font=ui_font(8, "bold"),
            padx=10,
            pady=4,
            cursor="hand2",
        ).pack(side="left")

    def on_tab_selected(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        def work() -> None:
            code_s, shelf = self._http("GET", "/v1/products/shelf", None)
            fallback: dict[str, Any] | None = None
            if code_s != 200 or not isinstance(shelf, dict):
                try:
                    from vault.shelf import build_shelf

                    fallback = build_shelf(use_network=True)
                except Exception:
                    fallback = {
                        "store_url": "https://powercore.app",
                        "products": [],
                        "offline": True,
                    }

            def done() -> None:
                payload = shelf if code_s == 200 and isinstance(shelf, dict) else (fallback or {})
                self._paint_shelf(payload)
                self._loaded_once = True

            self.after(0, done)

        threading.Thread(target=work, daemon=True).start()

    def _browse_store(self) -> None:
        webbrowser.open(self._store_url or "https://powercore.app")

    def _clear_frame(self, frame: tk.Frame) -> None:
        for w in frame.winfo_children():
            w.destroy()

    def _action_label(self, action: str) -> str:
        return _ACTION_LABELS.get(action, action.title() or "Open")

    def _paint_shelf(self, shelf: dict[str, Any]) -> None:
        from vault.shelf import reconcile_shelf_presence
        from vault.shelf_actions import offline_catalog_hint

        shelf = reconcile_shelf_presence(shelf if isinstance(shelf, dict) else {})
        self._shelf = shelf
        self._store_url = str(shelf.get("store_url") or "https://powercore.app")
        hint = offline_catalog_hint(shelf)
        self._hint.configure(text=hint or self._hint_default)
        rows = list(shelf.get("products") or [])
        if not rows:
            rows = list(shelf.get("installed") or []) or list(shelf.get("licensed") or [])
        installed_rows = [r for r in rows if r.get("installed")]
        available_rows = [r for r in rows if not r.get("installed")]
        self._paint_rows(
            self.installed_frame,
            installed_rows,
            empty="Nothing detected on this machine yet.",
        )
        self._paint_rows(
            self.available_frame,
            available_rows,
            empty="No other catalog products to install.",
        )

    def _paint_rows(self, frame: tk.Frame, rows: list[dict[str, Any]], *, empty: str) -> None:
        from vault.shelf_actions import shelf_row_actions

        pc = self._pc
        self._clear_frame(frame)
        if not rows:
            empty_lab = tk.Label(
                frame,
                text=empty,
                bg=pc["bg"],
                fg=pc["muted"],
                font=ui_font(8),
                anchor="w",
                justify="left",
                wraplength=420,
            )
            empty_lab.pack(anchor="w", fill="x")
            self._wrap_labels.append(empty_lab)
            return
        for row in rows:
            pid = str(row.get("product_id") or "")
            actions = shelf_row_actions(row)
            bar = tk.Frame(frame, bg=pc["elevated"], highlightthickness=0, bd=0)
            bar.pack(fill="x", pady=3)
            tk.Label(
                bar,
                text=str(row.get("label") or friendly_product_label(pid)),
                bg=pc["elevated"],
                fg=pc["fg"],
                font=ui_font(9),
                padx=8,
                pady=4,
            ).pack(side="left")
            btn_host = tk.Frame(bar, bg=pc["elevated"], highlightthickness=0)
            btn_host.pack(side="right", padx=4, pady=2)
            for action in reversed(actions):
                tk.Button(
                    btn_host,
                    text=self._action_label(action),
                    command=lambda r=row, a=action: self._on_row_action(r, a),
                    bg=pc["overlay"],
                    fg=pc["accent"],
                    activebackground=pc["chrome_strong"],
                    activeforeground=pc["accent"],
                    relief="flat",
                    borderwidth=0,
                    font=ui_font(8, "bold"),
                    padx=10,
                    pady=2,
                    cursor="hand2",
                ).pack(side="right", padx=(4, 0))

    def _on_row_action(self, row: dict[str, Any], action: str) -> None:
        from vault.shelf_actions import shelf_button_action

        pid = str(row.get("product_id") or "").strip()
        action = shelf_button_action({**row, "action": action})
        if not pid:
            messagebox.showwarning(
                "Products",
                "This product is missing an id, so Activate / Open / Install cannot run.",
                parent=self.winfo_toplevel(),
            )
            return
        if action == "open":
            if callable(self._on_open_product):
                self._on_open_product(pid)
            return
        if action == "install":
            from vault.install_resolve import apply_install_target, resolve_install_target
            from vault.product_presence import is_installed

            label = str(row.get("label") or friendly_product_label(pid))
            # Already on disk (stale daemon still showed Install) — confirm + move list.
            if is_installed(pid):
                messagebox.showinfo(
                    "Installed",
                    f"{label} is already installed on this machine.\n"
                    "Moving it under Installed.",
                    parent=self.winfo_toplevel(),
                )
                self._refresh_after_install_change()
                return

            target = resolve_install_target(
                product_id=pid,
                store_url=str(row.get("store_url") or ""),
                installer_path=str(row.get("installer_path") or "") or None,
                has_artifact=bool(row.get("has_artifact")),
            )
            kind = str(target.get("kind") or "")
            # Hard rule: wait for local MSI, confirm outcome, refresh lists.
            if kind == "local" and str(target.get("path") or "").lower().endswith(".msi"):
                self._hint.configure(text=f"Installing {label}… finish the Windows Installer dialog.")

                def work() -> None:
                    code: int | None = None
                    err: str | None = None
                    try:
                        code = apply_install_target(target, wait=True)
                    except OSError as e:
                        err = str(e)

                    def done() -> None:
                        self._on_install_finished(pid, label, code, err)

                    self.after(0, done)

                threading.Thread(target=work, daemon=True).start()
                return
            try:
                apply_install_target(target)
            except OSError:
                webbrowser.open(str(row.get("store_url") or "https://powercore.app"))
            if kind in {"local", "dir"}:
                messagebox.showinfo(
                    "Install",
                    f"Opened the installer for {label}.\n"
                    "When it finishes, click OK — the Products list will refresh.",
                    parent=self.winfo_toplevel(),
                )
                self._refresh_after_install_change()
            return
        if action == "uninstall":
            from vault.uninstall_resolve import apply_uninstall_target, resolve_uninstall_target

            target = resolve_uninstall_target(pid)
            kind = str(target.get("kind") or "")
            label = str(row.get("label") or friendly_product_label(pid))
            if kind == "local":
                try:
                    apply_uninstall_target(target)
                except OSError as e:
                    messagebox.showerror("Uninstall", str(e), parent=self.winfo_toplevel())
                    return
                messagebox.showinfo(
                    "Uninstall",
                    f"Opened the uninstaller for {label}.\n"
                    "When it finishes, click OK — the Products list will refresh.",
                    parent=self.winfo_toplevel(),
                )
                self._refresh_after_install_change()
                return
            messagebox.showinfo(
                "Uninstall",
                str(target.get("reason") or "No uninstaller available."),
                parent=self.winfo_toplevel(),
            )
            return
        if action == "activate":
            from vault.local_activate import try_local_activate
            from vault.product_presence import friendly_label

            label = str(row.get("label") or friendly_label(pid))
            granted = try_local_activate(pid)
            if granted is not None:
                messagebox.showinfo(
                    "Activated",
                    f"{label} is now owned on this PC.\n"
                    "Reload the Browser Hub Hub tab to see Owned.",
                    parent=self.winfo_toplevel(),
                )
                self._refresh_after_install_change()
                return
            if callable(self._on_promo):
                self._on_promo(row)
            return
        if callable(self._on_promo):
            self._on_promo(row)

    def _on_install_finished(
        self,
        product_id: str,
        label: str,
        code: int | None,
        err: str | None,
    ) -> None:
        """Confirm MSI outcome and move the row via presence-backed refresh."""
        from vault.product_presence import is_installed

        self._hint.configure(text=self._hint_default)
        if err:
            messagebox.showerror("Install", err, parent=self.winfo_toplevel())
            self._refresh_after_install_change()
            return
        # msiexec: 0 success, 3010 success+reboot, 1602 user cancel
        if code in (0, 3010) or (code is None and is_installed(product_id)):
            extra = " A reboot may be required." if code == 3010 else ""
            messagebox.showinfo(
                "Installed",
                f"{label} is installed.{extra}\nIt should now appear under Installed.",
                parent=self.winfo_toplevel(),
            )
        elif code == 1602:
            messagebox.showinfo(
                "Install",
                f"Install of {label} was cancelled.",
                parent=self.winfo_toplevel(),
            )
        else:
            messagebox.showwarning(
                "Install",
                f"Installer for {label} finished with code {code}.\n"
                "Refreshing the Products list — check Installed vs Available.",
                parent=self.winfo_toplevel(),
            )
        self._refresh_after_install_change()

    def _refresh_after_install_change(self) -> None:
        """Repaint from local presence first; HTTP refresh still reconciles on paint."""
        try:
            from vault.shelf import build_shelf

            self._paint_shelf(build_shelf(use_network=False))
        except Exception:
            pass
        self.refresh()

