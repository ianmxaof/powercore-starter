"""Vincent HTTP routes: /v1/vincent/*."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from vault import vincent_search as vsearch

router = APIRouter(prefix="/v1/vincent", tags=["vincent"])



class SearchBody(BaseModel):
    query: str = Field(..., min_length=1, max_length=500)
    limit: int = Field(default=8, ge=1, le=20)
    # auto|firecrawl = Firecrawl (slash /search). perplexity = Sonar only (chip).
    provider: str = Field(default="auto", min_length=1, max_length=32)




class InstructionSetSuggestAckBody(BaseModel):
    """Confirm-chip ACK for instruction-set index improvements (never silent)."""

    model_config = ConfigDict(extra="forbid")

    set_id: str = Field(..., min_length=1, max_length=64)
    patch: dict[str, Any] | None = None
    reject: bool = False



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
