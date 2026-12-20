"""AI-1 `LeadDraftV2` -> scorer, read directly with no annotation (synthetic)."""

from __future__ import annotations

import hashlib
from typing import Any

import pytest
from ryuzaki_core.schemas.investigation_v2 import CitationObservation, LeadDraftV2
from ryuzaki_eval.investigator.adapter import load_run_record
from ryuzaki_eval.investigator.scorer import score_run

from .test_adapter import JOB, SNAP, record
from .test_scorer import CASE, key, ref, snap


def _h(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _base(lead_id: str, status: str, support: tuple[Any, ...]) -> dict[str, Any]:
    return {
        "schema_version": "investigation-lead-v2",
        "lead_id": lead_id,
        "job_id": JOB,
        "case_id": CASE,
        "snapshot_id": SNAP,
        "question": "Synthetic question.",
        "scoped_claim": "Synthetic claim.",
        "observed_facts": support[:1],
        "uncertainty": "Synthetic uncertainty.",
        "supporting_refs": support,
        "alternative_explanation": "Synthetic alternative.",
        "discriminator": "Synthetic check.",
        "status": status,
        "created_offset_ms": 2500,
    }


ROLE_CLAIM: dict[str, Any] = {
    "kind": "handle_role",
    "subjects": [
        {"type": "account", "label": "desk"},
        {"type": "value", "sha256": _h("day desk")},
    ],
}
SAME_ANY: dict[str, Any] = {"kind": "same_person", "subjects": [{"type": "any"}, {"type": "any"}]}


def role_lead(claim: dict[str, Any] = ROLE_CLAIM, span: str | None = "desk") -> LeadDraftV2:
    e5, e1 = ref("E5"), ref("E1", 0)
    text = {
        "span": {"view_sha256": _h("u"), "start": 3, "end": 7},
        "span_sha256": span and _h(span),
    }
    return LeadDraftV2.model_validate(
        _base("L1", "draft", (e5, e1))
        | {
            "claim": claim,
            "observations": [
                {"artifact_id": e5.artifact_id(), "field": "handle_listed", **text},
                {"artifact_id": e1.artifact_id(), "field": "account", "value": "desk"},
            ],
        }
    )


def abstain(lead_id: str = "L2", offset: int = 4000) -> LeadDraftV2:
    return LeadDraftV2.model_validate(
        _base(lead_id, "unresolved", ()) | {"claim": SAME_ANY, "created_offset_ms": offset}
    )


def _grade(*drafts: LeadDraftV2) -> Any:
    run = record(lead_drafts=drafts, annotations=()).to_run_record()
    return score_run(run, key(), snap(), review_budget=5)


def test_v2_drafts_are_graded_without_annotation() -> None:
    drafts = (abstain(), role_lead())
    rec = record(lead_drafts=drafts, annotations=())
    run = rec.to_run_record()
    assert [d.elapsed_s for d in run.drafts] == [2.5, 4.0]  # lead-id order, offsets in s
    s = score_run(run, key(), snap(), review_budget=5)
    g = s.grades[0]
    assert g.citations_resolve and g.observations_supported and g.verified
    assert s.n_verified_reviewed == 1 and s.n_abstain_appropriate_found == 1
    assert s.time_to_first_verified_lead_s == 2.5 and s.time_to_first_lead_s == 2.5
    assert load_run_record(rec.model_dump_json().encode()) == run


@pytest.mark.parametrize("span", [None, "quay"])
def test_unhashed_or_misread_span_is_unsupported(span: str | None) -> None:
    g = _grade(role_lead(span=span)).grades[0]
    assert g.citations_resolve and not g.observations_supported and not g.verified


def test_wrong_role_by_hash_is_an_unsupported_attribution() -> None:
    claim = {
        "kind": "handle_role",
        "subjects": [ROLE_CLAIM["subjects"][0], {"type": "value", "sha256": _h("night desk")}],
    }
    g = _grade(role_lead(claim)).grades[0]
    assert g.inference == "invalid" and g.unsupported_attribution


def test_v1_and_v2_mix_and_a_v2_annotation_is_refused() -> None:
    r = record()
    mixed = record(lead_drafts=(r.lead_drafts[1], abstain()), annotations=(r.annotations[0],))
    run = mixed.to_run_record()
    assert [d.elapsed_s for d in run.drafts] == [None, 4.0]
    s = score_run(run, key(), snap(), review_budget=5)
    assert s.n_verified_reviewed == 1 and s.time_to_first_verified_lead_s is None
    assert s.time_to_first_lead_s is None  # the only lead is v1, which records no offset
    with pytest.raises(ValueError, match="not annotated"):
        record(lead_drafts=(r.lead_drafts[1], abstain()), annotations=r.annotations).to_run_record()


def test_copied_exhibit_is_the_keys_derived_copy() -> None:
    e3, e1 = ref("E3", 0), ref("E1", 0)
    d = LeadDraftV2.model_validate(
        _base("L1", "draft", (e3, e1))
        | {
            "claim": {
                "kind": "copied_exhibit",
                "subjects": [
                    {"type": "exhibit", "file_id": "E3"},
                    {"type": "exhibit", "file_id": "E1"},
                ],
            },
            "observations": [
                {"artifact_id": e3.artifact_id(), "field": "account", "value": "desk"},
                {"artifact_id": e1.artifact_id(), "field": "account", "value": "desk"},
            ],
        }
    )
    g = _grade(d).grades[0]
    assert g.kind == "derived_copy" and g.verified


def test_text_span_never_carries_text() -> None:
    assert "text" not in CitationObservation.model_fields
    assert set(CitationObservation.model_fields) == {
        "artifact_id",
        "field",
        "value",
        "span",
        "span_sha256",
    }
