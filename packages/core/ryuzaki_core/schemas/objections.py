"""Examiner review objections (examination review ER02: the virtual opposing expert).

An `Objection` is a challenge an opposing expert could raise against what the case records. It
is proposed by a fixed rule over a record that exists in the case (`basis`: a hypothesis matrix
entry, an analysis result, a comparison), never by a language model, and it states:

- `grounds`: the evidence it cites (`exhibits`, `ArtifactRef`s that must resolve in this case)
  and/or a stated method limitation (`limitation`, the analysed method's own recorded code);
  at least one of the two is always present;
- `proposed_test`: a concrete test or check that could resolve it.

The examiner decides each one (`ObjectionReview`): accept it, edit it (its statement, test or
cited exhibits), or dismiss it, always with a reason. Proposals are review prompts
(`observation_class="review_prompt"`): they say what an opposing expert could ask, not what
the evidence shows, and nothing here is scored or weighted.

Identity: `objection_id` is the digest of the case, the rule and `subject` (the stable ids the
rule is about, for example `("E1", "E3")` for a shared source, or a matrix id and entry id), so
the same challenge keeps its id and its decision when the case is reviewed again, while its
counts in `statement` follow the current records.

The format is discipline-neutral: rules for a new method add `ObjectionRule` values and
emit the same contract. Statements carry ids, codes and counts only, never message text.
"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import Field, model_validator

from .artifacts import ArtifactRef
from .evidence import DIGEST_ID_PATTERN, EVIDENCE_CASE_ID_PATTERN, _Frozen, digest_id

OBJECTION_SCHEMA_VERSION: Literal["objection-v1"] = "objection-v1"

STATEMENT_MAX_CHARS = 2000
REASON_MAX_CHARS = 2000
EXHIBITS_MAX = 12
"""Most cited exhibits on one objection."""
CODE_PATTERN = r"^[a-z][a-z0-9_]{0,59}$"
SUBJECT_PART_PATTERN = r"^[A-Za-z0-9_.:+-]{1,80}$"
RECORD_ID_PATTERN = r"^[A-Za-z0-9_-]{1,80}$"

ObjectionRule = Literal[
    # ER04 hypothesis matrices
    "observation_shared_by_all",
    "test_pending",
    "uncertainty_open",
    # comparisons kept with the case
    "comparison_condition_not_validated",
    # case-wide observed facts and measurements
    "times_assumed",
    "coverage_not_declared",
    "shared_source_reuse",
    "reuse_partial_recall",
    # a style-change scan the examiner names
    "style_change_confound",
    "style_change_confounds_not_measured",
]

BasisKind = Literal["hypothesis_entry", "analysis_result", "comparison"]

ObjectionState = Literal["proposed", "accepted", "edited", "dismissed"]
"""`proposed`: no decision yet. The other three are the examiner's decisions."""


class ObjectionBasis(_Frozen):
    """The case record the rule read: what the objection is raised against."""

    kind: BasisKind
    feature: str = Field(pattern=CODE_PATTERN)
    """`hypothesis_matrix`, `comparison`, or the analysis result's `feature`."""
    record_id: str = Field(pattern=RECORD_ID_PATTERN)
    """The matrix id, the comparison's job id, or the analysis result's `result_id`."""
    record_revision: int | None = Field(default=None, ge=1)
    """The matrix revision read (hypothesis entries)."""
    entry_id: str | None = Field(default=None, pattern=r"^[HOTU][1-9][0-9]{0,2}$")
    """The matrix entry (hypothesis entries)."""
    code: str = Field(pattern=CODE_PATTERN)
    """The recorded code the rule read, as the record states it (for example `shared`,
    `pending`, `time_gap`, `timestamp_assumed`, `partial_recall`, `length`)."""

    @model_validator(mode="after")
    def _check(self) -> ObjectionBasis:
        entry = self.kind == "hypothesis_entry"
        if entry != (self.entry_id is not None) or entry != (self.record_revision is not None):
            raise ValueError("a hypothesis entry basis names its entry and revision, only it")
        return self


class MethodLimitation(_Frozen):
    """A limitation the analysed method records about itself (its own code)."""

    method: str = Field(pattern=CODE_PATTERN)
    code: str = Field(pattern=CODE_PATTERN)
    statement: str = Field(min_length=1, max_length=STATEMENT_MAX_CHARS)


class Objection(_Frozen):
    schema_version: Literal["objection-v1"] = OBJECTION_SCHEMA_VERSION
    objection_id: str = Field(pattern=DIGEST_ID_PATTERN)
    case_id: str = Field(pattern=EVIDENCE_CASE_ID_PATTERN)
    observation_class: Literal["review_prompt"] = "review_prompt"
    rule: ObjectionRule
    rules_revision: str = Field(min_length=1, max_length=20)
    subject: tuple[str, ...] = Field(min_length=1, max_length=12)
    """Stable ids the rule is about (each matches `SUBJECT_PART_PATTERN`)."""
    statement: str = Field(min_length=1, max_length=STATEMENT_MAX_CHARS)
    basis: ObjectionBasis
    exhibits: tuple[ArtifactRef, ...] = Field(default=(), max_length=EXHIBITS_MAX)
    limitation: MethodLimitation | None = None
    proposed_test: str = Field(min_length=1, max_length=STATEMENT_MAX_CHARS)

    @staticmethod
    def compute_id(case_id: str, rule: str, subject: tuple[str, ...]) -> str:
        return digest_id({"case_id": case_id, "rule": rule, "subject": list(subject)})

    @model_validator(mode="after")
    def _check(self) -> Objection:
        if any(not re.match(SUBJECT_PART_PATTERN, s) for s in self.subject):
            raise ValueError("a subject part is an id or code")
        if self.objection_id != self.compute_id(self.case_id, self.rule, self.subject):
            raise ValueError("objection_id does not match the case, rule and subject")
        if not self.exhibits and self.limitation is None:
            raise ValueError("an objection cites an exhibit or states a method limitation")
        check_exhibits(self.case_id, self.exhibits)
        return self


def check_exhibits(case_id: str, exhibits: tuple[ArtifactRef, ...]) -> None:
    if any(r.case_id != case_id for r in exhibits):
        raise ValueError("a cited exhibit belongs to another case")
    ids = [r.artifact_id() for r in exhibits]
    if len(set(ids)) != len(ids):
        raise ValueError("an exhibit is cited twice")


class ObjectionReview(_Frozen):
    """The examiner's decision on one objection. Edits replace the proposal's statement, test
    or cited exhibits for this case; the proposal itself is kept as the rule produced it."""

    state: ObjectionState = "proposed"
    reason: str | None = Field(default=None, min_length=1, max_length=REASON_MAX_CHARS)
    statement: str | None = Field(default=None, min_length=1, max_length=STATEMENT_MAX_CHARS)
    proposed_test: str | None = Field(default=None, min_length=1, max_length=STATEMENT_MAX_CHARS)
    exhibits: tuple[ArtifactRef, ...] | None = Field(default=None, max_length=EXHIBITS_MAX)

    @model_validator(mode="after")
    def _check(self) -> ObjectionReview:
        edits = (self.statement, self.proposed_test, self.exhibits)
        if (self.state == "proposed") != (self.reason is None):
            raise ValueError("a decision states its reason; an open proposal has none")
        if self.state == "edited" and all(x is None for x in edits):
            raise ValueError("an edit changes the statement, the test or the cited exhibits")
        if self.state != "edited" and any(x is not None for x in edits):
            raise ValueError("only an edit changes the objection")
        return self
