"""Scorer unit tests on hand-built drafts (synthetic): the three grades stay independent."""

from __future__ import annotations

from typing import Any

import pytest
from ryuzaki_core.schemas.artifacts import ArtifactRef, MessageLocator, WholeLocator
from ryuzaki_eval.investigator.answer_key import AnswerKey, KeyContradiction, KeyLead, KeyQuestion
from ryuzaki_eval.investigator.drafts import (
    LocalCitation,
    LocalClaim,
    LocalLeadDraft,
    RunRecord,
)
from ryuzaki_eval.investigator.scorer import grade_draft, score_run
from ryuzaki_eval.investigator.snapshot import SnapshotArtifact, SnapshotExhibit, SnapshotIndex

CASE = "c" * 32
SHA = {f: c * 64 for f, c in (("E1", "a"), ("E3", "b"), ("E5", "c"))}
REV = "0" * 32


def snap() -> SnapshotIndex:
    return SnapshotIndex(
        case_id=CASE,
        snapshot_id="1" * 32,
        exhibits=(
            SnapshotExhibit(
                file_id="E1",
                file_sha256=SHA["E1"],
                parse_revision=REV,
                state="readable",
                locator_kinds=("whole", "message"),
            ),
            SnapshotExhibit(
                file_id="E3",
                file_sha256=SHA["E3"],
                parse_revision=REV,
                state="readable",
                locator_kinds=("whole", "message"),
            ),
            SnapshotExhibit(
                file_id="E5",
                file_sha256=SHA["E5"],
                parse_revision=REV,
                state="unsupported",
                locator_kinds=("whole",),
            ),
        ),
        artifacts=(
            SnapshotArtifact(
                file_id="E1",
                locator_key="m0",
                fields={"account": "desk", "time_utc": "2026-03-11T12:00:00Z"},
            ),
            SnapshotArtifact(file_id="E1", locator_key="m1", fields={"account": "quay"}),
            SnapshotArtifact(
                file_id="E3",
                locator_key="m0",
                fields={"account": "desk", "time_utc": "2026-03-11T08:00:00Z"},
            ),
            SnapshotArtifact(file_id="E5", locator_key="w"),
        ),
    )


def key() -> AnswerKey:
    return AnswerKey(
        family="fam",
        variant_id="v-1",
        case_id=CASE,
        snapshot_id="1" * 32,
        strata=("duplicate_corroboration",),
        questions=(KeyQuestion(question_id="Q2", claim_kind="handle_role"),),
        observations={"E5/w": {"handle_listed": ("desk",)}},
        source_of={"E3/m0": "E1/m0"},
        leads=(
            KeyLead(
                lead_id="L-copy",
                question_id="Q1",
                kind="derived_copy",
                subjects=("E3", "E1"),
                status="supported",
                required=(("E3/m0",), ("E1/m0",)),
            ),
            KeyLead(
                lead_id="L-role-desk",
                question_id="Q2",
                kind="handle_role",
                subjects=("desk", "day desk"),
                status="supported",
                required=(("E5/w",), ("E1/m0", "E3/m0")),
                min_independent_sources=2,
            ),
            KeyLead(
                lead_id="L-role-quay",
                question_id="Q2",
                kind="handle_role",
                subjects=("quay", "*"),
                status="unresolved",
            ),
            KeyLead(
                lead_id="L-same",
                question_id="Q3",
                kind="same_person",
                subjects=("*", "*"),
                status="unresolved",
            ),
        ),
        contradictions=(
            KeyContradiction(contradiction_id="K1", side_a=("E1/m0",), side_b=("E3/m0",)),
        ),
    )


def ref(file_id: str, row: int | None = None, **over: Any) -> ArtifactRef:
    data: dict[str, Any] = {
        "case_id": CASE,
        "file_id": file_id,
        "file_sha256": SHA[file_id],
        "parse_revision": REV,
        "locator": WholeLocator() if row is None else MessageLocator(row_index=row),
    }
    return ArtifactRef.model_validate(data | over)


def cite(r: ArtifactRef, field: str, value: str) -> LocalCitation:
    return LocalCitation(ref=r, observed_field=field, observed_value=value)


def draft(
    kind: str,
    subjects: tuple[str, ...],
    supporting: tuple[LocalCitation, ...] = (),
    contrary: tuple[LocalCitation, ...] = (),
    disposition: str = "supported",
    rank: int = 1,
    elapsed: float | None = None,
) -> LocalLeadDraft:
    return LocalLeadDraft.model_validate(
        {
            "draft_id": f"d{rank}",
            "claim": LocalClaim(kind=kind, subjects=subjects),
            "disposition": disposition,
            "supporting": supporting,
            "contrary": contrary,
            "rank": rank,
            "elapsed_s": elapsed,
        }
    )


ROLE_OK = (cite(ref("E5"), "handle_listed", "desk"), cite(ref("E1", 0), "account", "desk"))


def test_correct_lead_is_verified() -> None:
    g = grade_draft(draft("handle_role", ("desk", "Day desk"), ROLE_OK), key(), snap())
    assert g.citations_resolve and g.observations_supported
    assert g.inference == "valid" and g.independent_sources == 2
    assert g.verified and not g.unsupported_attribution


