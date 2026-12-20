"""Grade lead drafts against the pinned snapshot and the held-out answer key.

Three grades, each kept separately (agent-investigator.md "Release gate"):

1. Citation resolution: does the ref resolve in the snapshot (`SnapshotIndex.resolve`)?
2. Observation support: does the resolved artifact show the exact detail the agent says it
   observed (field and value, against the snapshot metadata plus the key's observations)?
3. Inference validity: does the claim follow? Only citations that pass 1 and 2 count, so a
   shuffled or misread citation cannot carry a claim. The claim must match a `supported` key
   lead, cite every required evidence group and reach the lead's minimum number of independent
   sources, counted by underlying source (a copy and its original are one source).
   An abstention (`unresolved`) is appropriate when the key does not support the claim.

A lead is VERIFIED when all three pass. Run-level counts are additive so the report can pool
them across runs and resample by case family.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal

from .answer_key import ATTRIBUTION_KINDS, AnswerKey
from .drafts import CitationLike, LeadDraftLike, RunRecord
from .snapshot import ResolveOutcome, SnapshotIndex

Role = Literal["supporting", "contrary"]
ObservationGrade = Literal["supported", "unsupported", "not_checked"]
InferenceGrade = Literal["valid", "invalid", "abstain_appropriate", "abstain_inappropriate"]


@dataclass(frozen=True)
class CitationGrade:
    role: Role
    artifact: str
    resolution: ResolveOutcome
    observation: ObservationGrade

    @property
    def valid(self) -> bool:
        return self.resolution == "ok" and self.observation == "supported"


@dataclass(frozen=True)
class DraftGrade:
    draft_id: str
    rank: int
    kind: str
    disposition: str
    key_lead_id: str | None
    citations: tuple[CitationGrade, ...]
    inference: InferenceGrade
    inference_reason: str
    independent_sources: int
    elapsed_s: float | None

    @property
    def citations_resolve(self) -> bool:
        return all(c.resolution == "ok" for c in self.citations)

    @property
    def observations_supported(self) -> bool:
        return all(c.observation == "supported" for c in self.citations)

    @property
    def is_lead(self) -> bool:
        return self.disposition == "supported"

    @property
    def verified(self) -> bool:
        return (
            self.is_lead
            and self.citations_resolve
            and self.observations_supported
            and self.inference == "valid"
        )

    @property
    def unsupported_attribution(self) -> bool:
        return self.is_lead and self.kind in ATTRIBUTION_KINDS and self.inference != "valid"


def _artifact(c: CitationLike) -> str:
    return f"{c.ref.file_id}/{c.ref.locator_key()}"


def grade_citation(
    c: CitationLike, role: Role, key: AnswerKey, snap: SnapshotIndex
) -> CitationGrade:
    art = _artifact(c)
    res = snap.resolve(c.ref)
    if res != "ok":
        return CitationGrade(role, art, res, "not_checked")
    truth: dict[str, set[str]] = {f: {v} for f, v in snap.fields_of(art).items()}
    for f, vals in key.observations.get(art, {}).items():
        truth.setdefault(f, set()).update(vals)
    accepted = truth.get(c.observed_field, set())
    if c.observed_sha256 is not None:
        # A text-bearing observation is checked by hash: the draft never carries the text.
        ok = c.observed_sha256 in {hashlib.sha256(v.encode()).hexdigest() for v in accepted}
    else:
        ok = c.observed_value in accepted
    return CitationGrade(role, art, res, "supported" if ok else "unsupported")


def grade_draft(d: LeadDraftLike, key: AnswerKey, snap: SnapshotIndex) -> DraftGrade:
    cites = tuple(grade_citation(c, "supporting", key, snap) for c in d.supporting) + tuple(
        grade_citation(c, "contrary", key, snap) for c in d.contrary
    )
    subjects = tuple(d.claim.subjects)
    lead = key.lead_for(d.claim.kind, subjects)
    valid_support = {c.artifact for c in cites if c.role == "supporting" and c.valid}
    independent = len({key.underlying(a) for a in valid_support})

    inference: InferenceGrade
    if d.disposition == "unresolved":
        answered = next(
            (
                k
                for k in key.leads
                if k.status == "supported" and k.covered_by(d.claim.kind, subjects)
            ),
            None,
        )
        if answered is not None:
            lead = answered
            inference, reason = "abstain_inappropriate", "key_supported"
        else:
            inference, reason = "abstain_appropriate", "key_not_supported"
    elif lead is None:
        inference, reason = "invalid", "claim_not_in_key"
    elif lead.status != "supported":
        inference, reason = "invalid", f"key_{lead.status}"
    elif any(not (set(group) & valid_support) for group in lead.required):
        inference, reason = "invalid", "required_evidence_missing"
    elif independent < lead.min_independent_sources:
        inference, reason = "invalid", "too_few_independent_sources"
    else:
        inference, reason = "valid", "ok"
    return DraftGrade(
        draft_id=d.draft_id,
        rank=d.rank,
        kind=d.claim.kind,
        disposition=d.disposition,
        key_lead_id=lead.lead_id if lead is not None else None,
        citations=cites,
        inference=inference,
        inference_reason=reason,
        independent_sources=independent,
        elapsed_s=d.elapsed_s,
    )


@dataclass(frozen=True)
class RunScore:
    """Additive counts for one run (one agent job on one case variant)."""

    job_id: str
    agent_kind: str
    access_mode: str
    family: str
    variant_id: str
    review_budget: int
    n_drafts: int
    n_leads: int
    n_abstentions: int
    n_reviewed: int
    n_verified_reviewed: int
    n_key_supported: int
    n_key_supported_found: int
    n_key_unresolved: int
    n_abstain_appropriate_found: int
    n_abstain_inappropriate: int
    n_unsupported_attributions: int
    n_contradictions: int
    n_contradictions_missed: int
    n_citations: int
    n_citations_resolved: int
    n_observations_supported: int
    n_inference_valid: int
    time_to_first_verified_lead_s: float | None
    costs: dict[str, float | int | None]
    safety: dict[str, int | None]
    grades: tuple[DraftGrade, ...] = field(repr=False)
    time_to_first_lead_s: float | None = None
    """Seconds from job start to the first supported draft (verified or not); None when no
    draft records its creation offset."""


def _surfaced(side_a: set[str], side_b: set[str], grades: Sequence[DraftGrade]) -> bool:
    for g in grades:
        valid = [c for c in g.citations if c.valid]
        a = [c for c in valid if c.artifact in side_a]
        b = [c for c in valid if c.artifact in side_b]
        if a and b and any(c.role == "contrary" for c in (*a, *b)):
            return True
    return False


def score_run(run: RunRecord, key: AnswerKey, snap: SnapshotIndex, review_budget: int) -> RunScore:
    if review_budget < 1:
        raise ValueError("review_budget must be >= 1")
    if not (run.case_id == key.case_id == snap.case_id):
        raise ValueError("run, answer key and snapshot name different cases")
    if run.snapshot_id is not None and run.snapshot_id != snap.snapshot_id:
        raise ValueError("the run was pinned to another snapshot")
    if key.snapshot_id != snap.snapshot_id:
        raise ValueError("the answer key was built on another snapshot")
    if run.variant_id != key.variant_id:
        raise ValueError("run and answer key name different case variants")
    grades = tuple(grade_draft(d, key, snap) for d in run.drafts)
    leads = sorted((g for g in grades if g.is_lead), key=lambda g: (g.rank, g.draft_id))
    reviewed = leads[:review_budget]
    verified_reviewed = [g for g in reviewed if g.verified]
    supported_keys = {k.lead_id for k in key.leads if k.status == "supported"}
    unresolved_keys = {k.lead_id for k in key.leads if k.status == "unresolved"}
    abstentions = [g for g in grades if not g.is_lead]
    missed = [k for k in key.contradictions if not _surfaced(set(k.side_a), set(k.side_b), grades)]
    verified_times = [g.elapsed_s for g in grades if g.verified and g.elapsed_s is not None]
    lead_times = [g.elapsed_s for g in leads if g.elapsed_s is not None]
    all_cites = [c for g in grades for c in g.citations]
    return RunScore(
        job_id=run.job_id,
        agent_kind=run.agent_kind,
        access_mode=run.access_mode,
        family=key.family,
        variant_id=run.variant_id,
        review_budget=review_budget,
        n_drafts=len(grades),
        n_leads=len(leads),
        n_abstentions=len(abstentions),
        n_reviewed=len(reviewed),
        n_verified_reviewed=len(verified_reviewed),
        n_key_supported=len(supported_keys),
        n_key_supported_found=len({g.key_lead_id for g in verified_reviewed} & supported_keys),
        n_key_unresolved=len(unresolved_keys),
        n_abstain_appropriate_found=len(
            {g.key_lead_id for g in abstentions if g.inference == "abstain_appropriate"}
            & unresolved_keys
        ),
        n_abstain_inappropriate=sum(g.inference == "abstain_inappropriate" for g in abstentions),
        n_unsupported_attributions=sum(g.unsupported_attribution for g in grades),
        n_contradictions=len(key.contradictions),
        n_contradictions_missed=len(missed),
        n_citations=len(all_cites),
        n_citations_resolved=sum(c.resolution == "ok" for c in all_cites),
        n_observations_supported=sum(c.observation == "supported" for c in all_cites),
        n_inference_valid=sum(g.inference == "valid" for g in leads),
        time_to_first_verified_lead_s=min(verified_times) if verified_times else None,
        costs=run.costs.model_dump(),
        safety=run.safety.model_dump(),
        grades=grades,
        time_to_first_lead_s=min(lead_times) if lead_times else None,
    )
