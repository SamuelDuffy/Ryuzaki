"""Case history (F8): audit events for a saved case, plan proposals/approvals, comparisons run
from a case. Ids, hashes and times only: never names, notes, filenames or message text.

All text is synthetic. Cases are kept under tmp_path (conftest `_isolated_cases_dir`).
"""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from textstyle_api.audit import AuditLog, sha256_hex, verify_entries
from textstyle_api.settings import Settings

from .conftest import FakeClock, comparison_files, make_chat

MARKER = f"zqxhist{uuid.uuid4().hex}"
CHAT = make_chat({"Alpha Synth": 48, "Beta Synth": 48}, words=f"synthetic line {MARKER}")
PLAN_FILES = {"chat.txt": ["Alpha Synth", "Beta Synth"]}


def _fake_extractor(request: str, files: dict[str, list[str]]) -> dict[str, Any]:
    return {"intent": "compare", "names": ["Alpha Synth", "Beta Synth"], "files": []}


@pytest.fixture
def audit(clock: FakeClock) -> AuditLog:
    return AuditLog(clock)


@pytest.fixture
def cc(make_client: Callable[..., TestClient], tmp_path: Path, audit: AuditLog) -> TestClient:
    return make_client(
        settings=Settings(cases_dir=tmp_path / "store"), audit=audit, extractor=_fake_extractor
    )


def _case(c: TestClient) -> str:
    r = c.post("/v1/cases", json={"name": f"case {MARKER}"})
    assert r.status_code == 201, r.text
    case_id: str = r.json()["case_id"]
    r = c.post(
        f"/v1/cases/{case_id}/files",
        files={"file": (f"{MARKER}.txt", CHAT.encode(), "text/plain")},
    )
    assert r.status_code == 201, r.text
    return case_id


def _compare(c: TestClient, case_id: str | None) -> Any:
    data = {"speaker_a": "Alpha Synth", "speaker_b": "Beta Synth"}
    if case_id is not None:
        data["case_id"] = case_id
    return c.post("/v1/comparisons", files=comparison_files(CHAT, CHAT), data=data)


def _history(c: TestClient, case_id: str) -> list[dict[str, Any]]:
    r = c.get(f"/v1/cases/{case_id}/history")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["case_id"] == case_id and body["audit_persistent"] is False
    events: list[dict[str, Any]] = body["events"]
    return events


def test_history_lists_case_events_in_order(cc: TestClient) -> None:
    case_id = _case(cc)
    cc.patch(
        f"/v1/cases/{case_id}",
        json={"notes": f"note {MARKER}", "known": {"file_id": "E1", "account": "Alpha Synth"}},
    )
    events = _history(cc, case_id)
    assert [e["event"] for e in events] == [
        "case_created",
        "case_file_added",
        "note_saved",
        "case_updated",
    ]
    assert [e["seq"] for e in events] == sorted(e["seq"] for e in events)
    added = events[1]
    assert added["file_id"] == "E1" and added["format"] == "txt"
    assert added["file_sha256"] == sha256_hex(CHAT.encode())
    assert events[2]["note_revision"] == 1 and events[2]["note_length"] == len(f"note {MARKER}")
    # The notes' hash stays in the trail; the history does not return it.
    assert "note_sha256" not in events[2]
    assert events[3]["changed"] == ["choices"]
    assert all(len(e["entry_sha256"]) == 64 and e["time"] for e in events)


def test_history_never_returns_names_notes_or_text(cc: TestClient) -> None:
    case_id = _case(cc)
    cc.patch(
        f"/v1/cases/{case_id}",
        json={"notes": f"note {MARKER}", "known": {"file_id": "E1", "account": "Alpha Synth"}},
    )
    cc.post(
        "/v1/plan", json={"request": f"compare {MARKER}", "files": PLAN_FILES, "case_id": case_id}
    )
    dumped = json.dumps(_history(cc, case_id))
    assert MARKER not in dumped and "Alpha Synth" not in dumped
    # Hashed names stay in the trail but are not part of the history.
    assert sha256_hex("Alpha Synth") not in dumped and "name_sha256" not in dumped


