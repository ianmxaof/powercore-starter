"""Vincent HTTP routes: /v1/vincent/*."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from vault import mcp_active_tab as active_tab
from vault import vincent_jobs as vjobs
from vault import vincent_search as vsearch

router = APIRouter(prefix="/v1/vincent", tags=["vincent"])


class ActiveTabBody(BaseModel):
    url: str = ""


class SearchBody(BaseModel):
    query: str = Field(..., min_length=1, max_length=500)
    limit: int = Field(default=8, ge=1, le=20)
    # auto|firecrawl = Firecrawl (slash /search). perplexity = Sonar only (chip).
    provider: str = Field(default="auto", min_length=1, max_length=32)



class CreateJobBody(BaseModel):
    """Goal only — agents must not author steps (extra=forbid rejects `steps`)."""

    model_config = ConfigDict(extra="forbid")

    goal: str = Field(..., min_length=1, max_length=2000)
    url: str | None = None
    isolated: bool = False


class PlanBody(BaseModel):
    steps: list[dict[str, Any]] = Field(default_factory=list)


class ProgressBody(BaseModel):
    step_i: int = Field(..., ge=0)
    url: str | None = None
    last_action: str | None = None


class CompleteBody(BaseModel):
    ok: bool = True
    artifacts: list[Any] | None = None
    error: str | None = None
    stop_reason: str | None = None



class InstructionSetSuggestAckBody(BaseModel):
    """Confirm-chip ACK for instruction-set index improvements (never silent)."""

    model_config = ConfigDict(extra="forbid")

    set_id: str = Field(..., min_length=1, max_length=64)
    patch: dict[str, Any] | None = None
    reject: bool = False


def _job_http(exc: Exception) -> HTTPException:
    if isinstance(exc, vjobs.JobNotFoundError):
        return HTTPException(status_code=404, detail={"error": "job_not_found", "job_id": str(exc)})
    if isinstance(exc, vjobs.JobConflictError):
        return HTTPException(status_code=409, detail={"error": "conflict", "detail": str(exc)})
    if isinstance(exc, ValueError):
        return HTTPException(status_code=422, detail={"error": "validation", "detail": str(exc)})
    raise exc



@router.get("/search-status")
def search_status() -> Any:
    hit = vsearch.resolve_firecrawl_secret()
    px = vsearch.resolve_perplexity_secret()
    return {
        "ok": True,
        "firecrawl_configured": bool(hit),
        "key_name": hit.key_name if hit else vsearch.KEY_NAME,
        "project": hit.project if hit else None,
        "source": hit.source if hit else None,
        "hint": None
        if hit
        else "Save FIRECRAWL_API_KEY (or PERPLEXITY_API_KEY) in Vault to enable web search",
        "perplexity_configured": bool(px),
        "perplexity_key_name": px.key_name if px else vsearch.PERPLEXITY_KEY_NAME,
        "perplexity_project": px.project if px else None,
        "perplexity_source": px.source if px else None,
        "perplexity_model": vsearch.PERPLEXITY_MODEL,
        "perplexity_hint": None
        if px
        else f"Optional: save {vsearch.PERPLEXITY_KEY_NAME} in Vault for post-completion Perplexity deepen",
    }


@router.post("/search")
def search_route(body: SearchBody) -> Any:
    result = vsearch.search_web(body.query, limit=body.limit, provider=body.provider)
    result["markdown"] = vsearch.format_hits_markdown(result)
    return result



@router.get("/active-tab")
def active_tab_get() -> Any:
    url = active_tab.get_active_tab_url()
    return {
        "ok": True,
        "url": url,
        "scannable": active_tab.is_scannable_tab_url(url),
    }


@router.put("/active-tab")
def active_tab_put(body: ActiveTabBody) -> Any:
    active_tab.set_active_tab_url(body.url)
    url = active_tab.get_active_tab_url()
    return {
        "ok": True,
        "url": url,
        "scannable": active_tab.is_scannable_tab_url(url),
    }



@router.post("/jobs")
def jobs_create(body: CreateJobBody) -> Any:
    try:
        return vjobs.create_job(goal=body.goal, url=body.url, isolated=body.isolated)
    except (ValueError, vjobs.JobConflictError, vjobs.JobNotFoundError) as e:
        raise _job_http(e) from e


@router.get("/jobs")
def jobs_list(limit: int = 50) -> Any:
    return {"jobs": vjobs.list_jobs(limit=limit)}


@router.get("/jobs/{job_id}")
def jobs_get(job_id: str) -> Any:
    try:
        return vjobs.get_job(job_id)
    except (ValueError, vjobs.JobConflictError, vjobs.JobNotFoundError) as e:
        raise _job_http(e) from e


@router.post("/jobs/{job_id}/plan")
def jobs_set_plan(job_id: str, body: PlanBody) -> Any:
    try:
        return vjobs.set_plan(job_id, body.steps)
    except (ValueError, vjobs.JobConflictError, vjobs.JobNotFoundError) as e:
        raise _job_http(e) from e


@router.post("/jobs/{job_id}/confirm")
def jobs_confirm(job_id: str) -> Any:
    try:
        return vjobs.confirm_start(job_id)
    except (ValueError, vjobs.JobConflictError, vjobs.JobNotFoundError) as e:
        raise _job_http(e) from e


@router.patch("/jobs/{job_id}/progress")
def jobs_progress(job_id: str, body: ProgressBody) -> Any:
    try:
        return vjobs.patch_progress(
            job_id,
            step_i=body.step_i,
            url=body.url,
            last_action=body.last_action,
        )
    except (ValueError, vjobs.JobConflictError, vjobs.JobNotFoundError) as e:
        raise _job_http(e) from e


@router.post("/jobs/{job_id}/complete")
def jobs_complete(job_id: str, body: CompleteBody) -> Any:
    try:
        return vjobs.complete(
            job_id,
            ok=body.ok,
            artifacts=body.artifacts,
            error=body.error,
            stop_reason=body.stop_reason,
        )
    except (ValueError, vjobs.JobConflictError, vjobs.JobNotFoundError) as e:
        raise _job_http(e) from e


@router.post("/jobs/{job_id}/abort")
def jobs_abort(job_id: str) -> Any:
    try:
        return vjobs.abort_job(job_id)
    except (ValueError, vjobs.JobConflictError, vjobs.JobNotFoundError) as e:
        raise _job_http(e) from e


@router.get("/jobs/{job_id}/result")
def jobs_result(job_id: str) -> Any:
    try:
        return vjobs.job_result(job_id)
    except (ValueError, vjobs.JobConflictError, vjobs.JobNotFoundError) as e:
        raise _job_http(e) from e



@router.post("/instruction-sets/suggest-ack")
def instruction_sets_suggest_ack(body: InstructionSetSuggestAckBody) -> Any:
    """Operator confirm chip: merge when_hints/domains/custom patch or reject."""
    from vault.rotator.instruction_set_route import apply_suggest_ack
    from vault.rotator.prefs import get_prefs, set_prefs

    try:
        prefs_patch = apply_suggest_ack(
            get_prefs(),
            set_id=body.set_id,
            patch=body.patch,
            reject=bool(body.reject),
        )
        prefs = set_prefs(prefs_patch)
    except ValueError as e:
        raise HTTPException(
            status_code=400, detail={"error": "invalid_suggest_ack", "detail": str(e)}
        ) from e
    except OSError as e:
        raise HTTPException(
            status_code=500, detail={"error": "write_failed", "detail": str(e)}
        ) from e
    return {
        "ok": True,
        "set_id": body.set_id,
        "reject": bool(body.reject),
        "prefs": prefs,
    }
