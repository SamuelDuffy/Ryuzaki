"""Contract rules of the evidence-first notes review (schemas/investigation_notes.py)."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError
from ryuzaki_core.schemas.artifacts import ArtifactRef, MessageLocator
from ryuzaki_core.schemas.investigation import AgentSpec
from ryuzaki_core.schemas.investigation_notes import (
    EvidencePassFreeze,
    FrozenLead,
    NotesAuthorization,
    NotesReconciliation,
    PriorRecordRef,
    ReconciliationRow,
    build_freeze,
    freeze_digest_of,
)

CASE = "c" * 32
REF = ArtifactRef(
    case_id=CASE,
    file_id="E1",
    file_sha256="a" * 64,
    parse_revision="b" * 32,
    locator=MessageLocator(row_index=3),
)
FINDING = PriorRecordRef(
    kind="finding", record_id="d" * 32, revision=1, refs=(REF,), content_sha256="e" * 64
)


def _freeze(**over: Any) -> EvidencePassFreeze:
    fields: dict[str, Any] = {
        "job_id": "1" * 32,
        "case_id": CASE,
        "snapshot_id": "2" * 32,
        "authorized_exhibits": ("E1", "E2"),
        "agent": AgentSpec(kind="deterministic_baseline", version="search-rules-v2"),
        "queries_sha256": ("3" * 64,),
        "run_status": "completed",
        "tool_calls_sha256": "4" * 64,
        "leads": (FrozenLead(lead_id="L1", status="draft", draft_digest="5" * 32, cited=(REF,)),),
        "frozen_at": "2026-01-01T00:00:00+00:00",
    }
    return build_freeze(**{**fields, **over})


def test_the_freeze_digest_names_the_content_not_the_time() -> None:
    a = _freeze()
    assert a.freeze_digest == freeze_digest_of(a)
    assert _freeze(frozen_at="2027-01-01T00:00:00+00:00").freeze_digest == a.freeze_digest
    assert _freeze(snapshot_id="9" * 32).freeze_digest != a.freeze_digest
    assert _freeze(queries_sha256=()).freeze_digest != a.freeze_digest
    raw = a.model_dump(mode="json")
    with pytest.raises(ValidationError):
        EvidencePassFreeze.model_validate({**raw, "run_status": "inconclusive"})
    with pytest.raises(ValidationError):
        _freeze(queries_sha256=("not a hash",))
    foreign = REF.model_copy(update={"case_id": "f" * 32})
    with pytest.raises(ValidationError):
        _freeze(
            leads=(
                FrozenLead(lead_id="L1", status="draft", draft_digest="5" * 32, cited=(foreign,)),
            )
        )


def test_an_authorization_states_purpose_role_sources_and_exhibits() -> None:
    base: dict[str, Any] = {
        "authorization_id": "6" * 32,
        "job_id": "1" * 32,
        "case_id": CASE,
        "purpose": "reconcile_with_notes",
        "role": "case_examiner",
        "sources": ("hypotheses", "case_notes"),
        "exhibits": ("E10", "E2"),
        "authorized_at": "2026-01-01T00:00:00+00:00",
    }
    auth = NotesAuthorization(**base)
    assert auth.sources == ("case_notes", "hypotheses") and auth.exhibits == ("E2", "E10")
    for bad in (
        {"purpose": "browse"},
        {"role": "agent"},
        {"sources": ()},
        {"sources": ("findings", "findings")},
        {"sources": ("emails",)},
        {"exhibits": ()},
        {"exhibits": ("X1",)},
    ):
        with pytest.raises(ValidationError):
            NotesAuthorization(**{**base, **bad})


def test_a_row_names_both_sides_unless_it_is_not_addressed() -> None:
    ok = ReconciliationRow(
        row_id="R1",
        state="already_recorded",
        basis="shared_citation",
        lead_id="L1",
        evidence_refs=(REF,),
        prior=FINDING,
        prior_refs=(REF,),
    )
    assert ok.prior is not None
    ReconciliationRow(row_id="R2", state="not_addressed", basis="no_prior_record", lead_id="L1")
    ReconciliationRow(
        row_id="R3", state="not_addressed", basis="no_evidence_finding", prior=FINDING
    )
    for bad in (
        {"state": "contradicted", "basis": "shared_citation", "lead_id": "L1", "prior": FINDING},
        {"state": "already_recorded", "basis": "shared_citation", "lead_id": "L1"},
        {"state": "independently_supported", "basis": "other_matching_record", "prior": FINDING},
        {"state": "not_addressed", "basis": "no_prior_record", "lead_id": "L1", "prior": FINDING},
        {"state": "not_addressed", "basis": "no_prior_record", "prior": FINDING},
        {"state": "not_addressed", "basis": "no_evidence_finding", "lead_id": "L1"},
        {"state": "unresolved", "basis": "no_prior_record", "lead_id": "L1"},
    ):
        with pytest.raises(ValidationError):
            ReconciliationRow(row_id="R9", **bad)


def test_prior_records_carry_ids_refs_and_hashes_only() -> None:
    assert (
        "statement" not in PriorRecordRef.model_fields and "body" not in PriorRecordRef.model_fields
    )
    PriorRecordRef(
        kind="case_notes",
        record_id="notes",
        revision=2,
        content_sha256="e" * 64,
        span_start=0,
        span_end=4,
    )
    for bad in (
        {"kind": "case_notes", "record_id": "notes", "refs": (REF,)},
        {"kind": "case_notes", "record_id": "d" * 32},
        {"kind": "hypothesis_observation", "record_id": "d" * 32},
        {"kind": "finding", "record_id": "notes"},
        {"kind": "finding", "record_id": "d" * 32, "span_start": 3},
        {"kind": "finding", "record_id": "d" * 32, "span_start": 3, "span_end": 3},
    ):
        with pytest.raises(ValidationError):
            PriorRecordRef(revision=1, content_sha256="e" * 64, **bad)


def test_an_unfinished_reconciliation_keeps_no_rows() -> None:
    base: dict[str, Any] = {
        "job_id": "1" * 32,
        "case_id": CASE,
        "snapshot_id": "2" * 32,
        "freeze_digest": "7" * 32,
        "authorization_id": "6" * 32,
        "agent": AgentSpec(kind="deterministic_baseline", version="search-rules-v2"),
        "n_prior_records": 0,
        "reconciled_at": "2026-01-01T00:00:00+00:00",
    }
    row = ReconciliationRow(
        row_id="R1", state="not_addressed", basis="no_prior_record", lead_id="L1"
    )
    done = NotesReconciliation(status="completed", rows=(row,), **base)
    assert done.counts()["not_addressed"] == 1
    with pytest.raises(ValidationError):
        NotesReconciliation(status="inconclusive", reason="snapshot_changed", rows=(row,), **base)
    with pytest.raises(ValidationError):
        NotesReconciliation(status="completed", reason="snapshot_changed", **base)
    with pytest.raises(ValidationError):
        NotesReconciliation(status="completed", rows=(row, row), **base)
