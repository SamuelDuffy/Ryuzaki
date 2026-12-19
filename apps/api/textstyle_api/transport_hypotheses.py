"""Wire types of the hypothesis matrix routes (ER04). The shared contract (`HypothesisMatrix`
and its entries) lives in textstyle_core.schemas.hypotheses; these are the request and
response envelopes."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field
from textstyle_core.schemas.hypotheses import (
    ENTRIES_MAX,
    QUESTION_MAX_CHARS,
    Hypothesis,
    HypothesisMatrix,
    MissingTest,
    Observation,
    Uncertainty,
)

from .transport import HypothesisSourceStatus as HypothesisSourceStatus
from .transport import _In, _Out

MATRICES_MAX = 20
"""Most hypothesis matrices (examiner questions) kept with one case."""


class HypothesisMatrixIn(_In):
    """The examiner's entries; the server adds the case and matrix ids and validates the
    whole matrix (`HypothesisMatrix`) before it is kept."""

    question: str = Field(min_length=1, max_length=QUESTION_MAX_CHARS)
    hypotheses: list[Hypothesis] = Field(default_factory=list, max_length=ENTRIES_MAX)
    observations: list[Observation] = Field(default_factory=list, max_length=ENTRIES_MAX)
    tests: list[MissingTest] = Field(default_factory=list, max_length=ENTRIES_MAX)
    uncertainties: list[Uncertainty] = Field(default_factory=list, max_length=ENTRIES_MAX)


class HypothesisMatrixUpdate(_In):
    base_revision: int = Field(ge=1)
    """The revision the examiner edited: refused (409 `hypotheses_conflict`) if it was saved
    again since, from another tab or window."""
    matrix: HypothesisMatrixIn


class HypothesisMatrixOut(_Out):
    matrix: HypothesisMatrix
    revision: int
    created_at: datetime
    saved_at: datetime
    sources: list[HypothesisSourceStatus]
    """Each distinct source reference once, in first-use order, with its current status."""


class HypothesisMatricesResponse(_Out):
    observation_class: Literal["examiner_assertion"] = "examiner_assertion"
    """Every entry is the examiner's assertion; nothing here is computed or scored."""
    matrices: list[HypothesisMatrixOut]
