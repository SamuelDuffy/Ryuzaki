"""AI-1's lead drafts -> the scorer's `LeadDraftLike`.

**v2 (`investigation-lead-v2`, `LeadDraftV2`)** is read directly, with no annotation: the typed
claim gives the kind and subjects, each citation's `CitationObservation` gives the observed
field and value (a text-bearing one by the SHA-256 of the span's text), and
`created_offset_ms` gives the elapsed time, so time to first (verified) lead is computed.

- kind: `copied_exhibit` is the key's `derived_copy`; every other kind keeps its name.
- subjects: an exhibit is its id, an account its label, `any` is `*`, a named value is
  `sha256:<hex>` (matched against the key by hash), a query is `query:<hex>`.
- a citation without an observation, or a text observation without `span_sha256`, is graded
  unsupported (it cannot be checked).

**v1 (`investigation-v1`, `LeadDraft`)** still needs the grader's annotation, as below.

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
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from ryuzaki_core.schemas.artifacts import ArtifactRef
from ryuzaki_core.schemas.investigation import InvestigationSpend, LeadDraft
from ryuzaki_core.schemas.investigation_v2 import (
    AccountSubject,
    AnyLeadDraft,
    ClaimSubject,
    ExhibitSubject,
    LeadDraftV2,
    QuerySubject,
    ValueSubject,
)

from .answer_key import HASHED_SUBJECT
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
KEY_KIND = {"copied_exhibit": "derived_copy"}
"""v2 claim kinds whose answer-key name differs."""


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


def _subject(s: ClaimSubject) -> str:
    if isinstance(s, ExhibitSubject):
        return s.file_id
    if isinstance(s, AccountSubject):
        return s.label
    if isinstance(s, ValueSubject):
        return f"{HASHED_SUBJECT}{s.sha256}"
    if isinstance(s, QuerySubject):
        return f"query:{s.sha256}"
    return "*"


def _cite_v2(ref: ArtifactRef, d: LeadDraftV2) -> LocalCitation:
    obs = d.observation_of(ref.artifact_id())
    if obs is None:
        return LocalCitation(ref=ref, observed_field=UNANNOTATED, observed_value="")
    if obs.span is not None:
        return LocalCitation(
            ref=ref, observed_field=obs.field, observed_value="", observed_sha256=obs.span_sha256
        )
    return LocalCitation(ref=ref, observed_field=obs.field, observed_value=obs.value or "")


def _support(d: LeadDraft) -> list[ArtifactRef]:
    """Observed facts and supporting refs, once each by artifact id, in draft order."""
    seen: dict[str, ArtifactRef] = {}
    for r in (*d.observed_facts, *d.supporting_refs):
        seen.setdefault(r.artifact_id(), r)
    return list(seen.values())


def adapt_drafts(
    drafts: Sequence[LeadDraft], annotations: Sequence[DraftAnnotation] = ()
) -> tuple[LocalLeadDraft, ...]:
    """v2 drafts from their own typed fields; v1 drafts through their annotation."""
    by_lead = {a.lead_id: a for a in annotations}
    v1 = {d.lead_id for d in drafts if not isinstance(d, LeadDraftV2)}
    missing = sorted(v1 - set(by_lead))
    if missing:
        raise ValueError(f"lead drafts without an annotation: {missing}")
    extra = sorted(set(by_lead) - v1)
    if extra:
        raise ValueError(f"v2 drafts are graded from their typed fields, not annotated: {extra}")
    ordered = sorted(drafts, key=lambda d: int(d.lead_id[1:]))
    out = []
    for rank, d in enumerate(ordered, start=1):
        disposition: Literal["supported", "unresolved"] = (
            "supported" if d.status == "draft" else "unresolved"
        )
        if isinstance(d, LeadDraftV2):
            claim = LocalClaim(
                kind=KEY_KIND.get(d.claim.kind, d.claim.kind),
                subjects=tuple(_subject(s) for s in d.claim.subjects),
            )
            support = [_cite_v2(r, d) for r in _support(d)]
            contrary = [_cite_v2(r, d) for r in d.contrary_refs]
            elapsed: float | None = d.created_offset_ms / 1000
        else:
            ann = by_lead[d.lead_id]
            claim = ann.claim
            support = [_cite(r, ann) for r in _support(d)]
            contrary = [_cite(r, ann) for r in d.contrary_refs]
            elapsed = None
        out.append(
            LocalLeadDraft(
                draft_id=d.lead_id,
                claim=claim,
                disposition=disposition,
                supporting=tuple(support),
                contrary=tuple(contrary),
                rank=rank,
                elapsed_s=elapsed,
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
    """A run record carrying AI-1 lead drafts instead of scorer-shaped drafts: v2 drafts as
    they are, v1 drafts with the grader's annotations. `spend` is AI-1's `InvestigationSpend`
    when the job recorded it."""

    job_id: str = Field(min_length=1, max_length=80)
    agent_kind: str = Field(min_length=1, max_length=60)
    access_mode: AccessMode
    variant_id: str = Field(min_length=1, max_length=80)
    case_id: str = Field(min_length=1, max_length=80)
    lead_drafts: tuple[AnyLeadDraft, ...]
    annotations: tuple[DraftAnnotation, ...] = ()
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
