"""Durable Hub page-plan job ledger (Rung 2 slice 1)."""

from __future__ import annotations

import json
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from vault.paths import ensure_dirs, vincent_jobs_dir
from vault.vincent_job_caps import (
    MAX_SECONDS,
    MAX_STEPS,
    STALE_GRACE_SECONDS,
    should_isolate,
)

TERMINAL = frozenset({"done", "failed", "aborted"})
ALLOWED_OPS = frozenset({"navigate", "click", "type", "wait", "manual"})


class JobConflictError(Exception):
    """Plan/confirm not allowed in current status (HTTP 409)."""


class JobNotFoundError(Exception):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_ts(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        return datetime.strptime(str(raw), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _job_path(job_id: str) -> Path:
    ensure_dirs()
    safe = "".join(c for c in job_id if c.isalnum() or c in ("-", "_"))
    if not safe or safe != job_id:
        raise JobNotFoundError(job_id)
    return vincent_jobs_dir() / f"{safe}.json"


def _write(job: dict[str, Any]) -> dict[str, Any]:
    path = _job_path(str(job["job_id"]))
    path.write_text(json.dumps(job, indent=2), encoding="utf-8")
    return job


def _read_raw(job_id: str) -> dict[str, Any]:
    path = _job_path(job_id)
    if not path.is_file():
        raise JobNotFoundError(job_id)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise JobNotFoundError(job_id) from e
    if not isinstance(data, dict):
        raise JobNotFoundError(job_id)
    return data


def _sweep_stale(job: dict[str, Any]) -> dict[str, Any]:
    if job.get("status") != "running":
        return job
    updated = _parse_ts((job.get("progress") or {}).get("updated_at"))
    if updated is None:
        return job
    limit = timedelta(seconds=MAX_SECONDS + STALE_GRACE_SECONDS)
    if datetime.now(timezone.utc) - updated <= limit:
        return job
    job = dict(job)
    job["status"] = "failed"
    job["stop_reason"] = "cap_time"
    job["error"] = job.get("error") or "stale_running_swept"
    prog = dict(job.get("progress") or {})
    prog["updated_at"] = _now()
    job["progress"] = prog
    return _write(job)


def validate_plan_steps(steps: list[Any]) -> list[dict[str, Any]]:
    if not isinstance(steps, list):
        raise ValueError("steps must be a list")
    out: list[dict[str, Any]] = []
    for i, raw in enumerate(steps):
        if not isinstance(raw, dict):
            raise ValueError(f"step {i}: must be object")
        op = str(raw.get("op") or "").strip().lower()
        if op not in ALLOWED_OPS:
            raise ValueError(f"step {i}: unknown op {op!r}")
        step = dict(raw)
        step["op"] = op
        if op == "navigate":
            if not (str(step.get("url") or "").strip() or str(step.get("label") or "").strip()):
                raise ValueError(f"step {i}: navigate needs url or label")
        elif op == "click":
            if not (
                str(step.get("selector") or "").strip()
                or str(step.get("label") or "").strip()
                or str(step.get("text") or "").strip()
            ):
                raise ValueError(f"step {i}: click needs selector, label, or text")
        elif op == "type":
            has_target = bool(
                str(step.get("selector") or "").strip() or str(step.get("label") or "").strip()
            )
            has_value = bool(
                str(step.get("text") or "").strip()
                or str(step.get("value") or "").strip()
                or str(step.get("vault_key") or "").strip()
            )
            if not has_target or not has_value:
                raise ValueError(f"step {i}: type needs target and text/value/vault_key")
        out.append(step)
    return out


def create_job(
    *,
    goal: str,
    url: str | None = None,
    isolated: bool = False,
) -> dict[str, Any]:
    g = str(goal or "").strip()
    if not g:
        raise ValueError("goal required")
    ensure_dirs()
    ts = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    job_id = f"job_{ts}_{secrets.token_hex(2)}"
    tab_url = str(url or "").strip()
    isolate = should_isolate(isolated=isolated, url=tab_url)
    now = _now()
    job: dict[str, Any] = {
        "job_id": job_id,
        "tool": "run_page_plan",
        "goal": g[:2000],
        "target": {
            "kind": "this_tab",
            "url": tab_url[:2000],
            "isolated": isolate,
        },
        "caps": {"max_steps": MAX_STEPS, "max_seconds": MAX_SECONDS},
        "plan": [],
        "status": "awaiting_confirm",
        "progress": {
            "step_i": 0,
            "step_n": 0,
            "url": tab_url[:2000],
            "last_action": "",
            "started_at": None,
            "updated_at": now,
        },
        "artifacts": [],
        "stop_reason": None,
        "error": None,
        "abort_requested": False,
        "plan_dropped_steps": 0,
        "created_at": now,
    }
    if isolate:
        job["status"] = "failed"
        job["stop_reason"] = "worker_not_configured"
        job["error"] = "isolated_worker_not_configured"
    return _write(job)


def get_job(job_id: str) -> dict[str, Any]:
    return _sweep_stale(_read_raw(job_id))


def list_jobs(*, limit: int = 50) -> list[dict[str, Any]]:
    ensure_dirs()
    lim = max(1, min(int(limit or 50), 200))
    rows: list[dict[str, Any]] = []
    for p in sorted(vincent_jobs_dir().glob("job_*.json"), key=lambda x: x.stat().st_mtime, reverse=True):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(data, dict) and data.get("job_id"):
            rows.append(_sweep_stale(data))
        if len(rows) >= lim:
            break
    return rows


def set_plan(job_id: str, steps: list[Any]) -> dict[str, Any]:
    job = get_job(job_id)
    if job.get("status") in TERMINAL:
        raise JobConflictError(f"job terminal: {job.get('status')}")
    if job.get("status") != "awaiting_confirm":
        raise JobConflictError(f"set_plan only in awaiting_confirm (have {job.get('status')})")
    validated = validate_plan_steps(steps)
    dropped = 0
    if len(validated) > MAX_STEPS:
        dropped = len(validated) - MAX_STEPS
        validated = validated[:MAX_STEPS]
    job = dict(job)
    job["plan"] = validated
    job["plan_dropped_steps"] = dropped
    prog = dict(job.get("progress") or {})
    prog["step_n"] = len(validated)
    prog["updated_at"] = _now()
    job["progress"] = prog
    return _write(job)


def confirm_start(job_id: str) -> dict[str, Any]:
    job = get_job(job_id)
    if job.get("status") in TERMINAL:
        raise JobConflictError(f"job terminal: {job.get('status')}")
    if job.get("status") != "awaiting_confirm":
        raise JobConflictError(f"confirm only from awaiting_confirm")
    if not job.get("plan"):
        raise ValueError("plan empty — set_plan before confirm")
    job = dict(job)
    job["status"] = "running"
    now = _now()
    prog = dict(job.get("progress") or {})
    prog["started_at"] = now
    prog["updated_at"] = now
    prog["step_i"] = 0
    prog["step_n"] = len(job.get("plan") or [])
    job["progress"] = prog
    return _write(job)


def patch_progress(
    job_id: str,
    *,
    step_i: int,
    url: str | None = None,
    last_action: str | None = None,
) -> dict[str, Any]:
    job = get_job(job_id)
    if job.get("status") != "running":
        raise JobConflictError("progress only while running")
    job = dict(job)
    prog = dict(job.get("progress") or {})
    prog["step_i"] = int(step_i)
    if url is not None:
        prog["url"] = str(url)[:2000]
    if last_action is not None:
        prog["last_action"] = str(last_action)[:500]
    prog["updated_at"] = _now()
    job["progress"] = prog
    return _write(job)


def complete(
    job_id: str,
    *,
    ok: bool,
    artifacts: list[Any] | None = None,
    error: str | None = None,
    stop_reason: str | None = None,
) -> dict[str, Any]:
    job = get_job(job_id)
    if job.get("status") in TERMINAL:
        return job
    job = dict(job)
    job["status"] = "done" if ok else "failed"
    job["artifacts"] = list(artifacts or [])[:50]
    job["error"] = (error or "")[:2000] or None
    job["stop_reason"] = stop_reason
    prog = dict(job.get("progress") or {})
    prog["updated_at"] = _now()
    job["progress"] = prog
    return _write(job)


def abort_job(job_id: str) -> dict[str, Any]:
    job = get_job(job_id)
    if job.get("status") in TERMINAL:
        return job
    job = dict(job)
    job["abort_requested"] = True
    job["status"] = "aborted"
    job["stop_reason"] = "abort"
    prog = dict(job.get("progress") or {})
    prog["updated_at"] = _now()
    job["progress"] = prog
    return _write(job)


def abort_requested(job_id: str) -> bool:
    job = get_job(job_id)
    return bool(job.get("abort_requested")) or job.get("status") == "aborted"


def job_result(job_id: str) -> dict[str, Any]:
    job = get_job(job_id)
    return {
        "ok": job.get("status") == "done",
        "job_id": job["job_id"],
        "status": job.get("status"),
        "stop_reason": job.get("stop_reason"),
        "error": job.get("error"),
        "artifacts": job.get("artifacts") or [],
        "plan_dropped_steps": job.get("plan_dropped_steps") or 0,
        "goal": job.get("goal"),
    }
