"""A fixed-prompt LLM judge of "same author?" on two sets of short texts.

Pure functions only (no network): the request body, the reply parser and the cost bounds.
The script `scripts/w3b_llm_judge.py` sends batches and writes the run. The score is the
model's stated probability and is recorded as an UNCALIBRATED similarity (CLAUDE.md rule 5).
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

MODEL = "claude-opus-5-5"
# Message Batches API price for MODEL in USD per million tokens: half the standard $4 / $20
# (claude-api reference, models table cached 2026-11-03). Thinking tokens bill as output.
PRICE_PER_MTOK = {"input": 2.0, "output": 10.0}
MAX_TOKENS = 1200
EFFORT = "low"
# Upper bound on tokens per character for English prose (real ratio is about 1/4).
TOKENS_PER_CHAR_BOUND = 1 / 3

SYSTEM = (
    "You are a forensic stylometry examiner. You compare WRITING STYLE only: word choice, "
    "function words, sentence length and structure, punctuation, capitalisation, spelling and "
    "formatting habits. Ignore topic and content: side B is a short essay written to a set "
    "task, side A is earlier writing by one person on other subjects. Some writers in this "
    "material deliberately disguise their style or imitate another author. Judge whether side B "
    "was written by the same person as side A. Give your probability that it was, and a verdict."
)
SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "same_author_probability": {"type": "number"},
        "verdict": {"type": "string", "enum": ["same", "different"]},
    },
    "required": ["same_author_probability", "verdict"],
    "additionalProperties": False,
}


def _block(label: str, texts: Sequence[str]) -> str:
    lines = "\n".join(f"[{i + 1}] {t}" for i, t in enumerate(texts))
    return f"<{label}>\n{lines}\n</{label}>"


def user_text(side_a: Sequence[str], side_b: Sequence[str]) -> str:
    return (
        "Side A (known writing, one person, as short chunks):\n"
        + _block("side_a", side_a)
        + "\n\nSide B (questioned essay, as short chunks):\n"
        + _block("side_b", side_b)
    )


def batch_params(side_a: Sequence[str], side_b: Sequence[str]) -> dict[str, Any]:
    """Messages API params for one pair (no network)."""
    return {
        "model": MODEL,
        "max_tokens": MAX_TOKENS,
        "system": SYSTEM,
        "output_config": {"effort": EFFORT, "format": {"type": "json_schema", "schema": SCHEMA}},
        "messages": [{"role": "user", "content": user_text(side_a, side_b)}],
    }


def worst_case_usd(n_chars: int, n_requests: int) -> float:
    """Upper bound on the cost: inputs at 1 token per 3 characters (plus the fixed prompt),
    every request using all of MAX_TOKENS."""
    fixed = len(SYSTEM) + 200  # system prompt and the per-request wrapper text
    in_tok = (n_chars + n_requests * fixed) * TOKENS_PER_CHAR_BOUND
    out_tok = n_requests * MAX_TOKENS
    return (in_tok * PRICE_PER_MTOK["input"] + out_tok * PRICE_PER_MTOK["output"]) / 1_000_000


def cost_usd(input_tokens: int, output_tokens: int) -> float:
    return (
        input_tokens * PRICE_PER_MTOK["input"] + output_tokens * PRICE_PER_MTOK["output"]
    ) / 1_000_000


def parse_reply(stop_reason: str | None, text: str | None) -> tuple[float | None, str]:
    """(score, status). Status: ok, refusal, truncated, invalid. Score only when ok."""
    if stop_reason == "refusal":
        return None, "refusal"
    if stop_reason == "max_tokens":
        return None, "truncated"
    try:
        data = json.loads(text or "")
        p = float(data["same_author_probability"])
    except (ValueError, KeyError, TypeError):
        return None, "invalid"
    if not 0.0 <= p <= 1.0:
        return None, "invalid"
    return p, "ok"
