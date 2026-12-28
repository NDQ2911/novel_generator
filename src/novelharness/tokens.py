from __future__ import annotations

import math

CHARS_PER_TOKEN = 3.3


def estimate_tokens(text: str) -> int:
    if not text:
        return 0
    return math.ceil(len(text) / CHARS_PER_TOKEN)


def effective_budget(tokens: int, safety: float = 0.9) -> int:
    return int(tokens * safety)
