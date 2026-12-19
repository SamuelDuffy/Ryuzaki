"""Acquisition recommendations for information gain (examination review ER06).

Two contracts:

- `AcquisitionPlan` is what the examiner declares for one ER04 `HypothesisMatrix`: a prior
  probability for each of its hypotheses, the candidate acquisitions (each with its cost, whether
  it is authorized, and its possible outcomes with the probability of each outcome under each
  hypothesis), and the sensitivity sweep to run. Every number in it is the examiner's
  (`observation_class="examiner_assertion"`).
- `AcquisitionRanking` is computed from a plan and nothing else
  (`observation_class="derived_measurement"`, `basis="declared_probabilities"`). It ranks the
  authorized candidates by expected information gain per unit cost (`FORMULA`) and marks a
  candidate `unstable` when its rank changes anywhere in the declared sweep. No evidence, model
  or score enters the computation: "These numbers come from your declared probabilities, not
  from evidence." (`BASIS_NOTE`).

The ranking recommends nothing by itself: which acquisition to make, if any, is the examiner's
decision, and nothing is requested, run or changed because of a ranking.

Dependency-aware scoring (ER09, evidence dependency graph) is not available yet: every
candidate's outcome is treated as independent of the evidence already in the case, and the
ranking says so (`dependency_scoring="not_available"`). When ER09 lands, a candidate whose
outcome repeats or derives from existing evidence is meant to have its gain discounted there.

The schema is discipline-neutral: hypotheses, outcomes and costs are the examiner's, in any unit.
"""

from __future__ import annotations

import math
from collections import Counter
from typing import Literal

from pydantic import Field, model_validator

from .evidence import DIGEST_ID_PATTERN, EVIDENCE_CASE_ID_PATTERN, SHA256_PATTERN, _Frozen
from .hypotheses import HYPOTHESIS_ID_PATTERN, TEST_ID_PATTERN

ACQUISITION_PLAN_SCHEMA_VERSION: Literal["acquisition-plan-v1"] = "acquisition-plan-v1"
ACQUISITION_RANKING_SCHEMA_VERSION: Literal["acquisition-ranking-v1"] = "acquisition-ranking-v1"

PLAN_HYPOTHESES_MAX = 10
"""Most hypotheses a plan can carry priors for (bounds the sensitivity sweep)."""
CANDIDATES_MAX = 12
OUTCOMES_MIN = 2
OUTCOMES_MAX = 6
LABEL_MAX_CHARS = 300
COST_UNIT_MAX_CHARS = 40
COST_MAX = 1e9
DELTA_MAX = 0.5
SCORE_TIE = 1e-9
"""Scores closer than this (bits per unit of cost) share a rank."""
PROBABILITY_TOLERANCE = 1e-6
"""How far a declared distribution may sum from 1 (input rounding); it is then renormalized."""

CANDIDATE_ID_PATTERN = r"^A[1-9][0-9]?$"
OUTCOME_ID_PATTERN = r"^R[1-9]$"

FORMULA = (
    "Entropy over the hypotheses, in bits: H(p) = -sum_h p(h) log2 p(h). "
    "For candidate a with outcomes o: P(o) = sum_h p(h) P(o|h); "
    "posterior p(h|o) = p(h) P(o|h) / P(o). "
    "Expected information gain EIG(a) = H(p) - sum_o P(o) H(p(.|o)) "
    "(the mutual information between the hypothesis and the outcome). "
    "Score(a) = EIG(a) / cost(a), in bits per unit of cost. Authorized candidates are ranked "
    "by score, highest first: rank(a) = 1 + the number of candidates whose score exceeds "
    "score(a) by more than 1e-9, so equal scores share a rank."
)

ASSUMPTIONS: tuple[str, ...] = (
    "The hypotheses are mutually exclusive and exhaustive: the priors sum to 1.",
    "Each candidate's outcomes are mutually exclusive and exhaustive under every hypothesis: "
    "for each hypothesis the outcome probabilities sum to 1.",
    "Every probability is the examiner's declaration; none is estimated from the evidence.",
    "Each candidate is scored on its own, as if it were the only acquisition made next; "
    "gains of several acquisitions are not added.",
    "A candidate's outcome is treated as independent of the evidence already in the case "
    "(dependency-aware scoring, ER09, is not available).",
    "Cost is one number per candidate in the plan's single declared unit; it is not discounted "
    "or converted.",
    "Unauthorized candidates are listed but not ranked.",
)

