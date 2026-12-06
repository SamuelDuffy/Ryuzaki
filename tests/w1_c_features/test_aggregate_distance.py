"""W1-C: robust aggregation, missingness, and the StylometricDistance scorer."""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

import numpy as np
import pytest
from textstyle_core.features import (
    MAX_STANDARDIZED_DIFF,
    RobustFeatureScaler,
    ScalerNotFittedError,
    StylometricDistance,
    aggregate_texts,
    missing_names,
    stat_names,
)
from textstyle_core.schemas import AuthorSlot, Corpus, Message, Scorer, Split

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic_only"


def _corpus(
    cid: str, texts: list[str], split: Split | None = "train", slot: AuthorSlot = "A"
) -> Corpus:
    msgs = tuple(
        Message(message_id=f"{cid}_{i}", author_id=cid, platform="synthetic", text=t, split=split)
        for i, t in enumerate(texts)
    )
    return Corpus(corpus_id=cid, author_slot=slot, messages=msgs, source_dataset="inline")


# --- aggregation -------------------------------------------------------------


def test_quantiles_and_pooled_hand_computed() -> None:
    agg = aggregate_texts(["a", "a b", "a b c", "\U0001f642"])
    v = agg.values
    assert agg.n_messages == 4
    # token counts 1, 2, 3, 0 -> sorted [0, 1, 2, 3], linear interpolation
    assert v["token_count.median"] == pytest.approx(1.5)
    assert v["token_count.q25"] == pytest.approx(0.75)
    assert v["token_count.q75"] == pytest.approx(2.25)
    assert v["token_count.missing"] == 0.0
    # mean word length: emoji-only message is not applicable
    assert v["mean_word_length.pooled"] == pytest.approx(1.0)
    assert v["mean_word_length.missing"] == pytest.approx(0.25)
    # one-word rate over the 3 applicable messages
    assert v["one_word_message.pooled"] == pytest.approx(1 / 3)
    # pooled != median of ratios: "a, b" (1/2) and "a b c d" (0/4)
    w = aggregate_texts(["a, b", "a b c d"]).values
    assert w["comma_rate.pooled"] == pytest.approx(1 / 6)
    assert w["comma_rate.median"] == pytest.approx(0.25)


def test_missing_is_none_not_zero() -> None:
    v = aggregate_texts(["\U0001f642", "\U0001f525"]).values
    assert v["uppercase_ratio.pooled"] is None
    assert v["uppercase_ratio.missing"] == 1.0
    assert v["emoji_count.pooled"] == 1.0
    empty = aggregate_texts([]).values
    assert all(empty[k] is None for k in (*stat_names(), *missing_names()))


# --- distance ----------------------------------------------------------------

TRAIN_TEXTS = [
    ["hello there.", "How are you?", "Fine, thanks."],
    ["lol ok \U0001f642", "idk tbh", "sooo good!!"],
    ["WHAT IS THIS", "NO WAY", "STOP"],
    ["well... maybe", "hmm... not sure", "i dont know..."],
    ["The cat sat on the mat.", "It was a good day.", "I like it."],
]


def _fitted() -> StylometricDistance:
    train = [_corpus(f"t{i}", texts) for i, texts in enumerate(TRAIN_TEXTS)]
    return StylometricDistance().fit(train)


def test_satisfies_scorer_protocol() -> None:
    assert isinstance(StylometricDistance(), Scorer)


def test_score_before_fit_raises() -> None:
    a, b = _corpus("a", ["hi"]), _corpus("b", ["yo"], slot="B")
    with pytest.raises(ScalerNotFittedError, match="fit"):
        StylometricDistance().score(a, b)
    with pytest.raises(ScalerNotFittedError):
        _ = RobustFeatureScaler().scales


@pytest.mark.parametrize("split", ["test", "val", None])
def test_fit_rejects_non_train(split: Split | None) -> None:
    corpora = [_corpus("x", ["a b"], split="train"), _corpus("y", ["c"], split=split)]
    with pytest.raises(ValueError, match="train data only") as info:
        StylometricDistance().fit(corpora)
    assert "a b" not in str(info.value)  # no raw text in errors


def test_fit_is_frozen_and_needs_two_corpora() -> None:
    model = _fitted()
    with pytest.raises(RuntimeError, match="already fitted"):
        model.fit([_corpus("z1", ["a"]), _corpus("z2", ["b"])])
    with pytest.raises(ValueError, match="at least 2"):
        StylometricDistance().fit([_corpus("only", ["a"])])


