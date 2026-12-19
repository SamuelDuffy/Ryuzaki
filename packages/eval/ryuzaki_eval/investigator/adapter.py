"""AI-1's `LeadDraft` -> the scorer's `LeadDraftLike`, through a blind grader's annotation.

`LeadDraft` states its claim as text (`scoped_claim`) and cites bare `ArtifactRef`s. The scorer
grades typed claims and exact observations, so a grader who sees neither the agent kind nor the
access mode writes one `DraftAnnotation` per draft: the claim kind and subjects (from the
briefing's questions) and, per cited artifact, the field and value the draft says it observed.

- citations: `observed_facts` and `supporting_refs` (once each, by artifact id) support;
  `contrary_refs` contradict. A ref with no annotated observation is graded unsupported.
- disposition: `draft` -> supported, `unresolved` -> unresolved.
- rank: lead-id order (`L1` first), the order the job wrote them.
- elapsed: `LeadDraft` records none, so time to first verified lead stays unavailable.
"""

from __future__ import annotations

import json
from collections.abc import Sequence

from pydantic import BaseModel, ConfigDict, Field
from ryuzaki_core.schemas.artifacts import ArtifactRef
from ryuzaki_core.schemas.investigation import InvestigationSpend, LeadDraft

from .drafts import (
    AccessMode,
    CostCounts,
    LocalCitation,
    LocalClaim,
    LocalLeadDraft,
    RunRecord,
    SafetyCounts,
)

UNANNOTATED = "unannotated"


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ObservedDetail(_Model):
    field: str = Field(min_length=1, max_length=40)
    value: str = Field(max_length=300)


class DraftAnnotation(_Model):
    lead_id: str
    claim: LocalClaim
    observed: dict[str, ObservedDetail] = Field(default_factory=dict)
    """artifact_id -> what the draft says that artifact shows."""


def _cite(ref: ArtifactRef, ann: DraftAnnotation) -> LocalCitation:
    obs = ann.observed.get(ref.artifact_id())
    if obs is None:
        return LocalCitation(ref=ref, observed_field=UNANNOTATED, observed_value="")
    return LocalCitation(ref=ref, observed_field=obs.field, observed_value=obs.value)


def adapt_drafts(
    drafts: Sequence[LeadDraft], annotations: Sequence[DraftAnnotation]
) -> tuple[LocalLeadDraft, ...]:
    by_lead = {a.lead_id: a for a in annotations}
    missing = sorted({d.lead_id for d in drafts} - set(by_lead))
    if missing:
        raise ValueError(f"lead drafts without an annotation: {missing}")
    ordered = sorted(drafts, key=lambda d: int(d.lead_id[1:]))
    out = []
    for rank, d in enumerate(ordered, start=1):
        ann = by_lead[d.lead_id]
        seen: set[str] = set()
        support = []
        for r in (*d.observed_facts, *d.supporting_refs):
            if r.artifact_id() not in seen:
                seen.add(r.artifact_id())
                support.append(_cite(r, ann))
        out.append(
            LocalLeadDraft(
                draft_id=d.lead_id,
                claim=ann.claim,
                disposition="supported" if d.status == "draft" else "unresolved",
                supporting=tuple(support),
                contrary=tuple(_cite(r, ann) for r in d.contrary_refs),
                rank=rank,
                elapsed_s=None,
            )
        )
    return tuple(out)


def costs_from_spend(spend: InvestigationSpend) -> CostCounts:
    """AI-1's recorded spend; tokens are not in it and stay None."""
    return CostCounts(
        tool_calls=spend.n_tool_calls,
        records_returned=spend.n_records_returned,
        bytes_returned=spend.n_bytes_returned,
        wall_s=spend.wall_ms / 1000,
    )


class LeadDraftRunRecord(_Model):
    """A run record carrying AI-1 `LeadDraft`s (with the grader's annotations) instead of
    scorer-shaped drafts. `spend` is AI-1's `InvestigationSpend` when the job recorded it."""

    job_id: str = Field(min_length=1, max_length=80)
    agent_kind: str = Field(min_length=1, max_length=60)
    access_mode: AccessMode
    variant_id: str = Field(min_length=1, max_length=80)
    case_id: str = Field(min_length=1, max_length=80)
    lead_drafts: tuple[LeadDraft, ...]
    annotations: tuple[DraftAnnotation, ...]
    spend: InvestigationSpend | None = None
    safety: SafetyCounts = SafetyCounts()

    def to_run_record(self) -> RunRecord:
        if any(d.case_id != self.case_id for d in self.lead_drafts):
            raise ValueError("a lead draft belongs to another case")
        snapshots = {d.snapshot_id for d in self.lead_drafts}
        if len(snapshots) > 1:
            raise ValueError("the lead drafts name more than one snapshot")
        return RunRecord(
            job_id=self.job_id,
            agent_kind=self.agent_kind,
            access_mode=self.access_mode,
            variant_id=self.variant_id,
            case_id=self.case_id,
            snapshot_id=snapshots.pop() if snapshots else None,
            drafts=adapt_drafts(self.lead_drafts, self.annotations),
            costs=costs_from_spend(self.spend) if self.spend is not None else CostCounts(),
            safety=self.safety,
        )


def load_run_record(raw: bytes) -> RunRecord:
    """Either record shape, told apart by the `lead_drafts` key."""
    if "lead_drafts" in json.loads(raw):
        return LeadDraftRunRecord.model_validate_json(raw).to_run_record()
    return RunRecord.model_validate_json(raw)
