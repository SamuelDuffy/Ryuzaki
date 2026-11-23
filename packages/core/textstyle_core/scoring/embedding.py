"""Cosine of pooled window embeddings from any Encoder (LUAR, STAR, mock)."""

from __future__ import annotations

from collections.abc import Callable, Sequence

import numpy as np
import numpy.typing as npt

from ..encoders.pooling import Pooling, cosine, cosine_matrix, pool
from ..schemas import ComponentScore, Corpus, Encoder, Window

Windower = Callable[[Corpus], Sequence[Window]]


class EmbeddingCosineScorer:
    """Scorer: window each corpus, encode, pool (mean/median), cosine.

    The windowing function is injected (W1-B owns windowing).
    """

    def __init__(self, encoder: Encoder, windower: Windower, pooling: Pooling = "mean") -> None:
        if pooling not in ("mean", "median"):
            raise ValueError(f"unknown pooling {pooling!r}")
        self.encoder = encoder
        self.windower = windower
        self.pooling: Pooling = pooling

    @property
    def name(self) -> str:
        return f"style_cosine_{self.encoder.name}_{self.pooling}"

    def _embed(self, corpus: Corpus) -> npt.NDArray[np.float32]:
        windows = list(self.windower(corpus))
        if not windows:
            return np.zeros((0, 0), dtype=np.float32)
        return self.encoder.encode(windows, {m.message_id: m for m in corpus.messages})

    def window_similarities(self, corpus_a: Corpus, corpus_b: Corpus) -> npt.NDArray[np.float32]:
        """Window-to-window cosine matrix (n_windows_a, n_windows_b)."""
        return cosine_matrix(self._embed(corpus_a), self._embed(corpus_b))

    def score(self, corpus_a: Corpus, corpus_b: Corpus) -> ComponentScore:
        ea = self._embed(corpus_a)
        eb = self._embed(corpus_b)
        n = int(ea.shape[0] + eb.shape[0])
        raw = None
        if ea.shape[0] and eb.shape[0]:
            raw = cosine(pool(ea, self.pooling), pool(eb, self.pooling))
        return ComponentScore(
            name=self.name,
            version=self.encoder.revision,
            raw_score=raw,
            score_semantics="uncalibrated_similarity",
            n_windows=n,
        )
