"""W1-D: MockEncoder, pooling, cosine matrix and the embedding scorer."""

from __future__ import annotations

from collections.abc import Callable

import numpy as np
import pytest
from textstyle_core.encoders import (
    MockEncoder,
    Pooling,
    cosine,
    cosine_matrix,
    mean_pool,
    median_pool,
    pool,
)
from textstyle_core.schemas import Corpus, Encoder, Message, Scorer, Window
from textstyle_core.scoring import EmbeddingCosineScorer

from .w1d_helpers import fixed_windows, make_corpus


def _msgmap(msgs: list[Message]) -> dict[str, Message]:
    return {m.message_id: m for m in msgs}


def test_mock_is_an_encoder_and_deterministic(by_author: dict[str, list[Message]]) -> None:
    msgs = by_author["p03"]
    windows = fixed_windows(make_corpus(msgs, "c"), size=6)
    enc = MockEncoder(dim=32)
    assert isinstance(enc, Encoder)
    e1 = enc.encode(windows, _msgmap(msgs))
    e2 = MockEncoder(dim=32).encode(windows, _msgmap(msgs))
    assert e1.shape == (len(windows), 32)
    assert e1.dtype == np.float32
    np.testing.assert_array_equal(e1, e2)
    np.testing.assert_allclose(np.linalg.norm(e1, axis=1), 1.0, rtol=1e-5)
    assert not np.array_equal(e1, MockEncoder(dim=32, seed=1).encode(windows, _msgmap(msgs)))


def test_mock_empty_and_missing_ids(by_author: dict[str, list[Message]]) -> None:
    enc = MockEncoder(dim=8)
    assert enc.encode([], {}).shape == (0, 8)
    w = Window(window_id="w", corpus_id="c", message_ids=("nope",), n_tokens=0)
    with pytest.raises(KeyError):
        enc.encode([w], _msgmap(by_author["p00"]))


def test_mean_and_median_pool() -> None:
    emb = np.array([[1, 0], [3, 0], [100, 1]], dtype=np.float32)
    np.testing.assert_allclose(mean_pool(emb), [104 / 3, 1 / 3], rtol=1e-6)
    np.testing.assert_array_equal(median_pool(emb), [3, 0])
    assert pool(emb, "mean").dtype == np.float32
    assert pool(emb, "median").dtype == np.float32
    with pytest.raises(ValueError):
        mean_pool(np.zeros((0, 2), dtype=np.float32))
    with pytest.raises(ValueError):
        pool(emb, "max")  # type: ignore[arg-type]


def test_cosine_and_matrix() -> None:
    a = np.array([[1, 0], [0, 1], [1, 1]], dtype=np.float32)
    b = np.array([[1, 0], [-1, 0]], dtype=np.float32)
    m = cosine_matrix(a, b)
    assert m.shape == (3, 2) and m.dtype == np.float32
    r = 2**-0.5
    expected = np.array([[1, -1], [0, 0], [r, -r]], dtype=np.float64)
    np.testing.assert_allclose(m.astype(np.float64), expected, atol=1e-6)
    assert cosine(a[0], a[0]) == pytest.approx(1.0)
    assert cosine(a[0], np.zeros(2, dtype=np.float32)) is None
    with pytest.raises(ValueError):
        cosine_matrix(a, np.zeros((1, 3), dtype=np.float32))


def test_embedding_scorer_with_mock(
    by_author: dict[str, list[Message]], windower: Callable[[Corpus], list[Window]]
) -> None:
    a = make_corpus(by_author["p05"][:20], "a", "A")
    a2 = make_corpus(by_author["p05"][:20], "a2", "B")
    b = make_corpus(by_author["p06"][:20], "b", "B")
    poolings: tuple[Pooling, ...] = ("mean", "median")
    for pooling in poolings:
        s = EmbeddingCosineScorer(MockEncoder(), windower, pooling=pooling)
        assert isinstance(s, Scorer)
        same = s.score(a, a2)
        diff = s.score(a, b)
        assert same.score_semantics == "uncalibrated_similarity"
        assert same.raw_score == pytest.approx(1.0, abs=1e-5)
        assert diff.raw_score is not None and diff.raw_score < 1.0
        assert same.n_windows == 8
        assert same.name == f"style_cosine_mock_{pooling}"
        assert same.version == "mock-v1"
    mat = s.window_similarities(a, b)
    assert mat.shape == (4, 4)


def test_embedding_scorer_empty_corpus_is_none(
    by_author: dict[str, list[Message]], windower: Callable[[Corpus], list[Window]]
) -> None:
    s = EmbeddingCosineScorer(MockEncoder(), windower)
    out = s.score(make_corpus([], "a", "A"), make_corpus(by_author["p01"][:5], "b", "B"))
    assert out.raw_score is None
    assert out.n_windows == 1
