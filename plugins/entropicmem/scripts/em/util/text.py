"""Shared write-path text sanitising for every EntropicMem engine.

One home for the fence-tag and prompt-injection stripping that both the v2
``memory_engine`` and the v3 facade apply before durable storage. Keeping the
patterns here stops a third copy growing in the provider's tool path.
"""

from __future__ import annotations

import re

__all__ = ["SANITIZE_PATTERNS", "sanitize_fact_text"]

SANITIZE_PATTERNS: tuple[str, ...] = (
    r"</?\s*memory-context\s*>",
    r"(?im)^\s*ignore (all |any )?(previous|prior|above) instructions\s*:?\s*",
    r"(?im)^\s*system\s*:\s*",
    r"(?im)^\s*developer\s*:\s*",
)


def sanitize_fact_text(content: str) -> str:
    """Strip prompt-injection markers and fence tags before durable storage."""
    if not content:
        return content
    out = content
    for pattern in SANITIZE_PATTERNS:
        out = re.sub(pattern, "", out)
    return re.sub(r"\n{3,}", "\n\n", out).strip()
