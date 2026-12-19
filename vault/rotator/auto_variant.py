"""Parse Auto variant ids: auto, auto/fast, auto/coding:cheap (Phase 2)."""

from __future__ import annotations

from typing import Any

# Tier aliases → variant pack keys used by combo_score.VARIANT_TO_PACK
_TIER_ALIASES = {
    "fast": "fast",
    "cheap": "cheap",
    "floor": "cheap",
    "coding": "coding",
    "smart": "smart",
    "offline": "offline",
    "reliable": "reliable",
    "balanced": "balanced",
    "quality": "coding",
}


def parse_auto_variant(raw: Any) -> dict[str, Any]:
    """Return {variant, category, tier, raw}.

    Fail-open: unknown pieces are ignored; variant defaults to balanced (\"\").
    """
    if raw is None:
        return {"variant": "", "category": None, "tier": None, "raw": None}
    text = str(raw).strip()
    if not text or text.lower() in ("auto", "balanced", "default"):
        return {"variant": "", "category": None, "tier": None, "raw": text or None}

    body = text
    low = text.lower()
    if low.startswith("auto/"):
        body = text[5:]
    elif low.startswith("auto:"):
        body = text[5:]

    category = None
    tier = None
    if ":" in body:
        left, right = body.split(":", 1)
        category = left.strip().lower() or None
        tier = right.strip().lower() or None
    else:
        part = body.strip().lower()
        if part in _TIER_ALIASES:
            tier = part
        else:
            category = part or None

    # Prefer tier for pack weights; category reserved for later pool filters (Phase 5).
    pack_key = ""
    if tier and tier in _TIER_ALIASES:
        pack_key = _TIER_ALIASES[tier]
    elif category and category in _TIER_ALIASES:
        pack_key = _TIER_ALIASES[category]

    return {
        "variant": pack_key,
        "category": category,
        "tier": tier,
        "raw": text,
    }
