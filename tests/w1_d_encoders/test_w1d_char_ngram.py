"""W1-D: CharNgramTfidf fits on train only, hashes its vocab, scores uncalibrated cosine."""

from __future__ import annotations

import statistics

import pytest
from textstyle_core.schemas import Message, Scorer
from textstyle_core.scoring import CharNgramTfidf, NotFittedError

from .w1d_helpers import make_corpus, with_split

TRAIN = [f"p{i:02d}" for i in range(20)]
HELD_OUT = [f"p{i:02d}" for i in range(20, 40)]


def _train(by_author: dict[str, list[Message]]) -> list[Message]:
    return with_split([m for a in TRAIN for m in by_author[a]], "train")


def test_score_before_fit_raises(by_author: dict[str, list[Message]]) -> None:
    s = CharNgramTfidf()
    a = make_corpus(by_author["p20"][:10], "a", "A")
    b = make_corpus(by_author["p21"][:10], "b", "B")
    with pytest.raises(NotFittedError):
        s.score(a, b)
    with pytest.raises(NotFittedError):
        _ = s.vocab_hash


@pytest.mark.parametrize("split", ["val", "test", None])
def test_fit_rejects_non_train(by_author: dict[str, list[Message]], split: str | None) -> None:
    msgs = [m.model_copy(update={"split": split}) for m in by_author["p00"]]
    with pytest.raises(ValueError, match="not 'train'"):
        CharNgramTfidf().fit(msgs)


def test_fit_rejects_mixed_train_and_test(by_author: dict[str, list[Message]]) -> None:
    msgs = _train(by_author) + with_split(by_author["p30"], "test")
    with pytest.raises(ValueError):
        CharNgramTfidf().fit(msgs)


@pytest.mark.parametrize("analyzer", ["char", "char_wb"])
def test_vocab_hash_is_deterministic_and_config_sensitive(
    by_author: dict[str, list[Message]], analyzer: str
) -> None:
    train = _train(by_author)
    h1 = CharNgramTfidf(analyzer=analyzer).fit(train).vocab_hash  # type: ignore[arg-type]
    # Author order must not matter (message order within an author does: n-grams span "\n").
    reordered = with_split([m for a in reversed(TRAIN) for m in by_author[a]], "train")
    h2 = CharNgramTfidf(analyzer=analyzer).fit(reordered).vocab_hash  # type: ignore[arg-type]
    h3 = CharNgramTfidf(analyzer=analyzer, ngram_range=(2, 3)).fit(train).vocab_hash  # type: ignore[arg-type]
    assert h1 == h2
    assert h1 != h3
    assert len(h1) == 64


def test_char_and_char_wb_differ(by_author: dict[str, list[Message]]) -> None:
    train = _train(by_author)
    assert (
        CharNgramTfidf(analyzer="char").fit(train).vocab_hash
        != CharNgramTfidf(analyzer="char_wb").fit(train).vocab_hash
    )


def test_invalid_config() -> None:
    with pytest.raises(ValueError):
        CharNgramTfidf(analyzer="word")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        CharNgramTfidf(ngram_range=(5, 2))


def test_score_semantics_and_protocol(by_author: dict[str, list[Message]]) -> None:
    s = CharNgramTfidf(ngram_range=(2, 4)).fit(_train(by_author))
    assert isinstance(s, Scorer)
    out = s.score(
        make_corpus(by_author["p20"][:24], "a", "A"), make_corpus(by_author["p21"][:24], "b", "B")
    )
    assert out.score_semantics == "uncalibrated_similarity"
    assert out.raw_score is not None and -1.0 <= out.raw_score <= 1.0
    assert out.version.endswith(s.vocab_hash[:16])
    assert out.name == "char_ngram_tfidf_char"


def test_identical_corpora_score_one(by_author: dict[str, list[Message]]) -> None:
    s = CharNgramTfidf().fit(_train(by_author))
    msgs = by_author["p25"][:10]
    out = s.score(make_corpus(msgs, "a", "A"), make_corpus(msgs, "b", "B"))
    assert out.raw_score == pytest.approx(1.0)


def test_out_of_vocab_is_none_not_zero(by_author: dict[str, list[Message]]) -> None:
    s = CharNgramTfidf(ngram_range=(5, 5)).fit(_train(by_author))
    odd = by_author["p20"][0].model_copy(update={"text": "一"})
    out = s.score(make_corpus([odd], "a", "A"), make_corpus(by_author["p21"][:5], "b", "B"))
    assert out.raw_score is None


@pytest.mark.parametrize("analyzer", ["char", "char_wb"])
def test_same_author_scores_higher_on_held_out(
    by_author: dict[str, list[Message]], analyzer: str
) -> None:
    """Sanity on synthetic personas: same-author halves beat different-author halves."""
    s = CharNgramTfidf(analyzer=analyzer).fit(_train(by_author))  # type: ignore[arg-type]
    same: list[float] = []
    diff: list[float] = []
    for i, a in enumerate(HELD_OUT):
        b = HELD_OUT[(i + 1) % len(HELD_OUT)]
        first = make_corpus(by_author[a][:24], "x", "A")
        s_same = s.score(first, make_corpus(by_author[a][24:], "y", "B")).raw_score
        s_diff = s.score(first, make_corpus(by_author[b][24:], "z", "B")).raw_score
        assert s_same is not None and s_diff is not None
        same.append(s_same)
        diff.append(s_diff)
    assert statistics.mean(same) > statistics.mean(diff)