SWEEP_DESCRIPTION = (
    "One input changed at a time. Prior sweep: each hypothesis's prior is moved up and down by "
    "the prior delta (kept within 0 and 1), and the other priors are rescaled in proportion so "
    "they still sum to 1. Likelihood sweep: for each candidate, hypothesis and outcome, that "
    "outcome's probability is moved up and down by the likelihood delta (kept within 0 and 1), "
    "and the candidate's other outcomes under that hypothesis are rescaled the same way. A "
    "candidate is unstable if its rank in any of these scenarios differs from its rank with the "
    "declared inputs."
)

BASIS_NOTE = "These numbers come from your declared probabilities, not from evidence."

DECISION_NOTE = (
    "Which acquisition to make, if any, is the examiner's decision. "
    "Nothing is requested or acted on from this ranking."
)


# -- declared inputs --------------------------------------------------------------------------


class HypothesisPrior(_Frozen):
    hypothesis_id: str = Field(pattern=HYPOTHESIS_ID_PATTERN)
    probability: float = Field(ge=0.0, le=1.0)


class OutcomeLikelihood(_Frozen):
    """P(outcome | hypothesis), as the examiner declares it."""

    hypothesis_id: str = Field(pattern=HYPOTHESIS_ID_PATTERN)
    probability: float = Field(ge=0.0, le=1.0)


class CandidateOutcome(_Frozen):
    outcome_id: str = Field(pattern=OUTCOME_ID_PATTERN)
    label: str = Field(min_length=1, max_length=LABEL_MAX_CHARS)
    likelihoods: tuple[OutcomeLikelihood, ...] = Field(max_length=PLAN_HYPOTHESES_MAX)


class CandidateAcquisition(_Frozen):
    candidate_id: str = Field(pattern=CANDIDATE_ID_PATTERN)
    statement: str = Field(min_length=1, max_length=LABEL_MAX_CHARS)
    """What would be acquired (examiner text)."""
    authorized: bool
    """Whether the examiner records this acquisition as authorized; only authorized candidates
    are ranked."""
    cost: float = Field(gt=0.0, le=COST_MAX)
    test_id: str | None = Field(default=None, pattern=TEST_ID_PATTERN)
    """The ER04 test or check this acquisition would serve, if any (must exist in the matrix)."""
    outcomes: tuple[CandidateOutcome, ...] = Field(min_length=OUTCOMES_MIN, max_length=OUTCOMES_MAX)


class SensitivitySweep(_Frozen):
    prior_delta: float = Field(default=0.1, ge=0.0, le=DELTA_MAX)
    likelihood_delta: float = Field(default=0.1, ge=0.0, le=DELTA_MAX)


def _sums_to_one(values: list[float]) -> bool:
    return abs(math.fsum(values) - 1.0) <= PROBABILITY_TOLERANCE


def _repeated(ids: list[str]) -> str | None:
    dup = sorted(i for i, n in Counter(ids).items() if n > 1)
    return dup[0] if dup else None


class AcquisitionPlan(_Frozen):
    """The examiner's declared inputs for one hypothesis matrix (module docstring)."""

    schema_version: Literal["acquisition-plan-v1"] = ACQUISITION_PLAN_SCHEMA_VERSION
    case_id: str = Field(pattern=EVIDENCE_CASE_ID_PATTERN)
    matrix_id: str = Field(pattern=DIGEST_ID_PATTERN)
    matrix_revision: int = Field(ge=1)
    """The hypothesis matrix's revision when these inputs were saved."""
    observation_class: Literal["examiner_assertion"] = "examiner_assertion"
    cost_unit: str = Field(min_length=1, max_length=COST_UNIT_MAX_CHARS)
    priors: tuple[HypothesisPrior, ...] = Field(max_length=PLAN_HYPOTHESES_MAX)
    candidates: tuple[CandidateAcquisition, ...] = Field(max_length=CANDIDATES_MAX)
    sweep: SensitivitySweep = SensitivitySweep()

    def hypothesis_ids(self) -> list[str]:
        return [p.hypothesis_id for p in self.priors]

    @model_validator(mode="after")
    def _consistent(self) -> AcquisitionPlan:
        hids = self.hypothesis_ids()
        if dup := _repeated(hids):
            raise ValueError(f"the priors state {dup} more than once")
        if hids and not _sums_to_one([p.probability for p in self.priors]):
            raise ValueError("the priors do not sum to 1")
        if dup := _repeated([c.candidate_id for c in self.candidates]):
            raise ValueError(f"duplicate candidate id {dup}")
        for c in self.candidates:
            cid = c.candidate_id
            if dup := _repeated([o.outcome_id for o in c.outcomes]):
                raise ValueError(f"{cid} has duplicate outcome id {dup}")
            for o in c.outcomes:
                named = [x.hypothesis_id for x in o.likelihoods]
                if sorted(named) != sorted(hids):
                    raise ValueError(
                        f"{cid} {o.outcome_id} needs one probability for each hypothesis"
                    )
            for h in hids:
                row = [
                    x.probability for o in c.outcomes for x in o.likelihoods if x.hypothesis_id == h
                ]
                if not _sums_to_one(row):
                    raise ValueError(f"{cid}: the outcome probabilities under {h} do not sum to 1")
        return self


