"""Wire types of the acquisition recommendation routes (ER06). The shared contracts
(`AcquisitionPlan`, `AcquisitionRanking`) live in textstyle_core.schemas.acquisitions; these are
the request and response envelopes."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field
from textstyle_core.schemas.acquisitions import (
    BASIS_NOTE,
    CANDIDATES_MAX,
    COST_UNIT_MAX_CHARS,
    DECISION_NOTE,
    PLAN_HYPOTHESES_MAX,
    AcquisitionPlan,
    AcquisitionRanking,
    CandidateAcquisition,
    HypothesisPrior,
    SensitivitySweep,
)

from .transport import _In, _Out


class AcquisitionPlanIn(_In):
    """The examiner's declared inputs; the server adds the case, matrix and matrix revision and
    validates the whole plan (`AcquisitionPlan`) against the matrix before it is kept."""

    cost_unit: str = Field(min_length=1, max_length=COST_UNIT_MAX_CHARS)
    priors: list[HypothesisPrior] = Field(max_length=PLAN_HYPOTHESES_MAX)
    candidates: list[CandidateAcquisition] = Field(default_factory=list, max_length=CANDIDATES_MAX)
    sweep: SensitivitySweep = SensitivitySweep()


class AcquisitionPlanUpdate(_In):
    base_revision: int | None = Field(default=None, ge=1)
    """The plan revision the examiner edited, or None for a matrix that has no plan yet. A
    mismatch (saved from another tab or window since) is refused: 409 `acquisitions_conflict`."""
    inputs: AcquisitionPlanIn


class AcquisitionPlanOut(_Out):
    plan: AcquisitionPlan
    revision: int
    created_at: datetime
    saved_at: datetime
    matrix_revision_now: int | None
    """The matrix's revision now (None: deleted). It differs from `plan.matrix_revision` when
    the hypotheses were saved again after these inputs."""
    ranking: AcquisitionRanking
    """Computed now from `plan` alone (derived_measurement from declared probabilities)."""


class AcquisitionPlansResponse(_Out):
    observation_class: Literal["derived_measurement"] = "derived_measurement"
    basis_note: str = BASIS_NOTE
    decision_note: str = DECISION_NOTE
    plans: list[AcquisitionPlanOut]
