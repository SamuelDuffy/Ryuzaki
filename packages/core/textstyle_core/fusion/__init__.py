"""Score fusion (W3-A; outline 08.4): regularized logistic regression over component scores.

Fit on TRAIN pairs only (CLAUDE.md rule 2). Missing component scores (e.g. an encoder that
produced no windows) are imputed with the train mean plus a missing indicator. Features are
standardized with train statistics. The output is an uncalibrated fused score (a logit
under the TRAIN pair mix). Pass it through a ScoreCalibrator before calling it an LR.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import numpy.typing as npt
from sklearn.linear_model import LogisticRegression  # type: ignore[import-untyped]

Matrix = npt.NDArray[np.float64]


@dataclass
class LogisticFusion:
    feature_names: tuple[str, ...]
    c: float = 1.0
    """Inverse L2 regularization strength."""
    _mean: Matrix = field(default_factory=lambda: np.zeros(0))
    _std: Matrix = field(default_factory=lambda: np.zeros(0))
    _model: LogisticRegression | None = field(default=None, repr=False)

    def _design(self, x: Matrix) -> Matrix:
        if x.ndim != 2 or x.shape[1] != len(self.feature_names):
            raise ValueError(f"expected (n, {len(self.feature_names)}) features, got {x.shape}")
        missing = ~np.isfinite(x)
        filled = np.where(missing, self._mean, x)
        z = (filled - self._mean) / self._std
        return np.concatenate([z, missing.astype(np.float64)], axis=1)

    def fit(self, x: Matrix, labels: npt.ArrayLike) -> LogisticFusion:
        x = np.asarray(x, dtype=np.float64)
        y = np.asarray(labels, dtype=np.int64)
        if len(np.unique(y)) != 2:
            raise ValueError("fusion training needs both classes")
        finite = np.where(np.isfinite(x), x, np.nan)
        if np.isnan(finite).all(axis=0).any():
            raise ValueError("a feature has no finite training values")
        mean = np.nanmean(finite, axis=0)
        std = np.nanstd(finite, axis=0)
        self._mean, self._std = mean, np.where(std > 1e-12, std, 1.0)
        self._model = LogisticRegression(C=self.c, max_iter=2000)
        self._model.fit(self._design(x), y)
        return self

    def score(self, x: Matrix) -> Matrix:
        if self._model is None:
            raise RuntimeError("fusion model is not fitted")
        out = self._model.decision_function(self._design(np.asarray(x, dtype=np.float64)))
        return np.asarray(out, dtype=np.float64)

    def coefficients(self) -> dict[str, float]:
        if self._model is None:
            raise RuntimeError("fusion model is not fitted")
        names = [*self.feature_names, *(f"{n}__missing" for n in self.feature_names)]
        return {n: float(c) for n, c in zip(names, self._model.coef_[0], strict=True)}


__all__ = ["LogisticFusion"]
