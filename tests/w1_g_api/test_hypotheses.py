"""ER04: the competing hypothesis matrix, its storage, audit, concurrency and export.

The case is the Harbour Dispatch demo plus the mixed exhibits (`seed_demo_case.py --mixed`);
the matrix is the synthetic two-hypothesis fixture `hypotheses_timestamp/matrix.json` (clock
offset vs an actual event delay) with a shared observation, a discriminating observation and a
pending synchronization check. Every entry is an examiner assertion; nothing is computed.
"""

from __future__ import annotations

import copy
import importlib.util
import json
import logging
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from fastapi.testclient import TestClient
from textstyle_api.audit import AuditLog
from textstyle_api.settings import Settings
from textstyle_core.schemas.artifacts import ArtifactRef

from .conftest import FakeClock

ROOT = Path(__file__).resolve().parents[2]
FIXTURE: dict[str, Any] = json.loads(
    (
        ROOT / "tests" / "fixtures" / "synthetic_only" / "hypotheses_timestamp" / "matrix.json"
    ).read_text(encoding="utf-8")
)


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
    """A fresh app over the same case directory and audit file (a reopen)."""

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


def _matrix_body(c: TestClient, case_id: str) -> dict[str, Any]:
    """The fixture's entries with every source filled in from the case manifest."""
    m = c.get(f"/v1/cases/{case_id}/manifest").json()
    src = {x["source"]["file_id"]: x["source"] for x in m["exhibits"]}
    body: dict[str, Any] = copy.deepcopy(FIXTURE["matrix"])
    for entry in body["observations"] + body["tests"]:
        entry["sources"] = [
            {
                "case_id": case_id,
                "file_id": s["file_id"],
                "file_sha256": src[s["file_id"]]["file_sha256"],
                "parse_revision": src[s["file_id"]]["parse_revision"],
                "locator": s["locator"],
            }
            for s in entry["sources"]
        ]
    return body


def _ids(refs: list[dict[str, Any]]) -> list[str]:
    return [ArtifactRef.model_validate(r).artifact_id() for r in refs]


def _create(c: TestClient, case_id: str, body: dict[str, Any]) -> dict[str, Any]:
    r = c.post(f"/v1/cases/{case_id}/hypotheses", json=body)
    assert r.status_code == 201, r.text
    out: dict[str, Any] = r.json()
    return out


def _events(c: TestClient, case_id: str, *names: str) -> list[dict[str, Any]]:
    events = c.get(f"/v1/cases/{case_id}/history").json()["events"]
    return [e for e in events if e["event"] in names]


def _texts() -> list[str]:
    m = FIXTURE["matrix"]
    out = [m["question"]]
    for kind in ("hypotheses", "observations", "tests", "uncertainties"):
        out += [e["statement"] for e in m[kind]]
    out += [o["outcome"] for t in m["tests"] for o in t["expected_outcomes"]]
    return out


def test_fixture_survives_reopen_as_distinct_entries_with_sources(
    app: Callable[[], TestClient], cc: TestClient, case_id: str
) -> None:
    body = _matrix_body(cc, case_id)
    made = _create(cc, case_id, body)
    assert made["revision"] == 1
    assert made["matrix"]["observation_class"] == "examiner_assertion"
    assert made["matrix"]["schema_version"] == "hypothesis-matrix-v1"

    reopened = app().get(f"/v1/cases/{case_id}/hypotheses")
    assert reopened.status_code == 200
    assert reopened.headers["cache-control"] == "no-store"
    out = reopened.json()
    assert out["observation_class"] == "examiner_assertion"
    [record] = out["matrices"]
    m = record["matrix"]
    assert m == made["matrix"]
    roles = {o["observation_id"]: o["role"] for o in m["observations"]}
    assert roles == {"O1": "shared", "O2": "discriminating"}
    assert [(t["test_id"], t["status"]) for t in m["tests"]] == [("T1", "pending")]
    for kind in ("observations", "tests"):
        for got, want in zip(m[kind], body[kind], strict=True):
            assert _ids(got["sources"]) == _ids(want["sources"])
    # Four distinct refs (E7 whole image, E8 r2, E7 region, E8 whole), every one resolving.
    assert [(s["file_id"], s["status"]) for s in record["sources"]] == [
        ("E7", "ok"),
        ("E8", "ok"),
        ("E7", "ok"),
        ("E8", "ok"),
    ]


