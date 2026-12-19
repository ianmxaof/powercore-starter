"""Vault Settings → Window behaviour page (Terminal-style tray prefs)."""



from __future__ import annotations



from typing import Any, Callable



try:

    import tkinter as tk

except ImportError as e:  # pragma: no cover

    raise SystemExit(f"tkinter required: {e}") from e



from tray.powercore_chrome import ui_font

from tray.powercore_chrome_widgets import PowerCoreChromeCheck

from vault.launch_prefs import load_launch_prefs, save_launch_prefs





def build_window_page(

    parent: tk.Misc,

    *,

    colors: dict[str, str],

    on_changed: Callable[[dict[str, Any]], Any] | None = None,

) -> tk.Frame:

    """Toggle group for Vault window behaviour. Saves immediately on click."""

    pc = colors

    root = tk.Frame(parent, bg=pc["bg"], highlightthickness=0)

    prefs = load_launch_prefs()

    vars_map: dict[str, tk.BooleanVar] = {}



    tk.Label(

        root,

        text="Window behaviour",

        bg=pc["bg"],

        fg=pc["fg"],

        font=ui_font(11, "bold"),

        anchor="w",

    ).pack(anchor="w", padx=8, pady=(8, 2))

    tk.Label(

        root,

        text="How Vault sits on the desktop — similar to Windows Terminal: pin, "

        "glass (hide when you click away), and close-to-tray. Pin always wins over glass.",

        bg=pc["bg"],

        fg=pc["muted"],

        font=ui_font(8),

        wraplength=420,

        justify="left",

        anchor="w",

    ).pack(anchor="w", padx=8, pady=(0, 12))



    rows: list[tuple[str, str, str]] = [

        (

            "always_on_top",

            "Always on top (Pin)",

            "Keep Vault above other windows. Also blocks glass auto-hide.",

        ),

        (

            "glass_mode",

            "Glass mode",

            "When you click away from Vault, hide it until a hotkey or the tray icon opens it again.",

        ),

        (

            "close_to_tray",

            "Close hides to tray",

            "The window X hides Vault instead of quitting. Quit from Hub if you need a full exit.",

        ),

        (

            "launch_visible",

            "Show on launch",

            "Open the window when Vault starts. Off = start hidden until tray / hotkey.",

        ),

        (

            "hide_console",

            "Hide console for helper processes",

            "Prefer pythonw / no-console when spawning daemon helpers.",

        ),

    ]



    def _persist() -> None:

        patch = {k: bool(v.get()) for k, v in vars_map.items()}

        saved = save_launch_prefs({**load_launch_prefs(), **patch})

        if callable(on_changed):

            on_changed(saved)



    for key, title, hint in rows:

        vars_map[key] = tk.BooleanVar(value=bool(prefs.get(key, False)))

        row = tk.Frame(root, bg=pc["bg"], highlightthickness=0)

        row.pack(fill="x", padx=8, pady=(0, 10))

        PowerCoreChromeCheck(

            row,

            text=title,

            variable=vars_map[key],

            command=_persist,

            colors=pc,

        ).pack(anchor="w", fill="x")

        tk.Label(

            row,

            text=hint,

            bg=pc["bg"],

            fg=pc["muted"],

            font=ui_font(8),

            wraplength=400,

            justify="left",

            anchor="w",

        ).pack(anchor="w", fill="x", padx=(22, 0))

    # Updates (anonymous latest.json — no auto-install)
    tk.Label(
        root,
        text="Updates",
        bg=pc["bg"],
        fg=pc["fg"],
        font=ui_font(11, "bold"),
        anchor="w",
    ).pack(anchor="w", padx=8, pady=(16, 2))

    update_status = tk.StringVar(value="Checks powercore.app at most once per day.")
    tk.Label(
        root,
        textvariable=update_status,
        bg=pc["bg"],
        fg=pc["muted"],
        font=ui_font(8),
        wraplength=400,
        justify="left",
        anchor="w",
    ).pack(anchor="w", fill="x", padx=8, pady=(0, 6))

    def _check_updates() -> None:
        import threading
        import webbrowser

        update_status.set("Checking…")

        def work() -> None:
            from vault import updates as vu

            result = vu.check_for_updates(force=True)

            def done() -> None:
                if not result.get("ok"):
                    update_status.set(f"Check failed: {result.get('error') or 'network'}")
                    return
                latest = result.get("latest") or {}
                ver = latest.get("version") or "?"
                if result.get("update_available"):
                    update_status.set(f"Update available: {ver}")
                    url = result.get("download_url") or result.get("store_url")
                    if url:
                        try:
                            webbrowser.open(str(url))
                        except Exception:
                            pass
                else:
                    msg = latest.get("message") or f"Up to date ({result.get('current_version')})"
                    update_status.set(str(msg))
                    notes = latest.get("notes_url") or result.get("store_url")
                    if notes and not latest.get("download_ready"):
                        try:
                            webbrowser.open(str(notes))
                        except Exception:
                            pass

            root.after(0, done)

        threading.Thread(target=work, daemon=True).start()

    tk.Button(
        root,
        text="Check for updates",
        command=_check_updates,
        bg=pc.get("overlay", pc["bg"]),
        fg=pc.get("accent", pc["fg"]),
        activebackground=pc.get("chrome_strong", pc["bg"]),
        activeforeground=pc.get("accent", pc["fg"]),
        relief="flat",
        borderwidth=0,
        font=ui_font(9, "bold"),
        padx=10,
        pady=6,
        cursor="hand2",
    ).pack(anchor="w", padx=8, pady=(0, 12))

    return root