# -- computed ranking -------------------------------------------------------------------------

Stability = Literal["stable", "unstable", "not_assessed"]
"""`not_assessed`: the candidate is not ranked, or the sweep has no scenario (both deltas 0)."""

RankingStatus = Literal["ready", "inconclusive"]
RankingReason = Literal[
    "fewer_than_two_hypotheses",
    "no_authorized_candidates",
    "no_uncertainty",
    "hypotheses_changed",
    "matrix_deleted",
]
"""Why there is no ranking: fewer than two hypotheses have priors; no candidate is authorized;
the priors put all probability on one hypothesis (nothing to gain); the matrix's hypotheses are
no longer the ones the priors name; or the matrix was deleted."""


class OutcomeProbability(_Frozen):
    outcome_id: str = Field(pattern=OUTCOME_ID_PATTERN)
    probability: float = Field(ge=0.0, le=1.0)
    """P(o) = sum_h p(h) P(o|h), from the declared inputs."""


class CandidateScore(_Frozen):
    candidate_id: str = Field(pattern=CANDIDATE_ID_PATTERN)
    authorized: bool
    cost: float
    expected_information_gain_bits: float | None = None
    """EIG in bits (`FORMULA`); None when the ranking is inconclusive."""
    gain_per_cost: float | None = None
    """Bits per unit of the plan's `cost_unit`."""
    rank: int | None = None
    """1 is the highest score; None for an unauthorized candidate or an inconclusive ranking."""
    outcome_probabilities: tuple[OutcomeProbability, ...] = ()
    stability: Stability = "not_assessed"
    rank_min: int | None = None
    rank_max: int | None = None
    """The best and worst rank across the declared inputs and every sweep scenario."""
    scenarios_changed: int = 0
    """How many sweep scenarios gave this candidate a different rank."""
    first_change: str | None = Field(default=None, max_length=60)
    """The first such scenario, by ids only (for example `prior H2 +0.1`)."""


class AcquisitionRanking(_Frozen):
    schema_version: Literal["acquisition-ranking-v1"] = ACQUISITION_RANKING_SCHEMA_VERSION
    case_id: str = Field(pattern=EVIDENCE_CASE_ID_PATTERN)
    matrix_id: str = Field(pattern=DIGEST_ID_PATTERN)
    plan_revision: int = Field(ge=1)
    plan_sha256: str = Field(pattern=SHA256_PATTERN)
    """SHA-256 of the canonical JSON of the plan the ranking was computed from."""
    observation_class: Literal["derived_measurement"] = "derived_measurement"
    basis: Literal["declared_probabilities"] = "declared_probabilities"
    basis_note: str = BASIS_NOTE
    decision_note: str = DECISION_NOTE
    status: RankingStatus
    reasons: tuple[RankingReason, ...] = ()
    formula: str = FORMULA
    assumptions: tuple[str, ...] = ASSUMPTIONS
    sweep: SensitivitySweep
    sweep_description: str = SWEEP_DESCRIPTION
    scenarios: int = Field(default=0, ge=0)
    """How many sweep scenarios were computed (inputs that a delta could not move are skipped)."""
    dependency_scoring: Literal["not_available"] = "not_available"
    """ER09 is not available: no candidate is discounted for depending on existing evidence."""
    prior_entropy_bits: float | None = None
    cost_unit: str
    candidates: tuple[CandidateScore, ...] = ()

    @model_validator(mode="after")
    def _check(self) -> AcquisitionRanking:
        if self.status == "ready" and self.reasons:
            raise ValueError("a ready ranking carries no reasons")
        if self.status != "ready" and not self.reasons:
            raise ValueError("an inconclusive ranking says why")
        return self
