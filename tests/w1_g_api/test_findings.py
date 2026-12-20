"""Case findings: storage, audit, concurrency, reference checks, the lead link and the report.

The case is the Harbour Dispatch demo plus the mixed exhibits (`seed_demo_case.py --mixed`).
The finding text is synthetic and written here; it never reaches the trail or the logs.
"""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import logging
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from fastapi.testclient import TestClient
from ryuzaki_api.audit import AuditLog
from ryuzaki_api.settings import Settings

from .conftest import FakeClock

ROOT = Path(__file__).resolve().parents[2]
STATEMENT = "Synthetic statement: the gate badge scan precedes the camera frame."
RATIONALE = "Synthetic rationale: both records name gate C within one minute."
UNCERTAINTY = "Synthetic uncertainty: the camera clock offset is not declared."


def _script(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


SEED = _script("seed_demo_case")


@pytest.fixture
def app(
    make_client: Callable[..., TestClient], tmp_path: Path, clock: FakeClock
) -> Callable[[], TestClient]:
    def factory() -> TestClient:
        return make_client(
            settings=Settings(cases_dir=tmp_path / "store"),
            audit=AuditLog(clock, tmp_path / "audit.jsonl"),
        )

    return factory


@pytest.fixture
def cc(app: Callable[[], TestClient]) -> TestClient:
    return app()


@pytest.fixture
def case_id(cc: TestClient) -> str:
    cid: str = SEED.seed_case(cc)
    SEED.seed_mixed(cc, cid)
    return cid


def _refs(c: TestClient, case_id: str) -> list[dict[str, Any]]:
    m = c.get(f"/v1/cases/{case_id}/manifest").json()
    src = {x["source"]["file_id"]: x["source"] for x in m["exhibits"]}

    def ref(fid: str, locator: dict[str, Any]) -> dict[str, Any]:
        s = src[fid]
        return {
            "case_id": case_id,
            "file_id": fid,
            "file_sha256": s["file_sha256"],
            "parse_revision": s["parse_revision"],
            "locator": locator,
        }

    return [ref("E7", {"kind": "image"}), ref("E8", {"kind": "record", "record_index": 2})]


def _body(c: TestClient, case_id: str) -> dict[str, Any]:
    return {
        "statement": STATEMENT,
        "rationale": RATIONALE,
        "uncertainty": UNCERTAINTY,
        "open_questions": "",
        "refs": _refs(c, case_id),
    }


def _create(c: TestClient, case_id: str, body: dict[str, Any]) -> dict[str, Any]:
    r = c.post(f"/v1/cases/{case_id}/findings", json=body)
    assert r.status_code == 201, r.text
    out: dict[str, Any] = r.json()
    return out


def _events(c: TestClient, case_id: str, *names: str) -> list[dict[str, Any]]:
    events = c.get(f"/v1/cases/{case_id}/history").json()["events"]
    return [e for e in events if e["event"] in names]


def test_finding_survives_reopen_with_its_refs_and_statuses(
    app: Callable[[], TestClient], cc: TestClient, case_id: str
) -> None:
    made = _create(cc, case_id, _body(cc, case_id))
    assert made["revision"] == 1
    f = made["finding"]
    assert (f["schema_version"], f["observation_class"]) == (
        "case-finding-v1",
        "examiner_assertion",
    )
    out = app().get(f"/v1/cases/{case_id}/findings")
    assert out.status_code == 200 and out.headers["cache-control"] == "no-store"
    [record] = out.json()["findings"]
    assert record["finding"] == f
    assert [(s["file_id"], s["status"]) for s in record["sources"]] == [("E7", "ok"), ("E8", "ok")]


def test_save_and_delete_are_audited_with_ids_counts_and_hash_only(
    cc: TestClient, case_id: str, caplog: pytest.LogCaptureFixture, tmp_path: Path
) -> None:
    caplog.set_level(logging.DEBUG)
    body = _body(cc, case_id)
    made = _create(cc, case_id, body)
    fid = made["finding"]["finding_id"]
    [ev] = _events(cc, case_id, "finding_saved")
    assert (ev["finding_id"], ev["finding_revision"], ev["n_sources"]) == (fid, 1, 2)
    r = cc.delete(f"/v1/cases/{case_id}/findings/{fid}", params={"base_revision": 1})
    assert r.status_code == 204
    [gone] = _events(cc, case_id, "finding_deleted")
    assert gone["finding_id"] == fid
    trail = (tmp_path / "audit.jsonl").read_text(encoding="utf-8")
    for text in (STATEMENT, RATIONALE, UNCERTAINTY):
        assert text not in trail
        assert text not in caplog.text
        assert text not in json.dumps(_events(cc, case_id, "finding_saved", "finding_deleted"))


def test_stale_base_revision_is_refused(cc: TestClient, case_id: str) -> None:
    body = _body(cc, case_id)
    fid = _create(cc, case_id, body)["finding"]["finding_id"]
    url = f"/v1/cases/{case_id}/findings/{fid}"
    a = {**body, "statement": "Edited in tab A"}
    r = cc.put(url, json={"base_revision": 1, "finding": a})
    assert r.status_code == 200 and r.json()["revision"] == 2
    b = {**body, "statement": "Edited in tab B"}
    stale = cc.put(url, json={"base_revision": 1, "finding": b})
    assert stale.status_code == 409 and stale.json()["code"] == "finding_conflict"
    assert "tab B" not in stale.text
    kept = cc.get(f"/v1/cases/{case_id}/findings").json()["findings"][0]
    assert (kept["revision"], kept["finding"]["statement"]) == (2, "Edited in tab A")
    assert cc.delete(url, params={"base_revision": 1}).status_code == 409


def test_invalid_findings_are_refused(cc: TestClient, case_id: str) -> None:
    body = _body(cc, case_id)
    twice = {**body, "refs": [body["refs"][0], body["refs"][0]]}
    r = cc.post(f"/v1/cases/{case_id}/findings", json=twice)
    assert (r.status_code, r.json()["code"]) == (422, "invalid_finding")
    assert "listed twice" in r.json()["message"]
    other = copy.deepcopy(body)
    other["refs"][0]["case_id"] = "0" * 32
    r = cc.post(f"/v1/cases/{case_id}/findings", json=other)
    assert r.status_code == 422 and "another case" in r.json()["message"]
    blank = {**body, "uncertainty": "   "}
    assert cc.post(f"/v1/cases/{case_id}/findings", json=blank).status_code == 422
    none = {**body, "refs": []}
    assert cc.post(f"/v1/cases/{case_id}/findings", json=none).status_code == 400
    far = copy.deepcopy(body)
    far["refs"][1]["locator"]["record_index"] = 9999
    r = cc.post(f"/v1/cases/{case_id}/findings", json=far)
    assert (r.status_code, r.json()["code"]) == (404, "ref_not_found")
    assert cc.get(f"/v1/cases/{case_id}/findings").json()["findings"] == []


def test_a_lead_link_needs_a_promoted_review(cc: TestClient, case_id: str) -> None:
    body = {**_body(cc, case_id), "from_lead_review": "ab" * 16}
    r = cc.post(f"/v1/cases/{case_id}/findings", json=body)
    assert (r.status_code, r.json()["code"]) == (409, "lead_not_promoted")


def test_deleted_exhibit_marks_ref_stale_but_editing_continues(
    cc: TestClient, case_id: str
) -> None:
    body = _body(cc, case_id)
    made = _create(cc, case_id, body)
    assert cc.delete(f"/v1/cases/{case_id}/files/E7").status_code == 204
    record = cc.get(f"/v1/cases/{case_id}/findings").json()["findings"][0]
    assert {s["file_id"]: s["status"] for s in record["sources"]} == {
        "E7": "source_deleted",
        "E8": "ok",
    }
    url = f"/v1/cases/{case_id}/findings/{made['finding']['finding_id']}"
    edit = {**body, "open_questions": "Was the camera exhibit replaced?"}
    assert cc.put(url, json={"base_revision": 1, "finding": edit}).status_code == 200


def test_report_is_canonical_recorded_and_holds_only_the_selection(
    app: Callable[[], TestClient], cc: TestClient, case_id: str
) -> None:
    body = _body(cc, case_id)
    first = _create(cc, case_id, body)["finding"]["finding_id"]
    _create(cc, case_id, {**body, "statement": "A second finding, not selected"})
    r = app().post(f"/v1/cases/{case_id}/findings/report", json={"finding_ids": [first]})
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    out = r.json()
    doc = out["document"]
    assert doc["schema_version"] == "findings-report-v1"
    assert [f["finding"]["finding_id"] for f in doc["findings"]] == [first]
    assert "not selected" not in r.text
    assert doc["includes"] == {
        "message_text": False,
        "note_text": False,
        "originals": False,
        "redacted_copies": False,
    }
    canon = json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    assert hashlib.sha256(canon.encode()).hexdigest() == out["document_sha256"]
    [ev] = _events(cc, case_id, "findings_report_exported")
    assert (ev["export_sha256"], ev["n_items"]) == (out["document_sha256"], 1)
    assert out["audit"]["seq"] == ev["seq"]
    again = cc.post(f"/v1/cases/{case_id}/findings/report", json={"finding_ids": [first]})
    assert again.json()["document_sha256"] == out["document_sha256"]


def test_report_refuses_unknown_or_repeated_findings(cc: TestClient, case_id: str) -> None:
    fid = _create(cc, case_id, _body(cc, case_id))["finding"]["finding_id"]
    url = f"/v1/cases/{case_id}/findings/report"
    r = cc.post(url, json={"finding_ids": [fid, fid]})
    assert (r.status_code, r.json()["code"]) == (422, "invalid_selection")
    r = cc.post(url, json={"finding_ids": ["ef" * 16]})
    assert (r.status_code, r.json()["code"]) == (409, "finding_not_found")
    assert _events(cc, case_id, "findings_report_exported") == []