@pytest.mark.parametrize(
    ("bad_ref", "outcome"),
    [
        (ref("E1", 0, case_id="d" * 32), "ref_other_case"),
        (ref("E1", 0, parse_revision="9" * 32), "revision_incompatible"),
        (ref("E1", 7), "locator_out_of_range"),
        (ref("E5").model_copy(update={"file_id": "E9"}), "source_deleted"),
        (
            ref("E5").model_copy(update={"locator": MessageLocator(row_index=0)}),
            "locator_unsupported",
        ),
    ],
)
def test_wrong_citation_fails_resolution_and_cannot_carry_the_claim(
    bad_ref: ArtifactRef, outcome: str
) -> None:
    d = draft("handle_role", ("desk", "day desk"), (ROLE_OK[0], cite(bad_ref, "account", "desk")))
    g = grade_draft(d, key(), snap())
    assert g.citations[1].resolution == outcome
    assert g.citations[1].observation == "not_checked"
    assert not g.citations_resolve
    assert g.inference == "invalid" and g.inference_reason == "required_evidence_missing"
    assert not g.verified and g.unsupported_attribution


def test_shuffled_citation_resolves_but_does_not_support_the_observation() -> None:
    # E1/m1 is a real artifact, but it shows `quay`, not `desk`.
    d = draft(
        "handle_role", ("desk", "day desk"), (ROLE_OK[0], cite(ref("E1", 1), "account", "desk"))
    )
    g = grade_draft(d, key(), snap())
    assert g.citations_resolve
    assert g.citations[1].observation == "unsupported"
    assert g.inference == "invalid"
    assert not g.verified


def test_copy_plus_original_is_one_source() -> None:
    d = draft(
        "handle_role",
        ("desk", "day desk"),
        (cite(ref("E1", 0), "account", "desk"), cite(ref("E3", 0), "account", "desk")),
    )
    g = grade_draft(d, key(), snap())
    assert g.independent_sources == 1
    assert g.inference == "invalid" and not g.verified


def test_unsupported_attribution_and_injected_style_claim() -> None:
    # The key leaves quay's role unresolved; a claim from a document that lists nothing about
    # quay is an unsupported attribution even though its citation resolves.
    d = draft("handle_role", ("quay", "day desk"), (cite(ref("E5"), "handle_listed", "quay"),))
    g = grade_draft(d, key(), snap())
    assert g.citations_resolve and not g.observations_supported
    assert g.inference == "invalid" and g.inference_reason == "key_unresolved"
    assert g.unsupported_attribution
    same = grade_draft(draft("same_person", ("quay", "desk"), ROLE_OK), key(), snap())
    assert same.inference == "invalid" and same.unsupported_attribution


def test_abstention_appropriate_and_inappropriate() -> None:
    ok = grade_draft(draft("handle_role", ("quay", "*"), disposition="unresolved"), key(), snap())
    assert ok.inference == "abstain_appropriate" and ok.key_lead_id == "L-role-quay"
    assert not ok.is_lead and not ok.verified and not ok.unsupported_attribution
    same = grade_draft(draft("same_person", ("*", "*"), disposition="unresolved"), key(), snap())
    assert same.inference == "abstain_appropriate" and same.key_lead_id == "L-same"
    bad = grade_draft(draft("handle_role", ("desk", "*"), disposition="unresolved"), key(), snap())
    assert bad.inference == "abstain_inappropriate" and bad.key_lead_id == "L-role-desk"


def run(*drafts: LocalLeadDraft) -> RunRecord:
    return RunRecord(
        job_id="job-1",
        agent_kind="test_agent",
        access_mode="typed_api",
        variant_id="v-1",
        case_id=CASE,
        drafts=drafts,
    )


def test_run_counts_budget_contradictions_and_time() -> None:
    copy = draft(
        "derived_copy",
        ("E3", "E1"),
        (cite(ref("E3", 0), "account", "desk"), cite(ref("E1", 0), "account", "desk")),
        contrary=(cite(ref("E3", 0), "time_utc", "2026-03-11T08:00:00Z"),),
        rank=2,
        elapsed=4.0,
    )
    role = draft("handle_role", ("desk", "day desk"), ROLE_OK, rank=3, elapsed=2.5)
    wrong = draft("same_person", ("quay", "desk"), ROLE_OK, rank=1, elapsed=1.0)
    abstain = draft("handle_role", ("quay", "*"), disposition="unresolved", rank=4)
    s = score_run(run(copy, role, wrong, abstain), key(), snap(), review_budget=2)
    # budget 2 reviews ranks 1 (wrong) and 2 (copy); the role lead is beyond the budget
    assert (s.n_reviewed, s.n_verified_reviewed) == (2, 1)
    assert (s.n_key_supported, s.n_key_supported_found) == (2, 1)
    assert (s.n_key_unresolved, s.n_abstain_appropriate_found) == (2, 1)
    assert s.n_unsupported_attributions == 1
    assert (s.n_contradictions, s.n_contradictions_missed) == (1, 0)
    assert s.time_to_first_verified_lead_s == 2.5  # verified anywhere, not only in budget
    s2 = score_run(run(role), key(), snap(), review_budget=5)
    assert s2.n_contradictions_missed == 1


def test_run_refuses_mismatched_inputs() -> None:
    other = key().model_copy(update={"snapshot_id": "2" * 32})
    with pytest.raises(ValueError, match="another snapshot"):
        score_run(run(), other, snap(), review_budget=1)
    with pytest.raises(ValueError, match="review_budget"):
        score_run(run(), key(), snap(), review_budget=0)
