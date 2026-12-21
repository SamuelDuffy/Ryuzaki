"""Phase 06 boundary review routes on the synthetic harbour-desk stream (E3): the sequence
view, examiner marks and groups saved separately, adjacency and coverage-floor refusals,
conflicts, audit without reasons, and no message text in any response. Every file is synthetic."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from ryuzaki_api.audit import AuditLog
from ryuzaki_api.settings import Settings

from .conftest import FakeClock
from .test_style_change import STREAM_TEXTS, _harbour_case

REASON = "SENTINEL-REASON-b06: the punctuation changes here (synthetic)."


@pytest.fixture
def cc(make_client: Callable[..., TestClient], tmp_path: Path, clock: FakeClock) -> TestClient:
    return make_client(
        settings=Settings(cases_dir=tmp_path / "store"),
        audit=AuditLog(clock, tmp_path / "audit.jsonl"),
    )


def _get(c: TestClient, case_id: str, acct: str) -> dict[str, Any]:
    r = c.get(f"/v1/cases/{case_id}/boundary-review", params={"account_ref": acct})
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    body: dict[str, Any] = r.json()
    return body


def _mark(units: list[dict[str, Any]], pos: int, **kw: Any) -> dict[str, Any]:
    """A mark before unit `pos` (1-based)."""
    return {
        "before": units[pos - 2]["ref"],
        "after": units[pos - 1]["ref"],
        "basis": "punctuation",
        "reason": REASON,
    } | kw


def _put(c: TestClient, case_id: str, what: str, body: dict[str, Any]) -> Any:
    return c.put(f"/v1/cases/{case_id}/boundary-review/{what}", json=body)


def test_sequence_view_is_ordered_metadata_without_text(cc: TestClient) -> None:
    case_id, acct = _harbour_case(cc)
    body = _get(cc, case_id, acct)
    seq = body["sequence"]
    assert seq["state"] == "ready" and seq["mode"] == "chat" and seq["file_id"] == "E3"
    assert seq["observation_class"] == "examiner_assertion" and seq["claim_enabled"] is False
    positions = [u["position"] for u in seq["units"]]
    assert positions == list(range(1, len(seq["units"]) + 1))
    times = [(u["utc"], u["ref"]["row_index"]) for u in seq["units"]]
    assert times == sorted(times)
    assert seq["counts"]["n_units"] == len(seq["units"])
    assert len(seq["segments"]) == 1 and seq["marks"] == [] and seq["groups"] == []
    assert body["marks_revision"] == 0 and body["groups_revision"] == 0
    assert not any(t in str(body) for t in STREAM_TEXTS)


def test_marks_and_groups_are_saved_separately(cc: TestClient, tmp_path: Path) -> None:
    case_id, acct = _harbour_case(cc)
    units = _get(cc, case_id, acct)["sequence"]["units"]
    n = len(units)
    a, b = n // 3, 2 * n // 3
    r = _put(
        cc,
        case_id,
        "marks",
        {"account_ref": acct, "base_revision": 0, "marks": [_mark(units, a), _mark(units, b)]},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    segs = body["sequence"]["segments"]
    assert [s["first_position"] for s in segs] == [1, a, b]
    assert body["marks_revision"] == 1 and body["groups_revision"] == 0
    assert body["sequence"]["groups"] == []

    # Grouping: segment 3 resembles segment 1 (examiner-made). Marks are not touched.
    members = [segs[0]["first_ref"], segs[2]["first_ref"]]
    g = {"label": "Style A", "members": members, "reason": REASON}
    r = _put(cc, case_id, "groups", {"account_ref": acct, "base_revision": 0, "groups": [g]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["groups_revision"] == 1 and body["marks_revision"] == 1
    assert body["sequence"]["segments"] == segs
    view = body["sequence"]["groups"][0]
    assert [(m["status"], m["segment"]) for m in view["members"]] == [("ok", 1), ("ok", 3)]

    # Removing the second mark changes segmentation only: the group is kept as saved and its
    # second member is reported missing, never re-mapped to another segment.
    kept = body["sequence"]["marks"][0]["mark"]
    r = _put(cc, case_id, "marks", {"account_ref": acct, "base_revision": 1, "marks": [kept]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert len(body["sequence"]["segments"]) == 2 and body["groups_revision"] == 1
    view = body["sequence"]["groups"][0]
    assert view["group"]["members"] == members
    assert [m["status"] for m in view["members"]] == ["ok", "segment_missing"]

    # The trail records counts and hashes, never the examiner's reason.
    trail = (tmp_path / "audit.jsonl").read_text(encoding="utf-8")
    assert "boundary_marks_saved" in trail and "style_groups_saved" in trail
    assert "SENTINEL-REASON" not in trail


def test_mark_must_be_between_adjacent_messages(cc: TestClient) -> None:
    case_id, acct = _harbour_case(cc)
    units = _get(cc, case_id, acct)["sequence"]["units"]
    bad = {"before": units[3]["ref"], "after": units[6]["ref"], "basis": "other", "reason": "x"}
    r = _put(cc, case_id, "marks", {"account_ref": acct, "base_revision": 0, "marks": [bad]})
    assert r.status_code == 422 and r.json()["code"] == "not_adjacent"
    two = [_mark(units, 5), _mark(units, 5, basis="casing")]
    r = _put(cc, case_id, "marks", {"account_ref": acct, "base_revision": 0, "marks": two})
    assert r.status_code == 422 and r.json()["code"] == "invalid_marks"


def test_stale_revision_is_refused(cc: TestClient) -> None:
    case_id, acct = _harbour_case(cc)
    units = _get(cc, case_id, acct)["sequence"]["units"]
    body = {"account_ref": acct, "base_revision": 0, "marks": [_mark(units, 10)]}
    assert _put(cc, case_id, "marks", body).status_code == 200
    r = _put(cc, case_id, "marks", body)
    assert r.status_code == 409 and r.json()["code"] == "boundary_review_conflict"


def test_group_refuses_short_or_unknown_segments(cc: TestClient) -> None:
    case_id, acct = _harbour_case(cc)
    units = _get(cc, case_id, acct)["sequence"]["units"]
    # A one-message segment (positions 2..2) is below the floor and stays ungrouped.
    r = _put(
        cc,
        case_id,
        "marks",
        {"account_ref": acct, "base_revision": 0, "marks": [_mark(units, 2), _mark(units, 3)]},
    )
    segs = r.json()["sequence"]["segments"]
    assert [s["status"] for s in segs] == ["insufficient_text", "insufficient_text", "sufficient"]
    g = {"label": "Style A", "members": [segs[1]["first_ref"], segs[2]["first_ref"]], "reason": "x"}
    r = _put(cc, case_id, "groups", {"account_ref": acct, "base_revision": 0, "groups": [g]})
    assert r.status_code == 422 and r.json()["code"] == "insufficient_segment"
    g["members"] = [units[9]["ref"], segs[2]["first_ref"]]
    r = _put(cc, case_id, "groups", {"account_ref": acct, "base_revision": 0, "groups": [g]})
    assert r.status_code == 422 and r.json()["code"] == "segment_missing"


def test_unknown_account_and_bad_input(cc: TestClient) -> None:
    case_id, _ = _harbour_case(cc)
    r = cc.get(f"/v1/cases/{case_id}/boundary-review", params={"account_ref": "b" * 32})
    assert r.status_code == 422 and r.json()["code"] == "unknown_account_ref"
    r = cc.get(f"/v1/cases/{case_id}/boundary-review", params={"account_ref": "nope"})
    assert r.status_code == 400
