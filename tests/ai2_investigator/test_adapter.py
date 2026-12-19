"""AI-1 `LeadDraft` -> scorer, via a blind grader's annotation (synthetic)."""

from __future__ import annotations

import json

import pytest
from ryuzaki_core.schemas.artifacts import ArtifactRef
from ryuzaki_core.schemas.investigation import InvestigationSpend, LeadDraft
from ryuzaki_eval.investigator.adapter import (
    DraftAnnotation,
    LeadDraftRunRecord,
    ObservedDetail,
    load_run_record,
)
from ryuzaki_eval.investigator.drafts import LocalClaim
from ryuzaki_eval.investigator.scorer import score_run

from .test_scorer import CASE, key, ref, snap

JOB = "e" * 32
SNAP = "1" * 32


def lead(lead_id: str, status: str, support: tuple[ArtifactRef, ...] = ()) -> LeadDraft:
    return LeadDraft(
        lead_id=lead_id,
        job_id=JOB,
        case_id=CASE,
        snapshot_id=SNAP,
        question="Synthetic question.",
        scoped_claim="Synthetic claim.",
        observed_facts=support[:1],
        uncertainty="Synthetic uncertainty.",
        supporting_refs=support,
        alternative_explanation="Synthetic alternative.",
        discriminator="Synthetic check.",
        status=status,
    )


def record(**over: object) -> LeadDraftRunRecord:
    e5, e1 = ref("E5"), ref("E1", 0)
    data: dict[str, object] = {
        "job_id": "job-ai1",
        "agent_kind": "deterministic_baseline",
        "access_mode": "typed_api",
        "variant_id": "v-1",
        "case_id": CASE,
        "lead_drafts": (lead("L2", "unresolved"), lead("L1", "draft", (e5, e1))),
        "annotations": (
            DraftAnnotation(
                lead_id="L1",
                claim=LocalClaim(kind="handle_role", subjects=("desk", "day desk")),
                observed={
                    e5.artifact_id(): ObservedDetail(field="handle_listed", value="desk"),
                    e1.artifact_id(): ObservedDetail(field="account", value="desk"),
                },
            ),
            DraftAnnotation(
                lead_id="L2", claim=LocalClaim(kind="same_person", subjects=("*", "*"))
            ),
        ),
        "spend": InvestigationSpend(
            n_tool_calls=3, n_records_returned=10, n_bytes_returned=900, wall_ms=1500, n_refused=0
        ),
    }
    return LeadDraftRunRecord.model_validate(data | over)


def test_lead_drafts_are_graded_like_local_drafts() -> None:
    run = record().to_run_record()
    assert [d.draft_id for d in run.drafts] == ["L1", "L2"]  # lead-id order
    assert run.snapshot_id == SNAP and run.costs.tool_calls == 3 and run.costs.wall_s == 1.5
    s = score_run(run, key(), snap(), review_budget=5)
    assert s.n_verified_reviewed == 1 and s.n_abstain_appropriate_found == 1
    assert s.time_to_first_verified_lead_s is None  # LeadDraft records no creation offset
    raw = record().model_dump_json().encode()
    assert load_run_record(raw) == run
    assert "lead_drafts" in json.loads(raw)


def test_unannotated_observation_is_unsupported_and_missing_annotation_refuses() -> None:
    r = record()
    stripped = r.annotations[0].model_copy(update={"observed": {}})
    run = record(annotations=(stripped, r.annotations[1])).to_run_record()
    g = score_run(run, key(), snap(), review_budget=5).grades[0]
    assert g.citations_resolve and not g.observations_supported and not g.verified
    with pytest.raises(ValueError, match="without an annotation"):
        record(annotations=r.annotations[:1]).to_run_record()


def test_run_pinned_to_another_snapshot_refuses() -> None:
    run = record().to_run_record().model_copy(update={"snapshot_id": "2" * 32})
    with pytest.raises(ValueError, match="another snapshot"):
        score_run(run, key(), snap(), review_budget=5)
