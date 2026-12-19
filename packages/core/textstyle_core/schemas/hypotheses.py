"""Competing hypothesis matrix (examination review ER04).

A `HypothesisMatrix` is one examiner question (for example "why do E1 and E8 disagree about
the time of the gate event?") with the examiner's competing hypotheses, the observations
those hypotheses predict or that were made, how each observation relates to each hypothesis,
the tests not yet done, and the uncertainties the examiner records.

Every entry is an examiner assertion (`observation_class="examiner_assertion"`): nothing here
is computed, scored, weighted or ranked. The code only validates that the entries are
consistent with each other:

- ids are unique within their kind and every cross-reference names an entry that exists;
- each observation states at most one expectation per hypothesis;
- an observation the examiner calls `shared` has the same expectation under at least two
  hypotheses (and no differing one); one called `discriminating` has differing expectations
  under at least two hypotheses. `unassigned` is not checked;
- every source is an `ArtifactRef` of this matrix's case.

The schema is discipline-neutral: hypotheses, observations and tests are statements with
typed links to evidence (`ArtifactRef`, any kind: message, record, image, page, video frame,
audio range, whole exhibit). Later consumers read the same contract: ER02 (opposing expert)
pairs objections with these observations and tests; ER06 (acquisition ranking) takes the
hypotheses and the tests' expected outcomes and adds its own costs and probabilities in its
own contract. Neither adds fields here.

The statements are examiner text. They are kept in case storage and in an export the examiner
selects, never in logs or the audit trail (which records ids, counts and hashes only).
"""

from __future__ import annotations

from collections import Counter
from typing import Literal

from pydantic import Field, model_validator

from .artifacts import ArtifactRef
from .evidence import DIGEST_ID_PATTERN, EVIDENCE_CASE_ID_PATTERN, _Frozen

HYPOTHESIS_SCHEMA_VERSION: Literal["hypothesis-matrix-v1"] = "hypothesis-matrix-v1"

STATEMENT_MAX_CHARS = 2000
QUESTION_MAX_CHARS = 300
ENTRIES_MAX = 50
"""Most entries of one kind (hypotheses, observations, tests, uncertainties) in a matrix."""
SOURCES_MAX = 50
"""Most source references on one entry."""

HYPOTHESIS_ID_PATTERN = r"^H[1-9][0-9]{0,2}$"
OBSERVATION_ID_PATTERN = r"^O[1-9][0-9]{0,2}$"
TEST_ID_PATTERN = r"^T[1-9][0-9]{0,2}$"
UNCERTAINTY_ID_PATTERN = r"^U[1-9][0-9]{0,2}$"
ENTRY_ID_PATTERN = r"^[HOTU][1-9][0-9]{0,2}$"

Expectation = Literal["expected", "not_expected", "indifferent"]
"""What a hypothesis predicts about an observation, as the examiner states it: the observation
is expected if the hypothesis is true, not expected, or the hypothesis says nothing either way.
A hypothesis with no entry for an observation has not been assessed against it."""

ObservationRole = Literal["shared", "discriminating", "unassigned"]
"""The examiner's reading of an observation across the hypotheses (validated, module docstring)."""

ObservationStatus = Literal["observed", "predicted"]
"""`observed`: the examiner made it in the evidence. `predicted`: a hypothesis predicts it and it
has not been looked for or found yet."""

TestStatus = Literal["pending", "done", "not_possible"]


class HypothesisExpectation(_Frozen):
    hypothesis_id: str = Field(pattern=HYPOTHESIS_ID_PATTERN)
    expectation: Expectation


class ExpectedOutcome(_Frozen):
    """What a hypothesis predicts a test will show (examiner text)."""

    hypothesis_id: str = Field(pattern=HYPOTHESIS_ID_PATTERN)
    outcome: str = Field(min_length=1, max_length=STATEMENT_MAX_CHARS)


class Hypothesis(_Frozen):
    hypothesis_id: str = Field(pattern=HYPOTHESIS_ID_PATTERN)
    statement: str = Field(min_length=1, max_length=STATEMENT_MAX_CHARS)


class Observation(_Frozen):
    observation_id: str = Field(pattern=OBSERVATION_ID_PATTERN)
    statement: str = Field(min_length=1, max_length=STATEMENT_MAX_CHARS)
    status: ObservationStatus
    role: ObservationRole
    expectations: tuple[HypothesisExpectation, ...] = Field(default=(), max_length=ENTRIES_MAX)
    sources: tuple[ArtifactRef, ...] = Field(default=(), max_length=SOURCES_MAX)
    """Where in the evidence the examiner made the observation."""

    def check(self) -> None:
        """The role rule (module docstring); run by `HypothesisMatrix`, so a request carrying
        an inconsistent entry is refused as unusable contents (422), not as malformed."""
        oid = self.observation_id
        if _repeated([e.hypothesis_id for e in self.expectations]):
            raise ValueError(f"{oid} states a hypothesis more than once")
        values = {e.expectation for e in self.expectations}
        if self.role == "shared" and (len(values) != 1 or len(self.expectations) < 2):
            raise ValueError(
                f"{oid} is shared: it needs the same expectation under at least two "
                "hypotheses and no differing one"
            )
        if self.role == "discriminating" and len(values) < 2:
            raise ValueError(
                f"{oid} is discriminating: it needs differing expectations under at least "
                "two hypotheses"
            )


