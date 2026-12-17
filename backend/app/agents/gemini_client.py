"""Backwards-compatible wrapper around app.agents.llm_client.

Keeps existing imports of generate_grounded_text working cleanly while routing
all requests through the multi-provider LLM engine.
"""
from __future__ import annotations

from typing import Optional

from app.agents.llm_client import (
    LLMConfig,
    MODEL_CATALOG,
    generate_grounded_text as _generate_grounded_text,
    generate_grounded_with_metadata,
)

__all__ = [
    "LLMConfig",
    "MODEL_CATALOG",
    "generate_grounded_text",
    "generate_grounded_with_metadata",
]


def generate_grounded_text(
    prompt: str,
    system_instruction: Optional[str] = None,
    timeout_sec: float = 15.0,
    llm_config: Optional[LLMConfig] = None,
) -> Optional[str]:
    """Generate short grounded commentary via the active provider; returns None on fallback."""
    return _generate_grounded_text(
        prompt=prompt,
        system_instruction=system_instruction,
        timeout_sec=timeout_sec,
        llm_config=llm_config,
    )
