"""Wire types of the objection review routes (ER02). The shared contract (`Objection`,
`ObjectionReview`) lives in textstyle_core.schemas.objections; these are the request and
response envelopes."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field
from textstyle_core.schemas.artifacts import ArtifactRef
from textstyle_core.schemas.evidence import DIGEST_ID_PATTERN
from textstyle_core.schemas.objections import (
    EXHIBITS_MAX,
    REASON_MAX_CHARS,
    STATEMENT_MAX_CHARS,
    Objection,
    ObjectionReview,
)

from .transport import HypothesisSourceStatus, _In, _Out

OBJECTIONS_KEPT = 500
"""Most objections kept with one case (the oldest no longer proposed go first)."""
STYLE_CHANGE_TARGETS_MAX = 5
COVERAGE_MAX = 200


class StyleChangeTarget(_In):
    """A style-change scan to review, named by the parameters it was run with (the scan is
    re-run on the case's current snapshot; nothing is taken from the client)."""

    account_ref: str = Field(pattern=DIGEST_ID_PATTERN)
    start: datetime
    reference_end: datetime
    end: datetime
    include_assumed: bool = False


class ObjectionReviewIn(_In):
    snapshot_id: str | None = Field(default=None, pattern=DIGEST_ID_PATTERN)
    """The snapshot the examiner is looking at: refused (409 `snapshot_changed`) if the case
    changed since."""
    coverage: list[str] = Field(default_factory=list, max_length=COVERAGE_MAX)
    """Declared recording coverage, `E1/<start>/<end>` as the activity routes take it."""
    style_change: list[StyleChangeTarget] = Field(
        default_factory=list, max_length=STYLE_CHANGE_TARGETS_MAX
    )


class ObjectionDecisionIn(_In):
    base_revision: int = Field(ge=1)
    """The revision the examiner decided on: refused (409 `objections_conflict`) if it was
    decided again since, from another tab or window."""
    action: Literal["accept", "edit", "dismiss"]
    reason: str = Field(min_length=1, max_length=REASON_MAX_CHARS)
    statement: str | None = Field(default=None, min_length=1, max_length=STATEMENT_MAX_CHARS)
    proposed_test: str | None = Field(default=None, min_length=1, max_length=STATEMENT_MAX_CHARS)
    exhibits: list[ArtifactRef] | None = Field(default=None, max_length=EXHIBITS_MAX)
    """edit: the exhibits the objection cites instead; each new one must resolve in the case."""


class ObjectionOut(_Out):
    objection: Objection
    """As the rule last proposed it."""
    review: ObjectionReview
    revision: int
    """1 when proposed; each decision adds one."""
    current: bool
    """The latest review proposed it again (False: its grounds are no longer recorded)."""
    proposed_at: datetime
    reviewed_at: datetime
    """The latest review that proposed it."""
    decided_at: datetime | None = None
    changed_since_decision: bool
    """The rule's statement, test or cited exhibits changed after the examiner decided."""
    exhibits: list[HypothesisSourceStatus]
    """Each cited exhibit (the edited ones when edited) with whether it still resolves."""


class ObjectionReviewRun(_Out):
    at: datetime
    snapshot_id: str
    n_style_change: int


class ObjectionsResponse(_Out):
    observation_class: Literal["review_prompt"] = "review_prompt"
    """Rule-generated challenges to what the case records, not findings about the evidence."""
    rules_revision: str
    last_review: ObjectionReviewRun | None
    objections: list[ObjectionOut]
