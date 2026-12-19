"""Shared PowerCore LLM chat prompt assets and compose loader."""

from chat_contract.compose import (
    compose_system_prompt,
    load_overlay,
    load_prompt_core,
)

__all__ = [
    "compose_system_prompt",
    "load_overlay",
    "load_prompt_core",
]
