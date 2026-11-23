"""W1-B: tokenizer and non-overlapping, message-intact windows."""

from __future__ import annotations

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from textstyle_core.schemas import Message
from textstyle_core.windows import (
    TOKENIZER_NAME,
    WindowConfig,
    build_windows,
    count_tokens,
    tokenize,
    truncate_to_tokens,
)


def _msgs(token_counts: list[int]) -> list[Message]:
    return [
        Message(
            message_id=f"m{i}",
            author_id="a",
            platform="p",
            text=" ".join(["w"] * n),
        )
        for i, n in enumerate(token_counts)
    ]


def test_tokenizer_definition() -> None:
    assert TOKENIZER_NAME == "regex-v1"
    assert tokenize("I don't know... 😂👍🏽!") == [
        "I",
        "don't",
        "know",
        ".",
        ".",
        ".",
        "😂",
        "👍",
        "🏽",
        "!",
    ]
    apos = chr(0x2019)
    assert tokenize(f"l{apos}eau est bonne") == [f"l{apos}eau", "est", "bonne"]
    # ZWJ family emoji: no token for joiners/variation selectors.
    assert count_tokens("❤️") == 1
    assert count_tokens("") == 0


def test_truncate_to_tokens() -> None:
    assert truncate_to_tokens("one two, three", 2) == "one two"
    assert truncate_to_tokens("one two", 5) == "one two"
    assert truncate_to_tokens("one", 0) == ""


def test_windows_approximately_k() -> None:
    result = build_windows(_msgs([10] * 20), corpus_id="c", config=WindowConfig(target_tokens=30))
    assert [w.n_tokens for w in result.windows] == [30] * 6 + [20]
    assert result.windows[0].message_ids == ("m0", "m1", "m2")
    assert result.windows[0].window_id == "c_w00000"
    assert result.tokenizer == TOKENIZER_NAME


def test_k_is_configurable() -> None:
    small = build_windows(_msgs([5] * 40), corpus_id="c", config=WindowConfig(target_tokens=10))
    big = build_windows(_msgs([5] * 40), corpus_id="c", config=WindowConfig(target_tokens=100))
    assert len(small.windows) == 20
    assert len(big.windows) == 2


def test_long_message_kept_intact_and_capped() -> None:
    cfg = WindowConfig(target_tokens=10, max_message_tokens=25)
    result = build_windows(_msgs([4, 40, 4, 4]), corpus_id="c", config=cfg)
    assert [w.message_ids for w in result.windows] == [("m0",), ("m1",), ("m2", "m3")]
    assert result.windows[1].n_tokens == 25
    assert result.n_capped_messages == 1


def test_short_tail_dropped_and_reported() -> None:
    cfg = WindowConfig(target_tokens=10, min_window_fraction=0.5)
    result = build_windows(_msgs([10, 10, 2]), corpus_id="c", config=cfg)
    assert len(result.windows) == 2
    assert result.n_dropped_messages == 1
    keep_all = build_windows(
        _msgs([10, 10, 2]), corpus_id="c", config=WindowConfig(10, min_window_fraction=0.0)
    )
    assert len(keep_all.windows) == 3 and keep_all.n_dropped_messages == 0


def test_empty_input_no_windows() -> None:
    result = build_windows([], corpus_id="c")
    assert result.windows == () and result.n_dropped_messages == 0


@pytest.mark.parametrize("kwargs", [{"target_tokens": 0}, {"min_window_fraction": 1.5}])
def test_invalid_config(kwargs: dict[str, float]) -> None:
    with pytest.raises(ValueError):
        WindowConfig(**kwargs)  # type: ignore[arg-type]


@settings(max_examples=200, deadline=None)
@given(
    counts=st.lists(st.integers(min_value=0, max_value=80), max_size=60),
    k=st.integers(min_value=1, max_value=64),
    frac=st.floats(min_value=0.0, max_value=1.0),
)
def test_windows_partition_in_order_without_overlap(counts: list[int], k: int, frac: float) -> None:
    msgs = _msgs(counts)
    cfg = WindowConfig(target_tokens=k, max_message_tokens=50, min_window_fraction=frac)
    result = build_windows(msgs, corpus_id="c", config=cfg)
    flat = [mid for w in result.windows for mid in w.message_ids]
    # Non-overlapping, order-preserving, whole messages; only a tail may be dropped.
    assert len(flat) == len(set(flat))
    assert flat == [m.message_id for m in msgs[: len(flat)]]
    assert len(flat) + result.n_dropped_messages == len(msgs)
    for w in result.windows:
        assert w.n_tokens == sum(min(counts[int(i[1:])], 50) for i in w.message_ids)
        # Closest-to-K rule: a multi-message window never exceeds 2K.
        if len(w.message_ids) > 1:
            assert w.n_tokens <= 2 * k
