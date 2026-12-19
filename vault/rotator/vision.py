"""Vision-capable model heuristics + multimodal message helpers for Vincent Ask."""

from __future__ import annotations

import re
from typing import Any

# Heuristic: OpenAI-compat model ids that commonly accept image_url parts.
_VISION_RE = re.compile(
    r"vision|gpt-4o|gpt-4\.1|gpt-4-turbo|gpt-5|gemini-[123]|claude-[34]|llava|qwen2?-?vl|pixtral|moondream|minicpm|cpm-v|internvl|idefics",
    re.I,
)

# Hard cap on a single data-URL (chars). Hub compresses to ~1.5MB; allow a little headroom.
MAX_IMAGE_DATA_URL_CHARS = 2_000_000


def looks_vision_capable(model_id: str | None) -> bool:
    mid = (model_id or "").strip()
    return bool(mid) and bool(_VISION_RE.search(mid))


def strip_image_parts(msg: dict[str, Any]) -> dict[str, Any]:
    """Return a shallow copy with image_url parts removed from content arrays."""
    row = dict(msg)
    content = row.get("content")
    if not isinstance(content, list):
        return row
    kept: list[Any] = []
    for part in content:
        if isinstance(part, dict) and part.get("type") == "image_url":
            continue
        kept.append(part)
    if len(kept) == 1 and isinstance(kept[0], dict) and kept[0].get("type") == "text":
        row["content"] = str(kept[0].get("text") or "")
    else:
        row["content"] = kept
    return row


def strip_images_from_messages(messages: list[dict] | None) -> list[dict]:
    out: list[dict] = []
    for m in messages or []:
        if not isinstance(m, dict):
            continue
        out.append(strip_image_parts(m))
    return out


def content_char_len(content: Any) -> int:
    """Count chars for compaction — text only; ignore image data URLs."""
    if isinstance(content, str):
        return len(content)
    if isinstance(content, list):
        n = 0
        for part in content:
            if not isinstance(part, dict):
                continue
            if part.get("type") == "text":
                n += len(str(part.get("text") or ""))
            # skip image_url
        return n
    return len(str(content or ""))


def validate_message_images(messages: list[dict] | None) -> dict[str, Any] | None:
    """Return an error dict if any image_url data URL exceeds the budget; else None."""
    for m in messages or []:
        if not isinstance(m, dict):
            continue
        content = m.get("content")
        if not isinstance(content, list):
            continue
        for part in content:
            if not isinstance(part, dict) or part.get("type") != "image_url":
                continue
            image = part.get("image_url") or {}
            url = ""
            if isinstance(image, dict):
                url = str(image.get("url") or "")
            elif isinstance(image, str):
                url = image
            if len(url) > MAX_IMAGE_DATA_URL_CHARS:
                return {
                    "ok": False,
                    "error": "image_too_large",
                    "hint": f"Image data URL exceeds {MAX_IMAGE_DATA_URL_CHARS} characters after compress.",
                }
    return None