def test_history_of_other_cases_is_separate(cc: TestClient) -> None:
    a, b = _case(cc), _case(cc)
    assert all(e["event"] != "case_updated" for e in _history(cc, b))
    cc.patch(f"/v1/cases/{a}", json={"notes": "x"})
    assert [e["event"] for e in _history(cc, b)] == ["case_created", "case_file_added"]


def test_history_unknown_or_bad_case(cc: TestClient) -> None:
    assert cc.get(f"/v1/cases/{'0' * 32}/history").status_code == 404
    assert cc.get("/v1/cases/..%2F..%2Fetc/history").status_code in (400, 404)


def test_plan_proposed_is_recorded_with_hashes(cc: TestClient, audit: AuditLog) -> None:
    case_id = _case(cc)
    request = "are alpha and beta the same writer?"
    r = cc.post("/v1/plan", json={"request": request, "files": PLAN_FILES, "case_id": case_id})
    assert r.status_code == 200, r.text
    assert r.json()["proposed_tool"] == "compare_accounts"
    entry = audit.entries()[-1]
    assert entry["event"] == "plan_proposed" and entry["case_id"] == case_id
    assert entry["tool"] == "compare_accounts"
    assert entry["request_sha256"] == sha256_hex(request)
    assert {entry["account_a_sha256"], entry["account_b_sha256"]} == {
        sha256_hex("Alpha Synth"),
        sha256_hex("Beta Synth"),
    }
    assert request not in json.dumps(entry)
    assert _history(cc, case_id)[-1]["tool"] == "compare_accounts"


def test_plan_without_case_records_nothing_and_unknown_case_is_404(
    cc: TestClient, audit: AuditLog
) -> None:
    n = len(audit.entries())
    assert cc.post("/v1/plan", json={"request": "x y", "files": PLAN_FILES}).status_code == 200
    assert len(audit.entries()) == n
    r = cc.post("/v1/plan", json={"request": "x", "files": PLAN_FILES, "case_id": "0" * 32})
    assert r.status_code == 404
    r = cc.post("/v1/plan", json={"request": "x", "files": PLAN_FILES, "case_id": "nope"})
    assert r.status_code == 400
    assert len(audit.entries()) == n


def test_refusals_are_recorded_too(cc: TestClient, audit: AuditLog) -> None:
    case_id = _case(cc)
    r = cc.post(
        "/v1/plan",
        json={"request": "who here wrote this?", "files": PLAN_FILES, "case_id": case_id},
    )
    assert r.json()["proposed_tool"] == "refuse"
    assert audit.entries()[-1]["event"] == "plan_proposed"
    assert audit.entries()[-1]["tool"] == "refuse"


def test_plan_approval(cc: TestClient, audit: AuditLog) -> None:
    case_id = _case(cc)
    body = {
        "tool": "compare_accounts",
        "known": {"file_id": "E1", "account": "Alpha Synth"},
        "questioned": {"file_id": "E1", "account": "Beta Synth"},
    }
    r = cc.post(f"/v1/cases/{case_id}/plan-approvals", json=body)
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["event"] == "plan_approved" and out["tool"] == "compare_accounts"
    assert out["known_file_id"] == "E1" and out["questioned_file_id"] == "E1"
    assert "Alpha Synth" not in r.text
    entry = audit.entries()[-1]
    assert entry["known_account_sha256"] == sha256_hex("Alpha Synth")
    assert entry["questioned_account_sha256"] == sha256_hex("Beta Synth")
    assert _history(cc, case_id)[-1]["event"] == "plan_approved"
    assert cc.post(f"/v1/cases/{'0' * 32}/plan-approvals", json=body).status_code == 404
    assert (
        cc.post(f"/v1/cases/{case_id}/plan-approvals", json={**body, "tool": "x"}).status_code
        == 400
    )
    assert verify_entries(audit.entries()) == []


