"""Phase 01 step 5: the case export boundary on the synthetic Harbour Dispatch case.

Only the selected results are exported, as canonical JSON with no message text and no display
labels. The same selection on the same snapshot gives the same bytes; a result whose exhibit
was deleted, or whose sources changed since it was selected, reads unavailable with a reason;
the export is recorded in the trail before it is returned. Synthetic data only.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from textstyle_api.audit import AuditLog, canonical, sha256_hex
from textstyle_api.settings import Settings

from .conftest import FakeClock
from .test_evidence_foundation import HARBOUR, OTHER, TEXTS, _case, _ok, _view


@pytest.fixture
def audit(clock: FakeClock) -> AuditLog:
    return AuditLog(clock)


@pytest.fixture
def store_dir(tmp_path: Path) -> Path:
    return tmp_path / "store"


@pytest.fixture
def open_client(
    make_client: Callable[..., TestClient], store_dir: Path, audit: AuditLog
) -> Callable[[], TestClient]:
    return lambda: make_client(settings=Settings(cases_dir=store_dir), audit=audit)


@pytest.fixture
def cc(open_client: Callable[[], TestClient]) -> TestClient:
    return open_client()


def _export(c: TestClient, case_id: str, items: list[dict[str, Any]], **body: Any) -> Any:
    return c.post(f"/v1/cases/{case_id}/exports", json={"items": items, **body})


def _doc(c: TestClient, case_id: str, items: list[dict[str, Any]], **body: Any) -> dict[str, Any]:
    r = _export(c, case_id, items, **body)
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    out: dict[str, Any] = r.json()
    return out


COVERAGE_E1: dict[str, Any] = {"kind": "coverage", "scope": {"file_ids": ["E1"]}}
TIMELINE: dict[str, Any] = {"kind": "timeline", "granularity": "day"}


def test_export_is_canonical_deterministic_and_recorded(
    cc: TestClient, open_client: Callable[[], TestClient], audit: AuditLog
) -> None:
    case_id = _case(cc, HARBOUR)
    page = _ok(cc, case_id)
    ref = page["events"][1]["ref"]
    items = [COVERAGE_E1, TIMELINE, {"kind": "message", "ref": ref}]
    snap = page["snapshot"]["snapshot_id"]

    r1 = _export(cc, case_id, items, snapshot_id=snap)
    assert r1.status_code == 200, r1.text
    out = r1.json()
    # The response bytes are the canonical form, and the hash is over the document's.
    assert r1.content == canonical(out).encode()
    assert out["document_sha256"] == sha256_hex(canonical(out["document"]))
    # Same selection, same snapshot (also from a fresh app, cold cache): same document bytes.
    out2 = _doc(open_client(), case_id, items, snapshot_id=snap)
    assert canonical(out2["document"]) == canonical(out["document"])
    assert out2["document_sha256"] == out["document_sha256"]

    doc = out["document"]
    assert doc["export_version"] == "case-export-v1" and doc["contains_message_text"] is False
    assert doc["snapshot"]["snapshot_id"] == snap == doc["selected_snapshot_id"]
    assert doc["method"]["parser_version"] and doc["method"]["timeline_revision"]
    assert [i["kind"] for i in doc["items"]] == ["coverage", "timeline", "message"]
    assert [i["status"] for i in doc["items"]] == ["available"] * 3
    assert [i["observation_class"] for i in doc["items"]] == [
        "observed_fact",
        "derived_measurement",
        "observed_fact",
    ]
    # Provenance: each exhibit with its revision and the trail entry that added it.
    assert [s["file_id"] for s in doc["sources"]] == ["E1", "E2"]
    for s in doc["sources"]:
        assert s["in_snapshot"]["file_sha256"] == HARBOUR["exhibits"][s["file_id"]]["sha256"]
        assert [a["event"] for a in s["added"]] == ["case_file_added"] and s["deleted"] == []

    # Recorded before returning: two exports, each with its document hash, in the history.
    exports = [e for e in audit.entries() if e["event"] == "case_exported"]
    assert [e["export_sha256"] for e in exports] == [out["document_sha256"]] * 2
    assert exports[0]["n_items"] == 3 and exports[0]["entry_sha256"] == out["audit"]["entry_sha256"]
    history = cc.get(f"/v1/cases/{case_id}/history").json()["events"]
    assert [h["export_sha256"] for h in history if h["event"] == "case_exported"] == [
        out["document_sha256"]
    ] * 2


def test_exported_results_match_what_the_examiner_saw(cc: TestClient) -> None:
    case_id = _case(cc, HARBOUR)
    page = _ok(cc, case_id, file_id="E1", undated="exclude")
    timeline = cc.get(f"/v1/cases/{case_id}/timeline").json()["result"]
    items = [
        {
            "kind": "coverage",
            "scope": {"file_ids": ["E1"]},
            "undated": "exclude",
            "result_id": page["coverage"]["result_id"],
        },
        {**TIMELINE, "result_id": timeline["result_id"]},
        {**COVERAGE_E1, "result_id": "0" * 32},
    ]
    doc = _doc(cc, case_id, items)["document"]
    assert doc["items"][0]["result"] == page["coverage"]
    assert doc["items"][1]["result"] == timeline
    assert doc["items"][2]["status"] == "unavailable"
    assert doc["items"][2]["reason"] == "result_changed" and doc["items"][2]["result"] is None


def test_no_message_text_or_labels_in_the_export(
    cc: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG):
        case_id = _case(cc, HARBOUR)
        events = _ok(cc, case_id)["events"]
        _view(cc, case_id, events[0]["ref"])  # a viewed message is still exported without text
        items = [{"kind": "message", "ref": e["ref"]} for e in events]
        r = _export(cc, case_id, [*items, COVERAGE_E1, TIMELINE])
    assert r.status_code == 200
    assert not any(t in r.text for t in TEXTS)
    assert not any(t in caplog.text for t in TEXTS)
    for label in ("harbour-desk", "tide-replies", "quay-watch", "harbour-ops"):
        assert label not in r.text
    msg = r.json()["document"]["items"][0]
    assert msg["event"]["ref"] == events[0]["ref"]
    assert "account_label" not in msg["event"] and "text" not in msg["event"]["text"]
    assert [v["event"] for v in msg["views"]] == ["content_viewed"]


def test_deleted_exhibit_reads_unavailable(cc: TestClient) -> None:
    case_id = _case(cc, HARBOUR)
    page = _ok(cc, case_id)
    snap = page["snapshot"]["snapshot_id"]
    e2 = next(e["ref"] for e in page["events"] if e["ref"]["file_id"] == "E2")
    _view(cc, case_id, e2)
    assert cc.delete(f"/v1/cases/{case_id}/files/E2").status_code == 204

    items = [
        {"kind": "message", "ref": e2},
        {"kind": "coverage", "scope": {"file_ids": ["E2"]}},
        COVERAGE_E1,
    ]
    # Selected on the old snapshot: scoped results are not recomputed on other evidence.
    doc = _doc(cc, case_id, items, snapshot_id=snap)["document"]
    assert [(i["status"], i["reason"]) for i in doc["items"]] == [
        ("unavailable", "source_deleted"),
        ("unavailable", "snapshot_changed"),
        ("unavailable", "snapshot_changed"),
    ]
    assert doc["items"][0]["event"] is None
    assert [v["event"] for v in doc["items"][0]["views"]] == ["content_viewed"]
    e2_src = next(s for s in doc["sources"] if s["file_id"] == "E2")
    assert e2_src["in_snapshot"] is None
    assert [d["event"] for d in e2_src["deleted"]] == ["case_file_deleted"]

    # Without a pinned snapshot: the deleted exhibit's scope is unavailable, E1 is current.
    doc = _doc(cc, case_id, items)["document"]
    assert [(i["status"], i["reason"]) for i in doc["items"]] == [
        ("unavailable", "source_deleted"),
        ("unavailable", "source_deleted"),
        ("available", None),
    ]


def test_changed_or_relabelled_sources_read_unavailable(cc: TestClient, store_dir: Path) -> None:
    case_id = _case(cc, HARBOUR)
    other = _case(cc, OTHER)
    page = _ok(cc, case_id)
    e1 = page["events"][0]["ref"]
    foreign = _ok(cc, other)["events"][0]["ref"]
    path = store_dir / case_id / "files" / "E1.bin"
    path.write_bytes(path.read_bytes() + b"\n")
    items = [
        {"kind": "message", "ref": e1},
        {"kind": "message", "ref": foreign},
        {"kind": "message", "ref": {**page["events"][-1]["ref"], "row_index": 999}},
        COVERAGE_E1,
        {"kind": "coverage"},
    ]
    doc = _doc(cc, case_id, items)["document"]
    assert [(i["status"], i["reason"]) for i in doc["items"]] == [
        ("unavailable", "source_changed"),
        ("unavailable", "ref_other_case"),
        ("unavailable", "ref_not_found"),
        ("unavailable", "source_changed"),
        ("available", None),
    ]
    whole = doc["items"][4]
    assert whole["result"]["status"] == "partial"
    assert {s["file_id"]: s["reason"] for s in whole["sources"]}["E1"] == "source_changed"


def test_invalid_selections_and_missing_cases(
    cc: TestClient, clock: FakeClock, audit: AuditLog, monkeypatch: pytest.MonkeyPatch
) -> None:
    case_id = _case(cc, HARBOUR)
    naive = {"kind": "coverage", "scope": {"start": "2026-03-01T00:00:00"}}
    assert _export(cc, case_id, [naive]).json()["code"] == "invalid_scope"
    for scope in ({"file_ids": ["not an id"]}, {"account_refs": ["harbour-desk"]}):
        r = _export(cc, case_id, [{"kind": "coverage", "scope": scope}], snapshot_id="0" * 32)
        assert r.json()["code"] == "invalid_scope"  # even when the result would be unavailable
    unknown = {"kind": "coverage", "scope": {"file_ids": ["E9"]}}
    assert _export(cc, case_id, [unknown]).json()["code"] == "unknown_file"
    assert _export(cc, case_id, []).status_code == 400
    bad_tz = {**TIMELINE, "timezone": "Not/AZone"}
    assert _export(cc, case_id, [bad_tz]).json()["code"] == "invalid_timezone"
    assert not [e for e in audit.entries() if e["event"] == "case_exported"]

    def broken(*_: Any, **__: Any) -> dict[str, Any]:
        raise OSError("disk full")

    with monkeypatch.context() as m:
        m.setattr(audit, "append", broken)
        r = _export(cc, case_id, [COVERAGE_E1])
        assert r.status_code == 500 and "document" not in r.text

    other = _case(cc, OTHER)
    assert cc.delete(f"/v1/cases/{case_id}").status_code == 204
    assert _export(cc, case_id, [COVERAGE_E1]).status_code == 404
    clock.advance(timedelta(days=31))
    assert _export(cc, other, [{"kind": "coverage"}]).status_code == 404
    assert json.dumps(audit.entries()).count("case_exported") == 0
