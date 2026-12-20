"""Contract tests for schemas/investigation_v2.py (LeadDraft v2)."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError
from ryuzaki_core.schemas.artifacts import ArtifactRef, MessageLocator
from ryuzaki_core.schemas.investigation import LeadDraft
from ryuzaki_core.schemas.investigation_v2 import LeadDraftV2, TypedClaim, load_lead_draft

CASE = "a" * 32
OTHER = "b" * 32
SNAP = "c" * 32
JOB = "d" * 32
H = "f" * 64


def _ref(case: str = CASE, row: int = 0) -> ArtifactRef:
    return ArtifactRef(
        case_id=case,
        file_id="E1",
        file_sha256="0" * 64,
        parse_revision="1" * 32,
        locator=MessageLocator(row_index=row),
    )


def _v1() -> dict[str, Any]:
    return {
        "lead_id": "L1",
        "job_id": JOB,
        "case_id": CASE,
        "snapshot_id": SNAP,
        "question": "q",
        "scoped_claim": "c",
        "observed_facts": [_ref().model_dump(mode="json")],
        "uncertainty": "u",
        "supporting_refs": [_ref().model_dump(mode="json")],
        "contrary_refs": [_ref(row=1).model_dump(mode="json")],
        "alternative_explanation": "a",
        "discriminator": "d",
        "status": "draft",
    }


def _v2(**kw: Any) -> dict[str, Any]:
    base = _v1() | {
        "schema_version": "investigation-lead-v2",
        "claim": {
            "kind": "copied_exhibit",
            "subjects": [
                {"type": "exhibit", "file_id": "E3"},
                {"type": "exhibit", "file_id": "E1"},
            ],
        },
        "observations": [
            {
                "artifact_id": _ref().artifact_id(),
                "field": "text",
                "span": {"view_sha256": H, "start": 0, "end": 4},
                "span_sha256": H,
            },
            {
                "artifact_id": _ref(row=1).artifact_id(),
                "field": "time_utc",
                "value": "2024-01-01T00:00:00Z",
            },
        ],
        "created_offset_ms": 12,
    }
    return base | kw


def test_versions_load_by_schema_version() -> None:
    v1 = load_lead_draft(_v1())
    assert type(v1) is LeadDraft and v1.schema_version == "investigation-v1"
    v2 = load_lead_draft(_v2())
    assert isinstance(v2, LeadDraftV2) and isinstance(v2, LeadDraft)
    assert v2.observation_of(_ref().artifact_id()) is not None
    # A v1 draft with v2 fields, or a v2 draft without them, is refused.
    with pytest.raises(ValidationError):
        load_lead_draft({**_v2(), "schema_version": "investigation-v1"})
    with pytest.raises(ValidationError):
        load_lead_draft({**_v1(), "schema_version": "investigation-lead-v2"})


def test_digest_ignores_offset_only() -> None:
    a = load_lead_draft(_v2())
    assert a.draft_digest() == load_lead_draft(_v2(created_offset_ms=99)).draft_digest()
    assert a.draft_digest() != load_lead_draft(_v2(status="unresolved")).draft_digest()


@pytest.mark.parametrize(
    "subjects",
    [
        [{"type": "exhibit", "file_id": "E3"}],
        [{"type": "exhibit", "file_id": "E3"}, {"type": "account", "label": "x"}],
        [{"type": "exhibit", "file_id": "E3"}] * 3,
    ],
)
def test_subjects_fit_the_kind(subjects: list[dict[str, Any]]) -> None:
    with pytest.raises(ValidationError):
        TypedClaim.model_validate({"kind": "copied_exhibit", "subjects": subjects})


def test_claim_kinds_are_closed() -> None:
    with pytest.raises(ValidationError):
        TypedClaim.model_validate({"kind": "guilt", "subjects": [{"type": "any"}]})
    ok = TypedClaim.model_validate(
        {"kind": "handle_role", "subjects": [{"type": "account", "label": "a"}, {"type": "any"}]}
    )
    assert ok.kind == "handle_role"


def test_text_is_by_hash_and_span_only() -> None:
    aid = _ref().artifact_id()
    with pytest.raises(ValidationError, match="text-bearing"):
        load_lead_draft(_v2(observations=[{"artifact_id": aid, "field": "text", "value": "x"}]))
    with pytest.raises(ValidationError):
        load_lead_draft(_v2(observations=[{"artifact_id": aid, "field": "account"}]))
    bad_span = {"view_sha256": H, "start": 4, "end": 4}
    with pytest.raises(ValidationError):
        load_lead_draft(_v2(observations=[{"artifact_id": aid, "field": "text", "span": bad_span}]))


def test_observations_name_cited_artifacts_once() -> None:
    obs = {"artifact_id": _ref(row=7).artifact_id(), "field": "account", "value": "a"}
    with pytest.raises(ValidationError, match="does not cite"):
        load_lead_draft(_v2(observations=[obs]))
    dup = {"artifact_id": _ref().artifact_id(), "field": "account", "value": "a"}
    with pytest.raises(ValidationError, match="one observation"):
        load_lead_draft(_v2(observations=[dup, dup]))
    src = _ref(case=OTHER).model_dump(mode="json")
    claim = {
        "kind": "handle_role",
        "subjects": [{"type": "any"}, {"type": "value", "sha256": H, "source": src}],
    }
    with pytest.raises(ValidationError, match="lead's case"):
        load_lead_draft(_v2(claim=claim))
