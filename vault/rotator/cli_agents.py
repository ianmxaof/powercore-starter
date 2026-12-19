"""Local CLI agents as Rotator providers: one-shot, tools off / read-only.

PowerCore never reads, copies or stores the CLI's sign-in: it runs the vendor CLI the user installed
and signed in to, sends the prompt, and reads the answer from stdout. Every call:

* has tools switched off / a read-only or plan sandbox (captured articles and transcripts are untrusted),
* runs in a fresh empty scratch folder (never a repo), with no saved session,
* is one at a time per CLI, with a hard timeout that kills the process.

Supported hops: Claude Code, Codex, Amazon Bedrock (``aws bedrock-runtime converse``), OpenCode,
Antigravity (``agy``), Gemini CLI.

Opt-in: only providers listed in the Rotator pref ``cli_providers`` are offered to the Rotator.
Scope + policy notes: docs/plans/2026-10-12_rotator-cli-agent-providers-scope.md.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Any, Callable

CALL_TIMEOUT_S = 120.0
DETECT_TIMEOUT_S = 20.0
MAX_PROMPT_CHARS = 200_000

# Bedrock Converse defaults (override with POWERCORE_BEDROCK_MODEL / _REGION / _PROFILE).
DEFAULT_BEDROCK_MODEL = "amazon.nova-lite-v1:0"
DEFAULT_BEDROCK_REGION = "us-east-2"

# provider id -> display name, models offered ("default" = the CLI's / env default)
PROVIDERS: dict[str, dict[str, Any]] = {
    "claude-code": {"name": "Claude Code", "models": ["default", "sonnet", "opus", "haiku"]},
    "codex": {"name": "Codex", "models": ["default"]},
    "bedrock": {
        "name": "AWS Bedrock",
        "models": ["default", DEFAULT_BEDROCK_MODEL, "amazon.nova-pro-v1:0", "amazon.nova-micro-v1:0"],
    },
    "opencode": {"name": "OpenCode", "models": ["default"]},
    "antigravity": {"name": "Antigravity", "models": ["default"]},
    "gemini-cli": {"name": "Gemini CLI", "models": ["default"]},
}

_locks = {pid: threading.Lock() for pid in PROVIDERS}

# Deny every OpenCode tool when headless (untrusted Desk text must not get shell/edit).
_OPENCODE_DENY_ALL = json.dumps({"*": "deny"})


class CliAgentError(RuntimeError):
    """A failed CLI call. ``status_code`` lets health.classify_error file it (429 limit, 401 signed out)."""

    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


def is_cli_provider(provider: str | None) -> bool:
    return str(provider or "").strip().lower() in PROVIDERS


def _which_claude() -> str | None:
    found = shutil.which("claude")
    if found:
        return found
    for cand in (Path.home() / ".local" / "bin" / "claude.exe", Path.home() / ".local" / "bin" / "claude"):
        if cand.is_file():
            return str(cand)
    return None


def _which_codex() -> str | None:
    return shutil.which("codex")


def _which_aws() -> str | None:
    return shutil.which("aws")


def _which_opencode() -> str | None:
    return shutil.which("opencode")


def _which_agy() -> str | None:
    return shutil.which("agy")


def _which_gemini() -> str | None:
    return shutil.which("gemini")


def executable(provider: str) -> str | None:
    return {
        "claude-code": _which_claude,
        "codex": _which_codex,
        "bedrock": _which_aws,
        "opencode": _which_opencode,
        "antigravity": _which_agy,
        "gemini-cli": _which_gemini,
    }.get(provider, lambda: None)()


def _run(
    argv: list[str],
    *,
    stdin: str = "",
    cwd: str | None = None,
    timeout: float = CALL_TIMEOUT_S,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    run_env = None
    if env is not None:
        run_env = {**os.environ, **env}
    return subprocess.run(
        argv,
        input=stdin,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=cwd,
        timeout=timeout,
        creationflags=flags,
        env=run_env,
    )


def _bedrock_region() -> str:
    return (
        (os.environ.get("POWERCORE_BEDROCK_REGION") or "").strip()
        or (os.environ.get("AWS_REGION") or "").strip()
        or (os.environ.get("AWS_DEFAULT_REGION") or "").strip()
        or DEFAULT_BEDROCK_REGION
    )


def _bedrock_profile() -> str | None:
    p = (os.environ.get("POWERCORE_BEDROCK_PROFILE") or os.environ.get("AWS_PROFILE") or "").strip()
    return p or None


def _bedrock_model(model_id: str | None) -> str:
    mid = (model_id or "default").strip()
    if mid and mid != "default":
        return mid
    return (os.environ.get("POWERCORE_BEDROCK_MODEL") or "").strip() or DEFAULT_BEDROCK_MODEL


def detect(*, run: Callable[..., Any] | None = None) -> list[dict[str, Any]]:
    """Installed / signed-in state per CLI. No prompt is sent; credential files are never opened."""
    runner = run or _run
    out: list[dict[str, Any]] = []
    for pid, info in PROVIDERS.items():
        exe = executable(pid)
        row: dict[str, Any] = {
            "provider": pid,
            "name": info["name"],
            "installed": bool(exe),
            "signed_in": None,
            "version": "",
            "note": "",
        }
        if not exe:
            row["note"] = "not installed"
            out.append(row)
            continue
        try:
            if pid == "bedrock":
                ver = runner([exe, "--version"], timeout=DETECT_TIMEOUT_S)
                row["version"] = (ver.stdout or ver.stderr or "").strip().splitlines()[0][:80] if (ver.stdout or ver.stderr) else ""
                st_argv = [exe, "sts", "get-caller-identity"]
                profile = _bedrock_profile()
                if profile:
                    st_argv += ["--profile", profile]
                st = runner(st_argv, timeout=DETECT_TIMEOUT_S)
                row["signed_in"] = st.returncode == 0
                if not row["signed_in"]:
                    row["note"] = "Sign in with aws login (or configure credentials) first."
            elif pid == "codex":
                ver = runner([exe, "--version"], timeout=DETECT_TIMEOUT_S)
                row["version"] = (ver.stdout or ver.stderr or "").strip().splitlines()[0][:80] if (ver.stdout or ver.stderr) else ""
                st = runner([exe, "login", "status"], timeout=DETECT_TIMEOUT_S)
                row["signed_in"] = st.returncode == 0 and "logged in" in (st.stdout + st.stderr).lower()
            elif pid == "claude-code":
                ver = runner([exe, "--version"], timeout=DETECT_TIMEOUT_S)
                row["version"] = (ver.stdout or ver.stderr or "").strip().splitlines()[0][:80] if (ver.stdout or ver.stderr) else ""
                # Presence only — never open the credentials file.
                row["signed_in"] = (Path.home() / ".claude" / ".credentials.json").is_file() or bool(
                    os.environ.get("ANTHROPIC_API_KEY")
                )
            else:
                ver = runner([exe, "--version"], timeout=DETECT_TIMEOUT_S)
                row["version"] = (ver.stdout or ver.stderr or "").strip().splitlines()[0][:80] if (ver.stdout or ver.stderr) else ""
                # OpenCode / Antigravity / Gemini CLI: installed is enough for the toggle; sign-in is checked on first call.
                row["signed_in"] = True if ver.returncode == 0 else None
        except (OSError, subprocess.SubprocessError) as exc:
            row["note"] = type(exc).__name__
        if row["installed"] and row["signed_in"] is False:
            row["note"] = row["note"] or f"Sign in to {info['name']} in a terminal first."
        out.append(row)
    return out


def render_prompt(messages: list[dict], system: str) -> str:
    """One text prompt from a chat transcript (most CLIs take a single prompt)."""
    parts: list[str] = []
    if system.strip():
        parts.append(f"[Instructions]\n{system.strip()}")
    for m in messages:
        role = str(m.get("role") or "user").strip().lower()
        content = m.get("content")
        text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
        parts.append(f"[{role.title()}]\n{text}")
    prompt = "\n\n".join(parts)
    if len(prompt) > MAX_PROMPT_CHARS:
        raise CliAgentError("prompt too large for a CLI call", status_code=413)
    return prompt


def _classify_failure(provider: str, text: str) -> CliAgentError:
    low = text.lower()
    if any(
        k in low
        for k in (
            "rate limit",
            "usage limit",
            "limit reached",
            "too many requests",
            "quota",
            "throttling",
            "throttlingexception",
        )
    ):
        return CliAgentError(f"{provider}: usage limit reached", status_code=429)
    if any(
        k in low
        for k in (
            "not logged in",
            "login",
            "unauthorized",
            "authenticate",
            "sign in",
            "authentication required",
            "expiredtoken",
            "accessdenied",
            "unable to locate credentials",
            "no credentials",
        )
    ):
        return CliAgentError(f"{provider}: not signed in", status_code=401)
    return CliAgentError(f"{provider}: {text.strip()[:200] or 'no answer'}")


def _bedrock_messages(messages: list[dict]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for m in messages:
        role = str(m.get("role") or "user").strip().lower()
        if role not in ("user", "assistant"):
            continue
        content = m.get("content")
        text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
        out.append({"role": role, "content": [{"text": text}]})
    if not out:
        raise CliAgentError("bedrock: no user/assistant messages", status_code=400)
    return out


def _invoke(
    provider: str,
    exe: str,
    model_id: str | None,
    scratch: str,
    prompt: str,
    messages: list[dict],
    system: str,
) -> tuple[list[str], str, dict[str, str] | None]:
    """Build argv, stdin, and optional env overrides for one provider."""
    model = (model_id or "default").strip()
    if provider == "claude-code":
        argv = [
            exe,
            "-p",
            "--output-format",
            "json",
            "--tools",
            "",
            "--strict-mcp-config",
            "--setting-sources",
            "",
            "--no-session-persistence",
        ]
        if model and model != "default":
            argv += ["--model", model]
        return argv, prompt, None

    if provider == "codex":
        argv = [
            exe,
            "exec",
            "--json",
            "--sandbox",
            "read-only",
            "--skip-git-repo-check",
            "--ephemeral",
            "-C",
            scratch,
            "-o",
            str(Path(scratch) / "last.txt"),
        ]
        if model and model != "default":
            argv += ["-m", model]
        return argv + ["-"], prompt, None

    if provider == "bedrock":
        argv = [
            exe,
            "bedrock-runtime",
            "converse",
            "--model-id",
            _bedrock_model(model_id),
            "--messages",
            json.dumps(_bedrock_messages(messages), ensure_ascii=False),
            "--region",
            _bedrock_region(),
            "--output",
            "json",
        ]
        if system.strip():
            argv += ["--system", json.dumps([{"text": system.strip()}], ensure_ascii=False)]
        profile = _bedrock_profile()
        if profile:
            argv += ["--profile", profile]
        return argv, "", None

    if provider == "opencode":
        argv = [exe, "run", "--format", "json", "--agent", "plan", "--pure", "--dir", scratch]
        if model and model != "default":
            argv += ["--model", model]
        argv.append(prompt)
        return argv, "", {"OPENCODE_PERMISSION": _OPENCODE_DENY_ALL}

    if provider == "antigravity":
        argv = [
            exe,
            "-p",
            prompt,
            "--output-format",
            "json",
            "--mode=plan",
            "--sandbox",
            "--disable-slash-commands",
        ]
        if model and model != "default":
            argv += ["--model", model]
        return argv, "", None

    if provider == "gemini-cli":
        # Sandbox + empty scratch; never yolo / auto_edit (older CLIs lack --approval-mode plan).
        argv = [exe, "-o", "json", "-s", prompt]
        if model and model != "default":
            argv = [exe, "-m", model, "-o", "json", "-s", prompt]
        return argv, "", None

    raise CliAgentError(f"unknown CLI provider {provider!r}", status_code=404)


def _parse_opencode_jsonl(stdout: str) -> str:
    texts: list[str] = []
    err_bits: list[str] = []
    for line in (stdout or "").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            data = json.loads(line)
        except json.JSONDecodeError:
            continue
        typ = str(data.get("type") or "")
        if typ == "error":
            err = data.get("error") if isinstance(data.get("error"), dict) else {}
            msg = ""
            if isinstance(err, dict):
                nested = err.get("data") if isinstance(err.get("data"), dict) else {}
                msg = str((nested or {}).get("message") or err.get("name") or "")
            err_bits.append(msg or line[:200])
        elif typ == "text":
            part = data.get("part") if isinstance(data.get("part"), dict) else {}
            t = part.get("text") if isinstance(part, dict) else None
            if isinstance(t, str) and t:
                texts.append(t)
    if err_bits and not texts:
        raise _classify_failure("opencode", "; ".join(err_bits))
    return "".join(texts).strip()


def _parse_bedrock(stdout: str, stderr: str, returncode: int) -> str:
    raw = (stdout or "").strip()
    if returncode != 0 or not raw:
        raise _classify_failure("bedrock", (stderr or stdout or "")[-800:])
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        raise _classify_failure("bedrock", (stderr or stdout or "")[-800:]) from None
    msg = ((data.get("output") or {}).get("message") or {}) if isinstance(data, dict) else {}
    parts = msg.get("content") if isinstance(msg, dict) else None
    if isinstance(parts, list):
        bits = [str(p.get("text") or "") for p in parts if isinstance(p, dict)]
        text = "".join(bits).strip()
        if text:
            return text
    raise _classify_failure("bedrock", raw[:200] or (stderr or "")[-400:])


def _parse(provider: str, proc: subprocess.CompletedProcess, scratch: str) -> str:
    if provider == "claude-code":
        try:
            data = json.loads(proc.stdout or "{}")
        except json.JSONDecodeError:
            raise _classify_failure(provider, (proc.stderr or proc.stdout or "")) from None
        if data.get("is_error") or proc.returncode != 0:
            raise _classify_failure(provider, str(data.get("result") or proc.stderr or ""))
        return str(data.get("result") or "")

    if provider == "codex":
        last = Path(scratch) / "last.txt"
        text = last.read_text(encoding="utf-8", errors="replace").strip() if last.is_file() else ""
        if proc.returncode != 0 or not text:
            raise _classify_failure(provider, (proc.stderr or "")[-800:] + (proc.stdout or "")[-400:])
        return text

    if provider == "bedrock":
        return _parse_bedrock(proc.stdout or "", proc.stderr or "", proc.returncode)

    if provider == "opencode":
        text = _parse_opencode_jsonl(proc.stdout or "")
        if proc.returncode != 0 or not text:
            raise _classify_failure(provider, (proc.stderr or proc.stdout or "")[-800:] or "no answer")
        return text

    if provider in ("antigravity", "gemini-cli"):
        raw = (proc.stdout or "").strip()
        if proc.returncode != 0 and not raw:
            raise _classify_failure(provider, (proc.stderr or "")[-800:])
        try:
            data = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            if proc.returncode == 0 and raw:
                return raw  # plain text fallback
            raise _classify_failure(provider, (proc.stderr or proc.stdout or "")[-800:]) from None
        if isinstance(data, dict):
            err = data.get("error")
            if err:
                msg = err.get("message") if isinstance(err, dict) else str(err)
                raise _classify_failure(provider, str(msg or err))
            for key in ("response", "result", "text"):
                val = data.get(key)
                if isinstance(val, str) and val.strip():
                    return val.strip()
        raise _classify_failure(provider, (proc.stderr or raw or "no answer")[-800:])

    raise CliAgentError(f"unknown CLI provider {provider!r}", status_code=404)


def complete(
    provider: str,
    model_id: str | None,
    messages: list[dict],
    system: str,
    *,
    timeout: float = CALL_TIMEOUT_S,
    run: Callable[..., Any] | None = None,
) -> str:
    """One answer from the user's own CLI. Raises CliAgentError (classified) on any failure."""
    pid = str(provider or "").strip().lower()
    if pid not in PROVIDERS:
        raise CliAgentError(f"unknown CLI provider {provider!r}", status_code=404)
    exe = executable(pid)
    if not exe:
        raise CliAgentError(f"{PROVIDERS[pid]['name']} is not installed", status_code=404)
    # Bedrock uses structured messages; others flatten to one prompt (size-checked).
    prompt = "" if pid == "bedrock" else render_prompt(messages, system)
    if pid == "bedrock":
        # Still enforce a size bound on the flattened view.
        flat = render_prompt(messages, system)
        if len(flat) > MAX_PROMPT_CHARS:
            raise CliAgentError("prompt too large for a CLI call", status_code=413)
    runner = run or _run
    with _locks[pid], tempfile.TemporaryDirectory(prefix="pc-cli-") as scratch:
        argv, stdin, env = _invoke(pid, exe, model_id, scratch, prompt, messages, system)
        try:
            proc = runner(argv, stdin=stdin, cwd=scratch, timeout=timeout, env=env)
        except TypeError:
            # Older test stubs may not accept env=
            proc = runner(argv, stdin=stdin, cwd=scratch, timeout=timeout)  # type: ignore[misc]
        except subprocess.TimeoutExpired:  # subprocess.run kills the child before raising
            raise CliAgentError(f"{pid}: timed out after {int(timeout)} s") from None
        return _parse(pid, proc, scratch)


def enabled_providers(prefs: dict[str, Any] | None) -> list[str]:
    raw = (prefs or {}).get("cli_providers") or []
    return [p for p in PROVIDERS if p in {str(x).strip().lower() for x in raw}]


def hops(prefs: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Rotator hops for the CLIs the user switched on and has installed (no key: the CLI holds the sign-in)."""
    return [
        {
            "provider": pid,
            "kind": "cli",
            "key_name": "",
            "project": "default",
            "endpoint": "",
            "secret_id": None,
            "has_key": True,
        }
        for pid in enabled_providers(prefs)
        if executable(pid)
    ]