class MissingTest(_Frozen):
    """A test or check not yet done (or done, or not possible), the hypotheses it bears on and
    what each of them predicts it will show."""

    test_id: str = Field(pattern=TEST_ID_PATTERN)
    statement: str = Field(min_length=1, max_length=STATEMENT_MAX_CHARS)
    status: TestStatus
    hypothesis_ids: tuple[str, ...] = Field(default=(), max_length=ENTRIES_MAX)
    """The hypotheses the test bears on (each id matches `HYPOTHESIS_ID_PATTERN`)."""
    expected_outcomes: tuple[ExpectedOutcome, ...] = Field(default=(), max_length=ENTRIES_MAX)
    sources: tuple[ArtifactRef, ...] = Field(default=(), max_length=SOURCES_MAX)
    """The evidence the test would be run on."""

    def check(self) -> None:
        """Each hypothesis once, and outcomes only for listed hypotheses (run by the matrix)."""
        if _repeated(list(self.hypothesis_ids)):
            raise ValueError(f"{self.test_id} names a hypothesis more than once")
        outcome_ids = [x.hypothesis_id for x in self.expected_outcomes]
        if _repeated(outcome_ids):
            raise ValueError(f"{self.test_id} states an outcome twice for one hypothesis")
        stray = sorted(set(outcome_ids) - set(self.hypothesis_ids))
        if stray:
            raise ValueError(f"{self.test_id} states an outcome for {stray[0]}, not listed")


class Uncertainty(_Frozen):
    uncertainty_id: str = Field(pattern=UNCERTAINTY_ID_PATTERN)
    statement: str = Field(min_length=1, max_length=STATEMENT_MAX_CHARS)
    applies_to: tuple[str, ...] = Field(default=(), max_length=4 * ENTRIES_MAX)
    """Ids of the hypotheses, observations or tests it concerns (empty: the whole question)."""


def _repeated(ids: list[str]) -> bool:
    return len(set(ids)) != len(ids)


class HypothesisMatrix(_Frozen):
    schema_version: Literal["hypothesis-matrix-v1"] = HYPOTHESIS_SCHEMA_VERSION
    case_id: str = Field(pattern=EVIDENCE_CASE_ID_PATTERN)
    matrix_id: str = Field(pattern=DIGEST_ID_PATTERN)
    observation_class: Literal["examiner_assertion"] = "examiner_assertion"
    question: str = Field(min_length=1, max_length=QUESTION_MAX_CHARS)
    hypotheses: tuple[Hypothesis, ...] = Field(default=(), max_length=ENTRIES_MAX)
    observations: tuple[Observation, ...] = Field(default=(), max_length=ENTRIES_MAX)
    tests: tuple[MissingTest, ...] = Field(default=(), max_length=ENTRIES_MAX)
    uncertainties: tuple[Uncertainty, ...] = Field(default=(), max_length=ENTRIES_MAX)

    def sources(self) -> list[ArtifactRef]:
        """Every source reference, observations first, in entry order."""
        return [r for o in self.observations for r in o.sources] + [
            r for t in self.tests for r in t.sources
        ]

    @model_validator(mode="after")
    def _consistent(self) -> HypothesisMatrix:
        ids = (
            [h.hypothesis_id for h in self.hypotheses]
            + [o.observation_id for o in self.observations]
            + [t.test_id for t in self.tests]
            + [u.uncertainty_id for u in self.uncertainties]
        )
        dup = sorted(i for i, n in Counter(ids).items() if n > 1)
        if dup:
            raise ValueError(f"duplicate entry id {dup[0]}")
        for o in self.observations:
            o.check()
        for t in self.tests:
            t.check()
        hyp = {h.hypothesis_id for h in self.hypotheses}
        named = [
            (o.observation_id, e.hypothesis_id) for o in self.observations for e in o.expectations
        ]
        named += [(t.test_id, h) for t in self.tests for h in t.hypothesis_ids]
        for owner, hid in named:
            if hid not in hyp:
                raise ValueError(f"{owner} names unknown hypothesis {hid}")
        targets = set(ids) - {u.uncertainty_id for u in self.uncertainties}
        for u in self.uncertainties:
            for x in u.applies_to:
                if x not in targets:
                    raise ValueError(f"{u.uncertainty_id} applies to unknown entry {x}")
        if any(r.case_id != self.case_id for r in self.sources()):
            raise ValueError("a source reference belongs to another case")
        return self
