"""Contract tests for schemas/investigation.py (AI-1)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError
from ryuzaki_core.schemas.artifacts import ArtifactRef, MessageLocator
from ryuzaki_core.schemas.investigation import (
    AgentSpec,
    InvestigationBudget,
    InvestigationJob,
    InvestigationObjective,
    InvestigationRun,
    InvestigationSpend,
    InvestigationToolCall,
    LeadDraft,
)

CASE = "a" * 32
OTHER = "b" * 32
SNAP = "c" * 32
JOB = "d" * 32


def _ref(case: str = CASE, row: int = 0) -> ArtifactRef:
    return ArtifactRef(
        case_id=case,
        file_id="E1",
        file_sha256="0" * 64,
        parse_revision="1" * 32,
        locator=MessageLocator(row_index=row),
    )


def _budget() -> InvestigationBudget:
    return InvestigationBudget(
        max_tool_calls=10, max_records_returned=100, max_bytes_returned=10_000, max_wall_ms=5000
    )


def _lead(**kw: object) -> LeadDraft:
    base: dict[str, object] = {
        "lead_id": "L1",
        "job_id": JOB,
        "case_id": CASE,
        "snapshot_id": SNAP,
        "question": "q",
        "scoped_claim": "c",
        "observed_facts": (_ref(),),
        "uncertainty": "u",
        "supporting_refs": (_ref(),),
        "contrary_refs": (),
        "alternative_explanation": "a",
        "discriminator": "d",
        "status": "draft",
    }
    base.update(kw)
    return LeadDraft.model_validate(base)


def test_job_sorts_exhibits_numerically_and_rejects_duplicates() -> None:
    job = InvestigationJob(
        job_id=JOB,
        case_id=CASE,
        snapshot_id=SNAP,
        authorized_exhibits=("E10", "E2", "E1"),
        agent=AgentSpec(kind="deterministic_baseline", version="baseline-v1"),
        budget=_budget(),
        objective=InvestigationObjective(question="q", queries=("gate",)),
        created_at="2026-12-19T00:00:00Z",
    )
    assert job.authorized_exhibits == ("E1", "E2", "E10")
    assert len(job.objective_sha256()) == 64
    with pytest.raises(ValidationError):
        job.model_copy(update={}).model_validate(
            {**job.model_dump(), "authorized_exhibits": ("E1", "E1")}
        )


def test_agent_spec_pins_model_revision_only_for_models() -> None:
    with pytest.raises(ValidationError):
        AgentSpec(kind="local_model", version="v1")
    with pytest.raises(ValidationError):
        AgentSpec(kind="deterministic_baseline", version="v1", model_revision="x")
    AgentSpec(kind="local_model", version="v1", model_revision="rev")


def test_tool_call_has_no_text_fields() -> None:
    fields = set(InvestigationToolCall.model_fields)
    assert not fields & {"query", "text", "snippet", "params", "reasoning"}


def test_lead_rules() -> None:
    lead = _lead()
    assert lead.draft_digest() != _lead(scoped_claim="c2").draft_digest()
    with pytest.raises(ValidationError):
        _lead(supporting_refs=(_ref(OTHER),))
    with pytest.raises(ValidationError):
        _lead(supporting_refs=())
    with pytest.raises(ValidationError):
        _lead(contrary_refs=(_ref(),))
    unresolved = _lead(status="unresolved", supporting_refs=(), observed_facts=())
    assert unresolved.status == "unresolved"


def test_run_reason_matches_status() -> None:
    spend = InvestigationSpend(
        n_tool_calls=0, n_records_returned=0, n_bytes_returned=0, wall_ms=0, n_refused=0
    )
    with pytest.raises(ValidationError):
        InvestigationRun(
            job_id=JOB,
            case_id=CASE,
            snapshot_id=SNAP,
            status="inconclusive",
            spend=spend,
            n_leads=0,
        )
    InvestigationRun(
        job_id=JOB,
        case_id=CASE,
        snapshot_id=SNAP,
        status="inconclusive",
        inconclusive_reason="no_hits",
        spend=spend,
        n_leads=0,
    )
