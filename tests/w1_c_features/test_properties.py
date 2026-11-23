"""W1-C: no NaN/Inf for arbitrary text, including empty strings and empty corpora."""

from __future__ import annotations

import math

from hypothesis import given, settings
from hypothesis import strategies as st
from textstyle_core.features import (
    StylometricDistance,
    aggregate_texts,
    extract_message,
    missing_names,
    stat_names,
)
from textstyle_core.schemas import AuthorSlot, Corpus, Message, Split

# Characters that stress the tokenizer, emoji clusters, emoticons and punctuation.
_TRICKY = [
    *"aZ1 _'.,;:!?-()\"<3^xD\n\t\u2019\u2026\u2014\u201c\u200d\ufe0f\u00e9\u00df\u0130",
    "\U0001f642",
    "\U0001f44d",
    "\U0001f3fd",
    "\U0001f1fa",
    "\u2764",
    "\U0001f468",
]
TEXT = st.one_of(st.text(), st.text(alphabet=st.sampled_from(_TRICKY)))


@given(TEXT)
@settings(max_examples=300)
def test_message_features_finite(text: str) -> None:
    for num, den in extract_message(text).values():
        assert math.isfinite(num) and math.isfinite(den)
        assert num >= 0 and den >= 0
        if den == 0:
            assert num == 0


@given(st.lists(TEXT, max_size=8))
@settings(max_examples=150)
def test_aggregates_finite_or_none(texts: list[str]) -> None:
    values = aggregate_texts(texts).values
    assert set(values) == set(stat_names()) | set(missing_names())
    for v in values.values():
        assert v is None or math.isfinite(v)


def _corpus(cid: str, texts: list[str], slot: AuthorSlot, split: Split | None) -> Corpus:
    msgs = tuple(
        Message(message_id=f"{cid}_{i}", author_id=cid, platform="p", text=t, split=split)
        for i, t in enumerate(texts)
    )
    return Corpus(corpus_id=cid, author_slot=slot, messages=msgs, source_dataset="h")


@given(
    st.lists(st.lists(TEXT, max_size=5), min_size=2, max_size=4),
    st.lists(TEXT, max_size=5),
    st.lists(TEXT, max_size=5),
)
@settings(max_examples=100, deadline=None)
def test_distance_finite_or_none(
    train: list[list[str]], a_texts: list[str], b_texts: list[str]
) -> None:
    model = StylometricDistance().fit(
        [_corpus(f"t{i}", t, "A", "train") for i, t in enumerate(train)]
    )
    raw = model.score(_corpus("a", a_texts, "A", None), _corpus("b", b_texts, "B", None)).raw_score
    assert raw is None or (math.isfinite(raw) and raw >= 0)
