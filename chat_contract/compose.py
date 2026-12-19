"""Load prompt markdown and compose layered system prompts."""

from __future__ import annotations

from pathlib import Path

_PACKAGE_DIR = Path(__file__).resolve().parent


def _read_markdown(relative: str) -> str:
    path = _PACKAGE_DIR / relative
    return path.read_text(encoding="utf-8")


def load_prompt_core() -> str:
    return _read_markdown("prompt_core.md")


def load_overlay(name: str) -> str:
    return _read_markdown(f"overlays/{name}.md")


def _clamp_custom_instructions(raw: str | None, user_instructions_max: int) -> str:
    text = (raw or "").strip()
    if not text:
        return ""
    if len(text) <= user_instructions_max:
        return text
    return text[:user_instructions_max].rstrip()


def compose_system_prompt(
    *,
    overlay: str | None = "quick_ask",
    custom_instructions: str | None = None,
    system_prompt_override: str | None = None,
    user_instructions_max: int = 4000,
) -> str:
    custom = _clamp_custom_instructions(custom_instructions, user_instructions_max)
    override = (system_prompt_override or "").strip()
    if override:
        base = override
    else:
        parts: list[str] = [load_prompt_core()]
        if overlay:
            parts.append(load_overlay(overlay))
        base = "\n\n".join(p.strip() for p in parts if p and p.strip())
    if custom:
        return f"{base}\n\n# User instructions (additive)\n{custom}"
    return base