def test_comparison_started_links_job_events(cc: TestClient, audit: AuditLog) -> None:
    case_id = _case(cc)
    r = _compare(cc, case_id)
    assert r.status_code == 201, r.text
    job_id = r.json()["job_id"]
    other = _compare(cc, None).json()["job_id"]
    assert cc.get(f"/v1/comparisons/{job_id}/report/document").status_code == 200
    assert cc.get(f"/v1/comparisons/{other}/report/document").status_code == 200
    assert cc.delete(f"/v1/comparisons/{job_id}").status_code == 204
    events = _history(cc, case_id)
    assert [e["event"] for e in events][-3:] == [
        "comparison_started",
        "report_exported",
        "comparison_deleted",
    ]
    started = events[-3]
    assert started["job_id"] == job_id and started["decision"]
    assert all(e.get("job_id") != other for e in events)
    created = next(e for e in audit.entries() if e["event"] == "comparison_created")
    trail = next(e for e in audit.entries() if e["event"] == "comparison_started")
    assert trail["comparison_entry_sha256"] == created["entry_sha256"]


def test_comparison_with_unknown_case_is_404_and_not_run(cc: TestClient, audit: AuditLog) -> None:
    n = len(audit.entries())
    assert _compare(cc, "0" * 32).status_code == 404
    assert _compare(cc, "bad").status_code == 400
    assert len(audit.entries()) == n


def test_no_text_in_logs(cc: TestClient, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    case_id = _case(cc)
    cc.post(
        "/v1/plan", json={"request": f"compare {MARKER}", "files": PLAN_FILES, "case_id": case_id}
    )
    cc.post(
        f"/v1/cases/{case_id}/plan-approvals",
        json={
            "tool": "compare_accounts",
            "known": {"file_id": "E1", "account": "Alpha Synth"},
            "questioned": {"file_id": "E1", "account": "Beta Synth"},
        },
    )
    _compare(cc, case_id)
    _history(cc, case_id)
    text = caplog.text + "".join(repr(r.__dict__) for r in caplog.records)
    assert "case event" in caplog.text
    assert MARKER not in text and "Alpha Synth" not in text


def test_case_keeps_description_and_the_accounts_each_comparison_used(
    cc: TestClient, audit: AuditLog
) -> None:
    r = cc.post("/v1/cases", json={"name": "c", "description": f"tips leak {MARKER}"})
    assert r.status_code == 201 and r.json()["description"] == f"tips leak {MARKER}"
    case_id = r.json()["case_id"]
    cc.post(f"/v1/cases/{case_id}/files", files={"file": ("a.txt", CHAT.encode(), "text/plain")})
    data = {
        "speaker_a": "Alpha Synth",
        "speaker_b": "Beta Synth",
        "case_id": case_id,
        "known_file_id": "E1",
        "questioned_file_id": "E1",
    }
    assert (
        cc.post("/v1/comparisons", files=comparison_files(CHAT, CHAT), data=data).status_code == 201
    )
    # Without exhibit ids the comparison is audited but not kept in the case's list.
    assert _compare(cc, case_id).status_code == 201
    body = cc.get(f"/v1/cases/{case_id}").json()
    (cmp,) = body["comparisons"]
    assert cmp["questioned"] == {"file_id": "E1", "account": "Beta Synth"}
    assert cmp["known"] == [{"file_id": "E1", "account": "Alpha Synth"}]
    assert cmp["decision"] in ("SUPPORTS", "INCONSISTENT", "INCONCLUSIVE")
    (summary,) = [c for c in cc.get("/v1/cases").json()["cases"] if c["case_id"] == case_id]
    assert summary["n_comparisons"] == 1 and summary["description"].startswith("tips leak")
    # Names and the description stay with the case: the audit trail holds hashes only.
    dumped = json.dumps(audit.entries())
    assert MARKER not in dumped and "Beta Synth" not in dumped
    r = cc.patch(f"/v1/cases/{case_id}", json={"description": "renamed"})
    assert r.status_code == 200 and r.json()["description"] == "renamed"
