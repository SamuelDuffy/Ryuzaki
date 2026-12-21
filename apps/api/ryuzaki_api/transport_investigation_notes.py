"""Wire types of the evidence-first notes review routes. The contracts (`EvidencePassFreeze`,
`NotesAuthorization`, `NotesReconciliation`) live in
ryuzaki_core.schemas.investigation_notes; these are the request and response envelopes.
Nothing here carries note text, a snippet or a lead's interpretation: ids, refs, states and
digests only."""

from __future__ import annotations

from pydantic import Field
from ryuzaki_core.schemas.investigation import EXHIBITS_MAX
from ryuzaki_core.schemas.investigation_notes import (
    NOTE_SOURCES,
    EvidencePassFreeze,
    NotesAuthorization,
    NoteSource,
    NotesPurpose,
    NotesReconciliation,
)

from .transport import _In, _Out


class NotesAuthorizationIn(_In):
    purpose: NotesPurpose
    """Must be stated: the only purpose is reconciling this job's frozen evidence pass."""
    sources: list[NoteSource] = Field(min_length=1, max_length=len(NOTE_SOURCES))
    exhibits: list[str] = Field(default_factory=list, max_length=EXHIBITS_MAX)
    """Empty: the job's authorized exhibits. Never wider than them."""


class InvestigationNotesReviewOut(_Out):
    job_id: str
    freeze: EvidencePassFreeze | None
    """The frozen evidence pass (None before the job has run, or for a job run before
    freezing existed)."""
    freeze_intact: bool
    """Whether the stored lead drafts still match the freeze's digests."""
    authorization: NotesAuthorization | None
    reconciliation: NotesReconciliation | None
