"""W3-B: LLM zero-shot comparator (public CC0 data only; docs/notes/W3-B.md)."""

from .judge import (
    MODEL,
    PRICE_PER_MTOK,
    SCHEMA,
    SYSTEM,
    batch_params,
    cost_usd,
    parse_reply,
    worst_case_usd,
)

__all__ = [
    "MODEL",
    "PRICE_PER_MTOK",
    "SCHEMA",
    "SYSTEM",
    "batch_params",
    "cost_usd",
    "parse_reply",
    "worst_case_usd",
]