def test_scaler_drops_constant_statistics() -> None:
    scales = _fitted().scaler.scales
    # no training corpus has a semicolon -> constant -> dropped
    assert "semicolon_rate.pooled" not in scales
    assert all(np.isfinite(s) and s > 0 for s in scales.values())


def test_score_semantics_and_ordering() -> None:
    model = _fitted()
    a = _corpus("a", ["lol ok \U0001f642", "tbh idk", "nooo way!!"])
    a2 = _corpus("a2", ["ok lol \U0001f602", "idk lol", "yesss!!"], split="test", slot="B")
    b = _corpus(
        "b", ["The plan is fine.", "We met at noon.", "It is done."], split="test", slot="B"
    )
    same = model.score(a, _corpus("a_copy", [m.text for m in a.messages], slot="B"))
    near = model.score(a, a2)
    far = model.score(a, b)
    assert same.score_semantics == "uncalibrated_distance"
    assert same.name == "stylometric_distance" and same.version.startswith("registry-")
    assert same.raw_score == 0.0
    assert near.raw_score is not None and far.raw_score is not None
    assert 0.0 < near.raw_score < far.raw_score <= MAX_STANDARDIZED_DIFF
    assert near.raw_score == model.score(a2, a).raw_score  # symmetric


def test_score_with_nothing_comparable_is_none() -> None:
    model = _fitted()
    result = model.score(_corpus("e1", []), _corpus("e2", [], slot="B"))
    assert result.raw_score is None


def test_persona_fixture_same_author_closer_than_different() -> None:
    by_author: dict[str, list[str]] = defaultdict(list)
    for line in (FIXTURES / "messages.jsonl").read_text(encoding="utf-8").splitlines():
        m = Message.model_validate(json.loads(line))
        by_author[m.author_id].append(m.text)
    authors = sorted(by_author)
    train_authors, eval_authors = authors[::2], authors[1::2]
    model = StylometricDistance().fit([_corpus(a, by_author[a]) for a in train_authors])

    halves = {
        a: (
            _corpus(f"{a}_h1", by_author[a][::2], split="test"),
            _corpus(f"{a}_h2", by_author[a][1::2], split="test", slot="B"),
        )
        for a in eval_authors
    }
    same, diff = [], []
    for i, a in enumerate(eval_authors):
        other = eval_authors[(i + 1) % len(eval_authors)]
        s = model.score(halves[a][0], halves[a][1]).raw_score
        d = model.score(halves[a][0], halves[other][1]).raw_score
        assert s is not None and d is not None
        same.append(s)
        diff.append(d)
    assert float(np.mean(same)) < float(np.mean(diff))


# --- X24: within-community scaling ---------------------------------------------


def _community(prefix: str, base: int, n: int) -> list[Corpus]:
    # member i writes messages of base + i words: small spread inside, large offset between
    return [_corpus(f"{prefix}{i}", [" ".join(["w"] * (base + i))] * 3) for i in range(n)]


def test_within_community_scale_is_pooled_within_spread() -> None:
    corpora = _community("short", 2, 10) + _community("long", 40, 10)
    groups = ["short"] * 10 + ["long"] * 10
    glob = RobustFeatureScaler().fit(corpora).scales["token_count.median"]
    within = RobustFeatureScaler().fit(corpora, groups=groups).scales["token_count.median"]
    # each community spans 0..9 extra words: IQR 4.5 / 1.349; the global IQR spans both
    assert within == pytest.approx(4.5 / 1.349)
    assert glob > 5 * within


def test_within_community_needs_enough_members() -> None:
    corpora = _community("a", 2, 10) + _community("b", 40, 3)
    groups = ["a"] * 10 + ["b"] * 3
    only_a = RobustFeatureScaler().fit(corpora, groups=groups).scales["token_count.median"]
    assert only_a == pytest.approx(4.5 / 1.349)  # "b" has fewer than 10 members: not used
    with pytest.raises(ValueError, match="no community"):
        RobustFeatureScaler().fit(corpora, groups=groups, min_group_size=11)
    with pytest.raises(ValueError, match="one label per"):
        RobustFeatureScaler().fit(corpora, groups=["a"])
