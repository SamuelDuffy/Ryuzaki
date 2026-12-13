"""Contract tests for the Phase 01 evidence schemas. Synthetic values only."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest
from pydantic import ValidationError
from textstyle_api.audit import canonical, sha256_hex
from textstyle_core.schemas import (
    AnalysisResult,
    CaseSnapshot,
    CoverageCount,
    EvidenceScope,
    MessageRef,
    ReplyLink,
    SnapshotSource,
    TextEligibility,
    Timestamp,
)
from textstyle_core.schemas.evidence import canonical_json, digest_id

CASE = "a" * 32
T = datetime(2026, 3, 1, 7, 30, tzinfo=UTC)


def _src(fid: str) -> SnapshotSource:
    return SnapshotSource(
        file_id=fid, file_sha256="b" * 64, importer="discord", parse_revision="c" * 32
    )


def _ref(**kw: Any) -> MessageRef:
    base: dict[str, Any] = {
        "case_id": CASE,
        "file_id": "E1",
        "file_sha256": "b" * 64,
        "parse_revision": "c" * 32,
        "row_index": 0,
    }
    return MessageRef(**(base | kw))


def test_canonical_hashing_matches_the_audit_trail() -> None:
    obj = {"b": [1, "é"], "a": None}
    assert canonical_json(obj) == canonical(obj)
    assert digest_id(obj) == sha256_hex(canonical(obj))[:32]


def test_snapshot_is_content_addressed_and_sorted() -> None:
    snap = CaseSnapshot.build(CASE, [_src("E10"), _src("E2")])
    assert [s.file_id for s in snap.sources] == ["E2", "E10"]
    assert CaseSnapshot.build(CASE, [_src("E2"), _src("E10")]) == snap
    assert CaseSnapshot.build(CASE, [_src("E2")]).snapshot_id != snap.snapshot_id
    assert CaseSnapshot.build(CASE, [_src("E2")], links_sha256="d" * 64).snapshot_id != (
        CaseSnapshot.build(CASE, [_src("E2")]).snapshot_id
    )
    with pytest.raises(ValidationError):
        CaseSnapshot(**{**snap.model_dump(), "snapshot_id": "0" * 32})
    with pytest.raises(ValidationError):
        CaseSnapshot(**{**snap.model_dump(), "sources": list(reversed(snap.sources))})


def test_timestamp_states() -> None:
    Timestamp(utc=T, status="explicit")
    Timestamp(utc=T, status="assumed", reason="zoneless_read_as_utc")
    Timestamp(utc=None, status="unknown", reason="absent")
    for bad in (
        {"utc": T, "status": "assumed"},
        {"utc": T, "status": "explicit", "reason": "absent"},
        {"utc": None, "status": "explicit"},
        {"utc": T, "status": "unknown", "reason": "absent"},
        {"utc": None, "status": "unknown"},
        {"utc": T.replace(tzinfo=None), "status": "explicit"},
    ):
        with pytest.raises(ValidationError):
            Timestamp(**bad)


def test_scope_normalization_and_half_open_range() -> None:
    plus2 = timezone(timedelta(hours=2))
    a = EvidenceScope(
        case_id=CASE,
        snapshot_id="d" * 32,
        file_ids=("E10", "E2", "E2"),
        start=datetime(2026, 3, 1, 2, tzinfo=plus2),
        end=datetime(2026, 3, 2, tzinfo=UTC),
    )
    b = EvidenceScope(
        case_id=CASE,
        snapshot_id="d" * 32,
        file_ids=("E2", "E10"),
        start=datetime(2026, 3, 1, tzinfo=UTC),
        end=datetime(2026, 3, 2, tzinfo=UTC),
    )
    assert a == b and a.digest() == b.digest() and a.file_ids == ("E2", "E10")
    start = Timestamp(utc=datetime(2026, 3, 1, tzinfo=UTC), status="explicit")
    end = Timestamp(utc=datetime(2026, 3, 2, tzinfo=UTC), status="explicit")
    undated = Timestamp(utc=None, status="unknown", reason="absent")
    assert a.admits("E2", "x" * 32, start) and not a.admits("E2", "x" * 32, end)
    assert not a.admits("E3", "x" * 32, start)
    assert a.admits("E2", "x" * 32, undated)
    assert not a.model_copy(update={"undated": "exclude"}).admits("E2", "x" * 32, undated)
    assert not a.model_copy(update={"undated": "only"}).admits("E2", "x" * 32, start)
    for bad in (
        {"start": datetime(2026, 3, 1)},
        {"start": end.utc, "end": start.utc},
        {"file_ids": ("X1",)},
        {"account_refs": ("nothex",)},
    ):
        with pytest.raises(ValidationError):
            EvidenceScope(case_id=CASE, snapshot_id="d" * 32, **bad)


def test_reply_and_eligibility_invariants() -> None:
    ReplyLink(status="resolved", native_target_id="1", target=_ref(), n_candidates=1)
    ReplyLink(status="ambiguous", native_target_id="1", n_candidates=2)
    ReplyLink(status="target_missing", native_target_id="1", n_candidates=0)
    for bad in (
        {"status": "resolved", "n_candidates": 1},
        {"status": "ambiguous", "n_candidates": 1},
        {"status": "target_missing", "target": _ref(), "n_candidates": 0},
    ):
        with pytest.raises(ValidationError):
            ReplyLink(native_target_id="1", **bad)
    with pytest.raises(ValidationError):
        TextEligibility(eligible=False)
    with pytest.raises(ValidationError):
        TextEligibility(eligible=True, exclusion_reason="media")
    with pytest.raises(ValidationError):
        _ref(row_index=-1)


def _result(**kw: Any) -> AnalysisResult:
    scope = EvidenceScope(case_id=CASE, snapshot_id="d" * 32)
    fields: dict[str, Any] = {
        "feature": "import_coverage",
        "feature_revision": "1",
        "case_id": CASE,
        "snapshot_id": "d" * 32,
        "scope": scope,
        "config_sha256": "e" * 64,
        "status": "ready",
        "observation_class": "observed_fact",
        "coverage": (CoverageCount(name="events", count=2, unit="messages"),),
        "evidence_refs": (_ref(),),
    }
    return AnalysisResult.seal(**(fields | kw))


def test_analysis_result_envelope() -> None:
    r = _result()
    assert r.schema_version == "analysis-result-v1"
    assert _result().result_id == r.result_id
    assert _result(status="partial", reasons=("source_unavailable",)).result_id != r.result_id
    with pytest.raises(ValidationError):
        AnalysisResult(**{**r.model_dump(), "status": "partial", "reasons": ("x",)})
    with pytest.raises(ValidationError):
        _result(status="insufficient")  # not ready without a reason
    with pytest.raises(ValidationError):
        _result(evidence_refs=(_ref(case_id="f" * 32),))
    with pytest.raises(ValidationError):
        CoverageCount(name="x", count=3, unit="messages", denominator=2, denominator_name="y")