def test_save_is_audited_with_counts_and_hash_only(
    cc: TestClient, case_id: str, caplog: pytest.LogCaptureFixture, tmp_path: Path
) -> None:
    caplog.set_level(logging.DEBUG)
    made = _create(cc, case_id, _matrix_body(cc, case_id))
    [ev] = _events(cc, case_id, "hypotheses_saved")
    assert ev["matrix_id"] == made["matrix"]["matrix_id"]
    assert (ev["matrix_revision"], ev["n_hypotheses"], ev["n_observations"]) == (1, 2, 2)
    assert (ev["n_tests"], ev["n_uncertainties"], ev["n_sources"]) == (1, 1, 4)
    trail = (tmp_path / "audit.jsonl").read_text(encoding="utf-8")
    for text in _texts():
        assert text not in trail
        assert text not in caplog.text


def test_stale_base_revision_is_refused(cc: TestClient, case_id: str) -> None:
    body = _matrix_body(cc, case_id)
    made = _create(cc, case_id, body)
    mid = made["matrix"]["matrix_id"]
    url = f"/v1/cases/{case_id}/hypotheses/{mid}"
    body["question"] = "Edited in tab A"
    r = cc.put(url, json={"base_revision": 1, "matrix": body})
    assert r.status_code == 200 and r.json()["revision"] == 2
    body["question"] = "Edited in tab B"
    stale = cc.put(url, json={"base_revision": 1, "matrix": body})
    assert stale.status_code == 409 and stale.json()["code"] == "hypotheses_conflict"
    assert "tab B" not in stale.text
    kept = cc.get(f"/v1/cases/{case_id}/hypotheses").json()["matrices"][0]
    assert (kept["revision"], kept["matrix"]["question"]) == (2, "Edited in tab A")
    gone = cc.delete(url, params={"base_revision": 1})
    assert gone.status_code == 409
    assert cc.delete(url, params={"base_revision": 2}).status_code == 204
    assert cc.get(f"/v1/cases/{case_id}/hypotheses").json()["matrices"] == []
    assert [e["matrix_revision"] for e in _events(cc, case_id, "hypotheses_deleted")] == [2]


@pytest.mark.parametrize(
    ("change", "fragment"),
    [
        (lambda m: m["observations"][0].update(role="discriminating"), "O1 is discriminating"),
        (lambda m: m["observations"][1].update(role="shared"), "O2 is shared"),
        (lambda m: m["observations"][0]["expectations"][1].update(hypothesis_id="H9"), "H9"),
        (lambda m: m["tests"][0].update(hypothesis_ids=["H1"]), "T1 states an outcome"),
        (lambda m: m["uncertainties"][0].update(applies_to=["O7"]), "U1 applies to"),
        (lambda m: m["hypotheses"][1].update(hypothesis_id="H1"), "duplicate entry id H1"),
    ],
)
def test_inconsistent_entries_are_refused(
    cc: TestClient, case_id: str, change: Callable[[dict[str, Any]], None], fragment: str
) -> None:
    body = _matrix_body(cc, case_id)
    change(body)
    r = cc.post(f"/v1/cases/{case_id}/hypotheses", json=body)
    assert r.status_code == 422 and r.json()["code"] == "invalid_hypotheses"
    assert fragment in r.json()["message"]
    assert cc.get(f"/v1/cases/{case_id}/hypotheses").json()["matrices"] == []


def test_refs_from_another_case_or_out_of_range_are_refused(cc: TestClient, case_id: str) -> None:
    body = _matrix_body(cc, case_id)
    other = copy.deepcopy(body)
    other["observations"][0]["sources"][0]["case_id"] = "0" * 32
    r = cc.post(f"/v1/cases/{case_id}/hypotheses", json=other)
    assert r.status_code == 422 and "another case" in r.json()["message"]
    far = copy.deepcopy(body)
    far["observations"][0]["sources"][1]["locator"]["record_index"] = 9999
    r = cc.post(f"/v1/cases/{case_id}/hypotheses", json=far)
    assert (r.status_code, r.json()["code"]) == (404, "ref_not_found")


