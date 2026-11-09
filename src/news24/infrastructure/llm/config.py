"""Shared completion-budget policy for the model transports (ADR-0007).

Both transports must agree on the output budget and the optional reasoning
control. A fixed default in one adapter silently truncates long items on a
reasoning gateway, and `reasoning_effort` is gateway-specific, so it is only
ever sent when the operator names it explicitly.
"""

import os

DEFAULT_MAX_TOKENS = 8192


def resolve_max_tokens(value: int | None) -> int:
    """Explicit argument wins, then NEWS24_ANALYSIS_MAX_TOKENS, then the default.

    Reasoning gateways bill reasoning inside the completion budget, so this is a
    ceiling on reasoning plus JSON, not the size of the JSON alone.
    """
    if value is None:
        value = int(os.getenv("NEWS24_ANALYSIS_MAX_TOKENS", str(DEFAULT_MAX_TOKENS)))
    if value < 1:
        raise ValueError("max_tokens must be positive")
    return value


def resolve_reasoning_effort(value: str | None) -> str | None:
    """Return the effort to send, or None to omit the parameter entirely.

    Blank means "omit": `.env.example` ships the key present-but-empty, and a
    gateway that does not implement the parameter must not receive it.
    """
    raw = value if value is not None else os.getenv("NEWS24_ANALYSIS_REASONING_EFFORT")
    effort = raw.strip() if raw else ""
    return effort or None
