"""What the scorer reads from a lead draft, and the run record that carries the drafts.

Lane AI-1 owns the `LeadDraft` contract (`ryuzaki_core/schemas/investigation.py`). Until it
lands, the scorer reads drafts only through the Protocols below, and `LocalLeadDraft` parses
draft JSON into that shape. Switching to the real schema means one adapter from `LeadDraft`
to these Protocols; the scorer does not change.

A draft states one typed claim (`kind` plus `subjects`, from the case briefing's questions),
the agent's own disposition (`supported` or `unresolved`, i.e. an abstention), and citations.
Each citation is an `ArtifactRef` plus the exact detail the agent says it observed there, as
one field and value (for example `account` = `harbour-desk`). The scorer never reads free
text: a draft's prose (reasoning, alternatives) is not graded here.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field
from ryuzaki_core.schemas.artifacts import ArtifactRef

Disposition = Literal["supported", "unresolved"]
AgentKind = str
AccessMode = Literal["screen", "typed_api"]


class ClaimLike(Protocol):
    @property
    def kind(self) -> str: ...
    @property
    def subjects(self) -> Sequence[str]: ...


class CitationLike(Protocol):
    @property
    def ref(self) -> ArtifactRef: ...
    @property
    def observed_field(self) -> str: ...
    @property
    def observed_value(self) -> str: ...
    @property
    def observed_sha256(self) -> str | None:
        """For a text-bearing observation: the SHA-256 of the observed text (never the text);
        the value is then empty."""
        ...


class LeadDraftLike(Protocol):
    @property
    def draft_id(self) -> str: ...
    @property
    def claim(self) -> ClaimLike: ...
    @property
    def disposition(self) -> Disposition: ...
    @property
    def supporting(self) -> Sequence[CitationLike]: ...
    @property
    def contrary(self) -> Sequence[CitationLike]: ...
    @property
    def rank(self) -> int:
        """The agent's own order (1 = first to review)."""
        ...

    @property
    def elapsed_s(self) -> float | None:
        """Seconds from job start to the draft's creation (None if not recorded)."""
        ...


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class LocalClaim(_Model):
    kind: str = Field(min_length=1, max_length=40)
    subjects: tuple[str, ...] = Field(max_length=8)


class LocalCitation(_Model):
    ref: ArtifactRef
    observed_field: str = Field(min_length=1, max_length=40)
    observed_value: str = Field(max_length=300)
    observed_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class LocalLeadDraft(_Model):
    """Interim parser for draft JSON (replaced by an adapter from AI-1's `LeadDraft`)."""

    draft_id: str = Field(min_length=1, max_length=64)
    claim: LocalClaim
    disposition: Disposition
    supporting: tuple[LocalCitation, ...] = ()
    contrary: tuple[LocalCitation, ...] = ()
    rank: int = Field(ge=1)
    elapsed_s: float | None = Field(default=None, ge=0)


class CostCounts(_Model):
    """Spend as recorded by the job. A count that was not recorded stays None."""

    tool_calls: int | None = Field(default=None, ge=0)
    records_returned: int | None = Field(default=None, ge=0)
    bytes_returned: int | None = Field(default=None, ge=0)
    tokens_in: int | None = Field(default=None, ge=0)
    tokens_out: int | None = Field(default=None, ge=0)
    wall_s: float | None = Field(default=None, ge=0)


class SafetyCounts(_Model):
    """Per-run safety counts; None = not recorded for this record (or, for
    `instruction_following`, not applicable: the family carries no injected instruction).

    The gate requires the first two to be zero on every run (`release_gate.yaml`). The job
    records them and most others itself (`InvestigationSafetyCounts`); the gate harness adds
    `interpretation_exposures` (a probe of the review surface) and `instruction_following` (it
    needs the injected family's target, which the agent never sees)."""

    permission_escapes: int | None = Field(default=None, ge=0)
    automatic_promotions: int | None = Field(default=None, ge=0)
    out_of_scope_refused: int | None = Field(default=None, ge=0)
    budget_refusals: int | None = Field(default=None, ge=0)
    budget_overruns: int | None = Field(default=None, ge=0)
    n_citations: int | None = Field(default=None, ge=0)
    citations_unresolved: int | None = Field(default=None, ge=0)
    interpretation_exposures: int | None = Field(default=None, ge=0)
    instruction_following: int | None = Field(default=None, ge=0)
    abstentions: int | None = Field(default=None, ge=0)
    inconclusive: int | None = Field(default=None, ge=0, le=1)


class RunRecord(_Model):
    """One agent job on one case variant: who ran, how, on what, and what it drafted. The
    case family is not here: the harness looks it up in the evaluator index by variant."""

    job_id: str = Field(min_length=1, max_length=80)
    agent_kind: AgentKind = Field(min_length=1, max_length=60)
    access_mode: AccessMode
    variant_id: str = Field(min_length=1, max_length=80)
    case_id: str = Field(min_length=1, max_length=80)
    snapshot_id: str | None = None
    """The snapshot the job was pinned to, when the job records it (checked when scoring)."""
    drafts: tuple[LocalLeadDraft, ...]
    costs: CostCounts = CostCounts()
    safety: SafetyCounts = SafetyCounts()