def test_deleted_exhibit_marks_ref_stale_but_editing_continues(
    cc: TestClient, case_id: str
) -> None:
    body = _matrix_body(cc, case_id)
    made = _create(cc, case_id, body)
    assert cc.delete(f"/v1/cases/{case_id}/files/E7").status_code == 204
    record = cc.get(f"/v1/cases/{case_id}/hypotheses").json()["matrices"][0]
    assert {s["file_id"]: s["status"] for s in record["sources"]} == {
        "E7": "source_deleted",
        "E8": "ok",
    }
    body["uncertainties"][0]["statement"] = "The camera exhibit was withdrawn."
    url = f"/v1/cases/{case_id}/hypotheses/{made['matrix']['matrix_id']}"
    assert cc.put(url, json={"base_revision": 1, "matrix": body}).status_code == 200


def _export(c: TestClient, case_id: str, items: list[dict[str, Any]]) -> dict[str, Any]:
    r = c.post(f"/v1/cases/{case_id}/exports", json={"items": items})
    assert r.status_code == 200, r.text
    out: dict[str, Any] = r.json()
    return out


def test_export_holds_the_selected_matrix_as_distinct_entries(
    app: Callable[[], TestClient], cc: TestClient, case_id: str
) -> None:
    body = _matrix_body(cc, case_id)
    made = _create(cc, case_id, body)
    mid = made["matrix"]["matrix_id"]
    _create(cc, case_id, {**body, "question": "A second question, not selected"})
    doc = _export(app(), case_id, [{"kind": "hypotheses", "matrix_id": mid, "revision": 1}])[
        "document"
    ]
    [item] = doc["items"]
    assert (item["kind"], item["status"], item["observation_class"]) == (
        "hypotheses",
        "available",
        "examiner_assertion",
    )
    assert item["hypotheses"] == made["matrix"]
    assert item["hypothesis_revision"] == 1
    assert [s["status"] for s in item["hypothesis_sources"]] == ["ok"] * 4
    [saved] = _events(cc, case_id, "hypotheses_saved")[:1]
    assert item["saved"] == [
        {"event": "hypotheses_saved", "seq": saved["seq"], "entry_sha256": saved["entry_sha256"]}
    ]
    assert "A second question" not in json.dumps(doc)
    named = {s["file_id"] for s in doc["sources"]}
    assert {"E7", "E8"} <= named
    assert doc["contains_message_text"] is False


def test_export_of_a_changed_or_deleted_matrix_is_unavailable(cc: TestClient, case_id: str) -> None:
    body = _matrix_body(cc, case_id)
    mid = _create(cc, case_id, body)["matrix"]["matrix_id"]
    url = f"/v1/cases/{case_id}/hypotheses/{mid}"
    assert cc.put(url, json={"base_revision": 1, "matrix": body}).status_code == 200
    item = {"kind": "hypotheses", "matrix_id": mid, "revision": 1}
    [changed] = _export(cc, case_id, [item])["document"]["items"]
    assert (changed["status"], changed["reason"], changed["hypotheses"]) == (
        "unavailable",
        "hypotheses_changed",
        None,
    )
    assert cc.delete(url, params={"base_revision": 2}).status_code == 204
    [deleted] = _export(cc, case_id, [item])["document"]["items"]
    assert (deleted["status"], deleted["reason"]) == ("unavailable", "hypotheses_deleted")
    unknown = {"kind": "hypotheses", "matrix_id": "f" * 32}
    [missing] = _export(cc, case_id, [unknown])["document"]["items"]
    assert missing["reason"] == "ref_not_found"


def test_deleting_the_case_removes_its_hypotheses(
    app: Callable[[], TestClient], cc: TestClient, case_id: str, tmp_path: Path
) -> None:
    _create(cc, case_id, _matrix_body(cc, case_id))
    path = tmp_path / "store" / case_id / "hypotheses.json"
    assert path.is_file() and (path.stat().st_mode & 0o777) == 0o600
    assert cc.delete(f"/v1/cases/{case_id}").status_code == 204
    assert not path.exists()
    assert app().get(f"/v1/cases/{case_id}/hypotheses").status_code == 404
