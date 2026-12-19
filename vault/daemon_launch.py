"""How the Vault tray starts the localhost daemon."""

from __future__ import annotations

import os
import sys
from pathlib import Path

# Daemon settings read from the User environment as well: tray sessions often predate a
# User-level env change, so we merge HKCU\Environment.
_HOSTED_ENV_KEYS = (
    "POWERCORE_HUB_PAIRING",
    "POWERCORE_ALLOWED_HOSTS",
    "POWERCORE_VAULT_HOST",
)


def daemon_python_executable(executable: str | None = None) -> str:
    """Return a console-capable Python for ``-m daemon``.

    The tray often runs under ``pythonw.exe`` (no stdout/stderr). Spawning
    uvicorn with that same binary and ``CREATE_NO_WINDOW`` exits immediately
    (WinError 10061 on the next health check). Prefer sibling ``python.exe``.
    """
    exe = str(executable or sys.executable or "")
    lower = exe.lower().replace("/", "\\")
    if lower.endswith("pythonw.exe"):
        sibling = exe[: -len("pythonw.exe")] + "python.exe"
        if Path(sibling).is_file():
            return sibling
    return exe


def daemon_child_env(base: dict[str, str] | None = None) -> dict[str, str]:
    """Env for a spawned Vault daemon, including User-level hosted-edge keys."""
    env = dict(base if base is not None else os.environ)
    user_vals: dict[str, str] = {}
    if sys.platform == "win32":
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Environment") as key:
                for name in _HOSTED_ENV_KEYS:
                    try:
                        val, _ = winreg.QueryValueEx(key, name)
                    except OSError:
                        continue
                    if val is not None and str(val).strip():
                        user_vals[name] = str(val)
        except OSError:
            pass
    for name, val in user_vals.items():
        if not (env.get(name) or "").strip():
            env[name] = val
    return env
