"""StyleDiffLR: a supervised "difference vector + logistic regression" verifier.

Replicates the recipe of Weerasinghe et al. (PAN 2021, 3rd of 10 teams, AUC 0.972 on the
fanfiction test set; docs/references/pan_strategies.md): represent a PAIR by the absolute
per-feature differences of the two sides' style profiles and let a logistic regression learn
which differences matter, instead of averaging all differences equally (E1 stylometry).

Pair features:
- the per-statistic standardized |diff| of the 41-feature stylometric registry
  (StylometricDistance.contributions; scaler fit on train corpora);
- |v_a - v_b| of L2-normalised character 1-3-gram TF-IDF profiles (top-k n-grams, fit on train).
Training pairs are sampled from TRAIN authors only (CLAUDE.md rule 2): same-author pairs are two
disjoint message samples of one author; different-author pairs are samples of two authors.
Output: the logistic-regression log-odds, an UNCALIBRATED similarity (higher = more alike).
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence

import numpy as np
import numpy.typing as npt
from sklearn.feature_extraction.text import TfidfVectorizer  # type: ignore[import-untyped]
from sklearn.linear_model import LogisticRegression  # type: ignore[import-untyped]

from ..features import StylometricDistance
from ..schemas import ComponentScore, Corpus, Message

DIFF_LR_VERSION = "diff-lr-1"


class StyleDiffLR:
    name = "style_diff_lr"
    version = DIFF_LR_VERSION

    def __init__(
        self,
        *,
        max_ngram_features: int = 3000,
        pairs_per_class: int = 2000,
        sizes: Sequence[int] = (5, 10, 25),
        seed: int = 0,
    ) -> None:
        self.max_ngram_features = max_ngram_features
        self.pairs_per_class = pairs_per_class
        self.sizes = tuple(sizes)
        self.seed = seed
        self._stylo = StylometricDistance()
        self._vec: TfidfVectorizer | None = None
        self._stat_order: list[str] = []
        self._clf: LogisticRegression | None = None

    # ---- features
    def _profile(self, corpus: Corpus) -> npt.NDArray[np.float64]:
        assert self._vec is not None
        v = self._vec.transform(["\n".join(m.text for m in corpus.messages)]).toarray()[0]
        n = float(np.linalg.norm(v))
        return np.asarray(v / n if n > 0 else v, dtype=np.float64)

    def _pair_features(self, a: Corpus, b: Corpus) -> npt.NDArray[np.float64]:
        contrib = self._stylo.contributions(a, b)
        stylo = np.array([contrib.get(k, 0.0) for k in self._stat_order], dtype=np.float64)
        ngram = np.abs(self._profile(a) - self._profile(b))
        return np.concatenate([stylo, ngram])

    # ---- fit
    def fit(self, train: Sequence[Message], source: str = "train") -> StyleDiffLR:
        by_author: dict[str, list[Message]] = defaultdict(list)
        for m in train:
            by_author[m.author_id].append(m)
        authors = sorted(a for a, ms in by_author.items() if len(ms) >= 2 * min(self.sizes))
        if len(authors) < 4:
            raise ValueError("StyleDiffLR needs at least 4 train authors with enough messages")

        def corpus(msgs: Sequence[Message], cid: str) -> Corpus:
            return Corpus(
                corpus_id=cid, author_slot="A", messages=tuple(msgs), source_dataset=source
            )

        full = [
            corpus(sorted(by_author[a], key=lambda m: m.message_id), f"train/{a}") for a in authors
        ]
        self._stylo.fit(full)
        self._stat_order = sorted(self._stylo.scaler.scales)
        self._vec = TfidfVectorizer(
            analyzer="char",
            ngram_range=(1, 3),
            max_features=self.max_ngram_features,
            sublinear_tf=True,
            lowercase=False,
        ).fit(["\n".join(m.text for m in by_author[a]) for a in authors])

        rng = np.random.default_rng(self.seed)
        x: list[npt.NDArray[np.float64]] = []
        y: list[int] = []
        for i in range(self.pairs_per_class):
            k = int(rng.choice(self.sizes))
            a = authors[int(rng.integers(len(authors)))]
            ms = by_author[a]
            if len(ms) >= 2 * k:  # positive: two disjoint samples of one author
                idx = rng.permutation(len(ms))
                x.append(
                    self._pair_features(
                        corpus([ms[j] for j in idx[:k]], f"p{i}a"),
                        corpus([ms[j] for j in idx[k : 2 * k]], f"p{i}b"),
                    )
                )
                y.append(1)
            b = authors[int(rng.integers(len(authors)))]
            if b != a and len(by_author[b]) >= k and len(ms) >= k:  # negative
                sa = [ms[j] for j in rng.permutation(len(ms))[:k]]
                sb = [by_author[b][j] for j in rng.permutation(len(by_author[b]))[:k]]
                x.append(self._pair_features(corpus(sa, f"n{i}a"), corpus(sb, f"n{i}b")))
                y.append(0)
        self._clf = LogisticRegression(C=1.0, max_iter=3000, class_weight="balanced")
        self._clf.fit(np.vstack(x), np.array(y))
        return self

    def score(self, corpus_a: Corpus, corpus_b: Corpus) -> ComponentScore:
        if self._clf is None:
            raise RuntimeError("StyleDiffLR is not fitted; call fit(train_messages) first")
        f = self._pair_features(corpus_a, corpus_b).reshape(1, -1)
        logit = float(self._clf.decision_function(f)[0])
        return ComponentScore(
            name=self.name,
            version=self.version,
            raw_score=logit,
            score_semantics="uncalibrated_similarity",
            n_windows=0,
            n_messages=len(corpus_a.messages) + len(corpus_b.messages),
        )
