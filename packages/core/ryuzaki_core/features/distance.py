"""StylometricDistance: mean standardized |difference| of aggregated features.

The per-statistic scale is fit on TRAIN corpora only (CLAUDE.md rule 2) and frozen
after one fit. The output is an uncalibrated distance (larger = less similar).
"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np

from ..schemas import ComponentScore, Corpus
from .aggregate import AggregatedFeatures, aggregate_corpus, stat_names
from .registry import REGISTRY_VERSION

# One standardized |diff| is capped so that a single statistic cannot dominate.
MAX_STANDARDIZED_DIFF = 10.0
# Scales below this are treated as constant on train data and the statistic is dropped.
MIN_SCALE = 1e-9
_IQR_TO_SIGMA = 1.349


def _robust_scale(observed: Sequence[float | None]) -> float | None:
    """IQR / 1.349 (std fallback); None when undefined or below MIN_SCALE."""
    xs = np.asarray([x for x in observed if x is not None], dtype=np.float64)
    if xs.size < 2:
        return None
    q75, q25 = np.quantile(xs, [0.75, 0.25])
    scale = float(q75 - q25) / _IQR_TO_SIGMA
    if scale < MIN_SCALE:
        scale = float(np.std(xs, ddof=1))
    return scale if np.isfinite(scale) and scale >= MIN_SCALE else None


class ScalerNotFittedError(RuntimeError):
    """Raised when a scaler is used before `fit` was called on train corpora."""


class RobustFeatureScaler:
    """Per-statistic robust scale (IQR / 1.349, std fallback) across train corpora."""

    def __init__(self) -> None:
        self._scales: dict[str, float] | None = None
        self.n_train_corpora = 0

    @property
    def is_fitted(self) -> bool:
        return self._scales is not None

    @property
    def scales(self) -> dict[str, float]:
        """Usable statistics and their scale. Dropped statistics are absent."""
        if self._scales is None:
            raise ScalerNotFittedError(
                "RobustFeatureScaler is not fitted; call fit(train_corpora) first"
            )
        return dict(self._scales)

    def fit(
        self,
        train_corpora: Sequence[Corpus],
        groups: Sequence[str] | None = None,
        min_group_size: int = 10,
    ) -> RobustFeatureScaler:
        """Fit on train corpora only. Every message must carry split == 'train'.

        With `groups` (one community label per corpus), each statistic's scale is the median
        of its robust scale within each community that has at least `min_group_size` corpora:
        the spread between members of the same community, not across everyone (X24).
        """
        if groups is not None and len(groups) != len(train_corpora):
            raise ValueError("groups must give one label per train corpus")
        if self._scales is not None:
            raise RuntimeError("scaler is frozen: it was already fitted")
        if len(train_corpora) < 2:
            raise ValueError(
                f"fit needs at least 2 train corpora to estimate scales, got {len(train_corpora)}"
            )
        for corpus in train_corpora:
            bad = sum(1 for m in corpus.messages if m.split != "train")
            if bad:
                raise ValueError(
                    f"fit accepts train data only: corpus {corpus.corpus_id!r} has {bad} "
                    "message(s) whose split is not 'train'"
                )
        aggregates = [aggregate_corpus(c) for c in train_corpora]
        if groups is None:
            members = {"all": list(range(len(aggregates)))}
        else:
            by_group: dict[str, list[int]] = {}
            for i, g in enumerate(groups):
                by_group.setdefault(g, []).append(i)
            members = {g: ix for g, ix in by_group.items() if len(ix) >= min_group_size}
            if not members:
                raise ValueError(f"no community has {min_group_size} or more train corpora")
        scales: dict[str, float] = {}
        for name in stat_names():
            per_group = [
                s
                for ix in members.values()
                if (s := _robust_scale([aggregates[i].values[name] for i in ix])) is not None
            ]
            if per_group:
                scales[name] = float(np.median(per_group))
        self._scales = scales
        self.n_train_corpora = len(train_corpora)
        return self

    def standardized_abs_diff(
        self, a: AggregatedFeatures, b: AggregatedFeatures
    ) -> dict[str, float]:
        """Capped |a - b| / scale for statistics defined in both and kept by fit."""
        out: dict[str, float] = {}
        for name, scale in self.scales.items():
            xa, xb = a.values.get(name), b.values.get(name)
            if xa is None or xb is None:
                continue
            out[name] = min(abs(xa - xb) / scale, MAX_STANDARDIZED_DIFF)
        return out


class StylometricDistance:
    """Scorer protocol implementation. raw_score is None when nothing is comparable."""

    name = "stylometric_distance"
    version = f"registry-{REGISTRY_VERSION}"

    def __init__(self, scaler: RobustFeatureScaler | None = None) -> None:
        self.scaler = scaler if scaler is not None else RobustFeatureScaler()

    def fit(self, train_corpora: Sequence[Corpus]) -> StylometricDistance:
        self.scaler.fit(train_corpora)
        return self

    def contributions(self, corpus_a: Corpus, corpus_b: Corpus) -> dict[str, float]:
        """Per-statistic standardized |diff| behind the score (model behaviour, not causal)."""
        if not self.scaler.is_fitted:
            raise ScalerNotFittedError(
                "StylometricDistance is not fitted; call fit(train_corpora) before scoring"
            )
        return self.scaler.standardized_abs_diff(
            aggregate_corpus(corpus_a), aggregate_corpus(corpus_b)
        )

    def score(self, corpus_a: Corpus, corpus_b: Corpus) -> ComponentScore:
        diffs = self.contributions(corpus_a, corpus_b)
        raw = float(np.mean(list(diffs.values()))) if diffs else None
        return ComponentScore(
            name=self.name,
            version=self.version,
            raw_score=raw,
            score_semantics="uncalibrated_distance",
            n_windows=0,  # this scorer works on whole corpora, not windows
            n_messages=len(corpus_a.messages) + len(corpus_b.messages),
        )
