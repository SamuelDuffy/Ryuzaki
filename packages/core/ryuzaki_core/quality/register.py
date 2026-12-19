"""Register / genre gate: is the known writing the same KIND of writing as the questioned text?

Motivation (X7, X9, PAN 2023): when known and questioned texts come from different registers
(e.g. encyclopedic prose vs talk-page chat, essay vs email), authorship scores fall to or below
chance, and a true author tends to be reported as INCONSISTENT. The policy should answer
INCONCLUSIVE instead (CLAUDE.md rule 6). This is an out-of-distribution gate for
non-responses, in the spirit of O2D2 (PAN 2021 winner).

RegisterGate is a character n-gram + logistic-regression classifier over message WINDOWS
(several messages joined). `mismatch(known, questioned)` compares the two sides' predicted
register distributions. Placeholder tokens inserted by corpus anonymisation ("<DATE>",
"@user") are removed before featurising so the gate learns register, not corpus artefacts.
Trained only on train-split (or explicitly held-out) authors; see scripts/register_gate.py.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field

import numpy as np
import numpy.typing as npt
from sklearn.feature_extraction.text import TfidfVectorizer  # type: ignore[import-untyped]
from sklearn.linear_model import LogisticRegression  # type: ignore[import-untyped]

REGISTER_GATE_VERSION = "register-gate-1"
_ARTEFACT = re.compile(r"<[A-Z_]{2,12}>|@user\b")


def window_text(messages: Sequence[str]) -> str:
    return "\n".join(_ARTEFACT.sub(" ", m) for m in messages)


@dataclass(frozen=True)
class RegisterCheck:
    known_register: str
    questioned_register: str
    known_confidence: float
    questioned_confidence: float
    distance: float
    """Total-variation distance between the two predicted register distributions (0..1)."""
    mismatch: bool


@dataclass
class RegisterGate:
    """Fit on labelled windows, then compare two message collections.

    A mismatch is declared when the total-variation distance between the two sides'
    predicted register distributions is >= `threshold` (chosen on held-out data)."""

    threshold: float = 0.5
    max_features: int = 50_000
    _vec: TfidfVectorizer | None = field(default=None, repr=False)
    _clf: LogisticRegression | None = field(default=None, repr=False)

    def fit(self, windows: Sequence[Sequence[str]], labels: Sequence[str]) -> RegisterGate:
        if len(windows) != len(labels) or len(set(labels)) < 2:
            raise ValueError("need aligned windows/labels with at least two registers")
        self._vec = TfidfVectorizer(
            analyzer="char_wb",
            ngram_range=(1, 4),
            min_df=3,
            max_features=self.max_features,
            sublinear_tf=True,
            lowercase=False,
        )
        x = self._vec.fit_transform([window_text(w) for w in windows])
        self._clf = LogisticRegression(max_iter=2000, C=4.0, class_weight="balanced")
        self._clf.fit(x, list(labels))
        return self

    @property
    def classes(self) -> list[str]:
        if self._clf is None:
            raise RuntimeError("gate is not fitted")
        return [str(c) for c in self._clf.classes_]

    def predict_proba(self, windows: Sequence[Sequence[str]]) -> npt.NDArray[np.float64]:
        if self._vec is None or self._clf is None:
            raise RuntimeError("gate is not fitted")
        x = self._vec.transform([window_text(w) for w in windows])
        return np.asarray(self._clf.predict_proba(x), dtype=np.float64)

    def check(self, known: Sequence[str], questioned: Sequence[str]) -> RegisterCheck:
        pk, pq = self.predict_proba([known, questioned])
        dist = float(0.5 * np.abs(pk - pq).sum())
        cls = self.classes
        return RegisterCheck(
            known_register=cls[int(pk.argmax())],
            questioned_register=cls[int(pq.argmax())],
            known_confidence=float(pk.max()),
            questioned_confidence=float(pq.max()),
            distance=dist,
            mismatch=dist >= self.threshold,
        )
