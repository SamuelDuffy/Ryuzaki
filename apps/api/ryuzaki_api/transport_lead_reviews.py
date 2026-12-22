"""Wire types of the lead verification routes (agent investigator slice 3, AI-3).

The lead itself is AI-1's `LeadDraft` (ryuzaki_core.schemas.investigation); these are the
request and response envelopes of the reviewer's workflow around it. Before the reviewer has
opened every cited original in the current round, a review carries the question and the
originals (refs only, in exhibit order, without their roles) and no interpretation.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field
from ryuzaki_core.schemas.artifacts import ArtifactRef, ResolveStatus
from ryuzaki_core.schemas.citations import CitationUnavailableReason
from ryuzaki_core.schemas.investigation import LeadStatus
from ryuzaki_core.schemas.investigation_v2 import (
    AnyLeadDraft,
    CitationObservation,
    ClaimKind,
    TypedClaim,
)

from .transport import _In, _Out

REVIEWS_MAX = 200
"""Most lead reviews kept with one case."""
RATIONALE_MAX_CHARS = 2000

LeadDecision = Literal["verified", "rejected", "unresolved"]

LeadReviewState = Literal[
    "not_started",
    "reopened",
    "opening_originals",
    "interpretation_shown",
    "verified",
    "rejected",
    "unresolved",
    "promoted",
]
"""The current round's state. `not_started` / `reopened`: no review begun in this round (a
round is reopened when a verification was invalidated). `opening_originals`: begun, the
interpretation stays hidden until every cited original is opened. `interpretation_shown`:
revealed, no decision yet. The decisions, then `promoted` (a verified lead the reviewer
promoted)."""

InvalidationReason = Literal["snapshot_changed", "cited_artifact_changed", "draft_changed"]

CitationRole = Literal["observed_fact", "supporting", "contrary"]


class LeadReviewQueueIn(_In):
    """A drafted lead to verify. It must be of this case and drafted on the case's current
    snapshot, and every cited ref must resolve now."""

    draft: AnyLeadDraft
    """`investigation-v1` or `investigation-lead-v2` (by `schema_version`)."""


class LeadDecisionIn(_In):
    round: int = Field(ge=1)
    """The round the reviewer decided in: refused (409 `lead_round_conflict`) if the review was
    reopened since."""
    decision: LeadDecision
    rationale: str = Field(min_length=1, max_length=RATIONALE_MAX_CHARS)


class LeadRoundIn(_In):
    round: int = Field(ge=1)


class LeadOriginal(_Out):
    """One cited original, without its role until the interpretation is shown."""

    artifact_id: str
    ref: ArtifactRef
    status: ResolveStatus
    """Whether the ref resolves in the case now (RP01 `resolve_ref`)."""
    reason: CitationUnavailableReason | None = None
    """Why it does not, from the shared citation resolver (derivative reasons included)."""
    opened: bool
    """Its content was viewed (a `content_viewed` event of exactly this exhibit revision and
    artifact) after the current round began."""


class LeadCitation(_Out):
    artifact_id: str
    role: CitationRole
    observed: CitationObservation | None = None
    """v2 drafts: the field and value (or, for text, hash and span) the agent says it observed
    in this original. Part of the interpretation: never shown before the reveal."""


class LeadInterpretation(_Out):
    """The agent's reading of the originals: shown only after every original was opened in
    the current round (and the reveal recorded)."""

    draft_status: LeadStatus
    schema_version: str
    """The draft's contract version (`investigation-v1` or `investigation-lead-v2`)."""
    claim: TypedClaim | None = None
    """v2 drafts: the typed claim (kind and subjects); None for v1."""
    scoped_claim: str
    uncertainty: str
    alternative_explanation: str
    discriminator: str
    citations: list[LeadCitation]
    """Every cited original with its role, in the draft's order (observed facts, supporting,
    contrary)."""


class LeadDecisionOut(_Out):
    round: int
    decision: LeadDecision
    rationale: str
    decided_at: datetime
    draft_digest: str
    snapshot_id: str
    opened_originals: bool
    """False only for a rejection or unresolved mark made while a cited original could not be
    resolved (and therefore not opened)."""


class LeadInvalidationOut(_Out):
    round: int
    """The round this invalidation opened."""
    reason: InvalidationReason
    changed_artifact_ids: list[str]
    at: datetime


class LeadReviewOut(_Out):
    review_id: str
    lead_id: str
    job_id: str
    question: str
    queued_at: datetime
    round: int
    state: LeadReviewState
    snapshot_id: str
    """The snapshot the current round is pinned to (the draft's at round 1)."""
    current_snapshot_id: str
    draft_digest: str
    originals: list[LeadOriginal]
    n_opened: int
    interpretation: LeadInterpretation | None
    decisions: list[LeadDecisionOut]
    """Every decision, oldest first, across rounds (append-only)."""
    invalidations: list[LeadInvalidationOut]
    promoted_at: datetime | None
    """When the current round's verified decision was promoted by the reviewer."""


class LeadReviewsResponse(_Out):
    observation_class: Literal["agent_draft_under_review"] = "agent_draft_under_review"
    """The leads are agent drafts. A decision is the reviewer's; nothing is a finding until a
    reviewer promotes a verified lead."""
    snapshot_id: str
    reviews: list[LeadReviewOut]


class LeadSummary(_Out):
    """A drafted lead without its interpretation (originals first, outside the review pane):
    ids, its draft status, the kind of its typed claim, how many distinct originals it cites
    and the state of its review. Never the claim, the uncertainty, the alternative, the
    discriminator, a claim subject or an observed detail."""

    lead_id: str
    job_id: str
    schema_version: Literal["investigation-v1", "investigation-lead-v2"]
    status: LeadStatus
    verification: Literal["Draft, not verified"] = "Draft, not verified"
    claim_kind: ClaimKind | None
    """The typed claim's kind (v2); null for a v1 draft, which has no typed claim."""
    n_cited: int
    """Distinct cited originals (observed facts, supporting and contrary refs)."""
    review_id: str | None
    """The lead's review, if it was queued."""
    review_state: LeadReviewState | None
    review_round: int | None


class LeadSummariesResponse(_Out):
    job_id: str
    current: bool
    """Whether the case still has the job's pinned snapshot (a stale lead cannot be queued)."""
    leads: list[LeadSummary]
