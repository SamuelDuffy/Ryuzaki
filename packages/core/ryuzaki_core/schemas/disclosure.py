"""Sequential disclosure and blinded examination (ER07): the review-session contracts.

A review session is a constrained view of one case. Its release stages are declared before it
starts: each stage names the exhibits and the context items it releases. While the session is
active, every case route answers from the released material only. The examiner records a
decision at the end of each stage, and that decision carries an `AccessRecord` of exactly what
could be read when it was made. The next stage is released only by recording that decision.

These contracts hold ids, hashes, counts and the examiner's own decision statement. They never
hold message text, filenames or context values. The statement is examiner text: it is kept
with the case (like the case notes) and goes to the audit trail as SHA-256 and length only.

A session has no reviewer field. The app is single-user and local today, so the session
constrains the case, not an account. A later lab access model maps a session to a user (see
docs/notes/ER07.md).
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Literal

from pydantic import Field, model_validator

from .evidence import (
    DIGEST_ID_PATTERN,
    EVIDENCE_CASE_ID_PATTERN,
    EVIDENCE_FILE_ID_PATTERN,
    SHA256_PATTERN,
    CaseSnapshot,
    _Frozen,
)

DISCLOSURE_SCHEMA_VERSION: Literal["disclosure-v1"] = "disclosure-v1"
STAGES_MIN = 2
STAGES_MAX = 12
STAGE_LABEL_MAX = 120
STATEMENT_MAX = 4000

ContextItem = Literal[
    "case_name",
    "case_description",
    "case_notes",
    "exhibit_filenames",
    "exhibit_tags",
    "account_links",
    "known_questioned",
    "prior_analyses",
]
"""Case context a stage can release. Anything not released stays withheld:
- case_name, case_description, case_notes: the examiner's case text;
- exhibit_filenames: the uploaded filenames (withheld = the exhibit label plus its extension);
- exhibit_tags: the examiner's tags on exhibits;
- account_links: accounts linked as one person;
- known_questioned: which accounts were chosen as known and questioned writing;
- prior_analyses: earlier comparisons, specifications and screens, and their audit events."""

CONTEXT_ITEMS: tuple[ContextItem, ...] = (
    "case_name",
    "case_description",
    "case_notes",
    "exhibit_filenames",
    "exhibit_tags",
    "account_links",
    "known_questioned",
    "prior_analyses",
)

SessionStatus = Literal["active", "completed", "ended_early"]


class ReleaseStage(_Frozen):
    """One declared release: the exhibits and context items it makes readable."""

    label: str = Field(min_length=1, max_length=STAGE_LABEL_MAX)
    file_ids: tuple[str, ...] = Field(default=(), max_length=100)
    context: tuple[ContextItem, ...] = ()

    @model_validator(mode="after")
    def _check(self) -> ReleaseStage:
        if any(not re.match(EVIDENCE_FILE_ID_PATTERN, f) for f in self.file_ids):
            raise ValueError("file_ids: exhibit labels only (E1, E2, ...)")
        if len(set(self.file_ids)) != len(self.file_ids) or len(set(self.context)) != len(
            self.context
        ):
            raise ValueError("a stage names each exhibit and context item once")
        if not self.file_ids and not self.context:
            raise ValueError("a stage releases at least one exhibit or context item")
        return self


class AccessRecord(_Frozen):
    """What the reviewer could read when a decision was recorded: the released exhibits as a
    snapshot (ids, hashes, readers and parse revisions) and the released context items."""

    stage_index: int = Field(ge=0)
    snapshot: CaseSnapshot
    """The session view's snapshot: released exhibits only."""
    context: tuple[ContextItem, ...]
    n_withheld_exhibits: int = Field(ge=0)
    """Exhibits of the case that were not readable at decision time (a count, never ids)."""


class ReviewDecision(_Frozen):
    stage_index: int = Field(ge=0)
    recorded_at: datetime
    statement: str = Field(min_length=1, max_length=STATEMENT_MAX)
    """The examiner's decision in their own words (kept with the case, hashed in the trail)."""
    statement_sha256: str = Field(pattern=SHA256_PATTERN)
    access: AccessRecord
    access_sha256: str = Field(pattern=SHA256_PATTERN)
    """SHA-256 of the canonical JSON of `access`; the audit event carries the same value."""


class ReviewSession(_Frozen):
    """A session as kept with the case. Decisions are append-only."""

    schema_version: Literal["disclosure-v1"] = DISCLOSURE_SCHEMA_VERSION
    session_id: str = Field(pattern=DIGEST_ID_PATTERN)
    case_id: str = Field(pattern=EVIDENCE_CASE_ID_PATTERN)
    created_at: datetime
    status: SessionStatus
    stages: tuple[ReleaseStage, ...] = Field(min_length=STAGES_MIN, max_length=STAGES_MAX)
    declaration_sha256: str = Field(pattern=SHA256_PATTERN)
    """SHA-256 of the canonical stage plan, recorded when the session starts, so the plan is
    shown to have been fixed before any decision."""
    current_stage: int = Field(ge=0)
    """The last released stage."""
    decisions: tuple[ReviewDecision, ...] = ()
    ended_at: datetime | None = None

    @model_validator(mode="after")
    def _check(self) -> ReviewSession:
        if self.current_stage >= len(self.stages):
            raise ValueError("current_stage is past the last stage")
        seen: set[str] = set()
        for s in self.stages:
            if seen & set(s.file_ids):
                raise ValueError("an exhibit is released by one stage only")
            seen |= set(s.file_ids)
        if not self.stages[0].file_ids:
            raise ValueError("the first stage releases at least one exhibit")
        if [d.stage_index for d in self.decisions] != list(range(len(self.decisions))):
            raise ValueError("one decision per stage, in order")
        return self

    def released_file_ids(self) -> frozenset[str]:
        return frozenset(f for s in self.stages[: self.current_stage + 1] for f in s.file_ids)

    def released_context(self) -> tuple[ContextItem, ...]:
        got = {c for s in self.stages[: self.current_stage + 1] for c in s.context}
        return tuple(c for c in CONTEXT_ITEMS if c in got)
