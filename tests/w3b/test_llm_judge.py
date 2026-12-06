"""W3-B: request body, cost bounds and reply parsing (no network)."""

from __future__ import annotations

import json

import pytest
from textstyle_eval.llm_comparator import (
    MODEL,
    SCHEMA,
    batch_params,
    cost_usd,
    parse_reply,
    worst_case_usd,
)


def test_batch_params_fixed_prompt_and_structured_output() -> None:
    p = batch_params(["alpha one", "alpha two"], ["beta"])
    assert p["model"] == MODEL
    assert p["output_config"]["format"]["schema"] == SCHEMA
    assert p["output_config"]["effort"] == "low"
    body = p["messages"][0]["content"]
    assert "[1] alpha one" in body and "[2] alpha two" in body and "<side_b>" in body
    assert "thinking" not in p  # Opus 5.5: thinking cannot be disabled; effort controls it


def test_worst_case_bounds_real_cost() -> None:
    # 556 requests of 4,400 characters each: real tokens (about chars/4) and real output
    # (well under max_tokens) must cost less than the bound.
    bound = worst_case_usd(556 * 4400, 556)
    real = cost_usd(556 * (4400 // 4 + 400), 556 * 600)
    assert real < bound < 10.0


@pytest.mark.parametrize(
    ("stop", "text", "want"),
    [
        ("end_turn", json.dumps({"same_author_probability": 0.8, "verdict": "same"}), (0.8, "ok")),
        (
            "end_turn",
            json.dumps({"same_author_probability": 1.4, "verdict": "same"}),
            (None, "invalid"),
        ),
        ("end_turn", "not json", (None, "invalid")),
        ("refusal", None, (None, "refusal")),
        ("max_tokens", '{"same_author', (None, "truncated")),
    ],
)
def test_parse_reply(stop: str, text: str | None, want: tuple[float | None, str]) -> None:
    assert parse_reply(stop, text) == want
