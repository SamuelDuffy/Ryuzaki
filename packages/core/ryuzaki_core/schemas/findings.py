"""Case findings (case-first redesign: Findings and Reports).

A `CaseFinding` is one investigator statement about the case with the source references that
support it, the investigator's rationale and the uncertainty they record, and any question that
remains open. It is the examiner's assertion (`observation_class="examiner_assertion"`):
nothing here is computed, scored or inferred, and the code only checks that every reference
belongs to this finding's case and that none is repeated.

A finding may record that it started from an agent-drafted lead the reviewer verified and
promoted (AI-3, `from_lead_review`). That is provenance only: the statement is the
investigator's own, written after the review, and the API accepts the link only for a promoted
review.

The statements are examiner text. They are kept in case storage and in a report document the
examiner downloads, never in logs or the audit trail (which records ids, counts and hashes).
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from .artifacts import ArtifactRef
from .evidence import DIGEST_ID_PATTERN, EVIDENCE_CASE_ID_PATTERN, _Frozen

FINDING_SCHEMA_VERSION: Literal["case-finding-v1"] = "case-finding-v1"

STATEMENT_MAX_CHARS = 2000
RATIONALE_MAX_CHARS = 4000
REFS_MAX = 50
"""Most supporting references on one finding."""


class CaseFinding(_Frozen):
    schema_version: Literal["case-finding-v1"] = FINDING_SCHEMA_VERSION
    case_id: str = Field(pattern=EVIDENCE_CASE_ID_PATTERN)
    finding_id: str = Field(pattern=DIGEST_ID_PATTERN)
    observation_class: Literal["examiner_assertion"] = "examiner_assertion"
    statement: str = Field(min_length=1, max_length=STATEMENT_MAX_CHARS)
    """What the investigator states the evidence shows."""
    rationale: str = Field(min_length=1, max_length=RATIONALE_MAX_CHARS)
    """Why the references support the statement."""
    uncertainty: str = Field(min_length=1, max_length=STATEMENT_MAX_CHARS)
    """What limits the statement: alternatives not excluded, gaps, assumptions."""
    open_questions: str = Field(default="", max_length=STATEMENT_MAX_CHARS)
    """Any question that remains (may be empty)."""
    refs: list[ArtifactRef] = Field(min_length=1, max_length=REFS_MAX)
    """The supporting source references, in the investigator's order."""
    from_lead_review: str | None = Field(default=None, pattern=DIGEST_ID_PATTERN)
    """The promoted lead review (AI-3) this finding started from, if any."""

    @model_validator(mode="after")
    def _consistent(self) -> CaseFinding:
        seen: set[str] = set()
        for r in self.refs:
            if r.case_id != self.case_id:
                raise ValueError("a reference belongs to another case")
            aid = r.artifact_id()
            if aid in seen:
                raise ValueError("a reference is listed twice")
            seen.add(aid)
        if self.statement.strip() == "" or self.rationale.strip() == "":
            raise ValueError("the statement and rationale must not be blank")
        if self.uncertainty.strip() == "":
            raise ValueError("the uncertainty must not be blank")
        return self
