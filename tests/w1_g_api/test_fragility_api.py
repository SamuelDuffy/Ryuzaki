"""ER03 API: `POST/GET /v1/cases/{id}/fragility` on synthetic cases.

- Photogrammetry: the three rendered views of tests/fixtures/synthetic_only/fragility, with the
  fixture's two plans (one driven by view E1, one stable); image refs come from the manifest.
- Timeline: mapped CSV exhibits whose peak day is driven by E1, with E3 a byte-identical copy
  of E1 (the driver names it as the same source).
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from textstyle_api.audit import AuditLog
from textstyle_api.settings import Settings

from .conftest import FakeClock

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic_only" / "fragility"
EXP: dict[str, Any] = json.loads((FIX / "expected.json").read_text())
MAPPING = {"speaker": "who", "text": "body", "timestamp": "at", "conversation_id": "thread"}


@pytest.fixture
def store_dir(tmp_path: Path) -> Path:
    return tmp_path / "store"


@pytest.fixture
def cc(make_client: Callable[..., TestClient], store_dir: Path, clock: FakeClock) -> TestClient:
    return make_client(settings=Settings(cases_dir=store_dir), audit=AuditLog(clock))


def _image_case(c: TestClient) -> tuple[str, dict[str, dict[str, Any]]]:
    case_id: str = c.post("/v1/cases", json={"name": "Three views (synthetic)"}).json()["case_id"]
    for fid, img in EXP["images"].items():
        r = c.post(
            f"/v1/cases/{case_id}/exhibits",
            files={"file": (img["filename"], (FIX / img["filename"]).read_bytes(), "image/png")},
            data={"file_id": fid},
        )
        assert r.status_code == 201, r.text
    rows = c.get(f"/v1/cases/{case_id}/artifacts", params={"kind": "image"}).json()["rows"]
    return case_id, {row["ref"]["file_id"]: row["ref"] for row in rows}


def plan_body(name: str, refs: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """A fixture plan with the case's image refs (fresh copies: tests edit them)."""
    p = json.loads(json.dumps(EXP["plans"][name]))
    return {
        "input": {
            "analysis": "plane_measurement",
            "measurement_id": p["measurement_id"],
            "views": [{"image": refs[f], "declaration": d} for f, d in p["views"].items()],
        },
        "tolerance": p["tolerance"],
        "perturbations": p["perturbations"],
    }


def _post(c: TestClient, case_id: str, body: dict[str, Any]) -> Any:
    return c.post(f"/v1/cases/{case_id}/fragility", json=body)


def _by_kind(run: dict[str, Any]) -> dict[str, dict[str, Any]]:
    out = {}
    for p in run["perturbations"]:
        q = p["perturbation"]
        out[f"{q['kind']}:{q.get('file_id')}:{q.get('point_id') or q.get('value_px')}"] = p
    return out


def test_photogrammetry_runs_are_stored_and_survive_reopening(
    cc: TestClient,
    make_client: Callable[..., TestClient],
    store_dir: Path,
    clock: FakeClock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    case_id, refs = _image_case(cc)
    with caplog.at_level(logging.DEBUG):
        r = _post(cc, case_id, plan_body("driven_by_one_view", refs))
    assert r.status_code == 201, r.text
    assert r.headers["cache-control"] == "no-store"
    driven = r.json()["run"]
    assert driven["observation_class"] == "derived_measurement"
    assert driven["status"] == "descriptive" and driven["experimental"] is True
    assert "photogrammetry-" in driven["adapter_revision"]
    assert driven["baseline"]["status"] == "computed"
    eligible = {x["name"]: x for x in driven["baseline"]["eligible"]}
    assert eligible["views_measured"]["count"] == 3
    p = _by_kind(driven)
    e1 = p["exclude_exhibit:E1:None"]
    assert e1["verdict"] == "beyond_tolerance"
    assert e1["driver"] == {
        "file_id": "E1",
        "point_id": None,
        "basis": "excluded_input",
        "same_source_as": [],
        "source_relation": "identical_bytes",
    }
    assert p["exclude_exhibit:E2:None"]["verdict"] == "within_tolerance"
    assert p["placement_sigma:E1:4.0"]["driver"]["file_id"] == "E1"
    assert driven["n_beyond_tolerance"] == 2
    # Nothing declared (no point, no value) reaches the logs.
    assert str(round(driven["baseline"]["value"], 2)) not in caplog.text
    assert '"x"' not in caplog.text

    stable = _post(cc, case_id, plan_body("stable", refs)).json()["run"]
    assert stable["n_beyond_tolerance"] == 0 and stable["n_status_changed"] == 0
    assert {x["verdict"] for x in stable["perturbations"]} == {"within_tolerance"}

    # A fresh app over the same store lists both runs unchanged.
    fresh = make_client(settings=Settings(cases_dir=store_dir), audit=AuditLog(clock))
    listed = fresh.get(f"/v1/cases/{case_id}/fragility")
    assert listed.status_code == 200 and listed.headers["cache-control"] == "no-store"
    runs = listed.json()["runs"]
    assert [x["run"] for x in runs] == [driven, stable]
    assert all(x["current"] for x in runs)
    events = [e["event"] for e in cc.get(f"/v1/cases/{case_id}/history").json()["events"]]
    assert events.count("fragility_run_saved") == 2


def test_plan_and_perturbation_errors(cc: TestClient) -> None:
    case_id, refs = _image_case(cc)
    body = plan_body("stable", refs)
    assert _post(cc, case_id, {**body, "snapshot_id": "0" * 32}).json()["code"] == (
        "snapshot_changed"
    )
    bad = json.loads(json.dumps(body))
    bad["perturbations"].append({"kind": "timezone", "timezone": "UTC"})
    r = _post(cc, case_id, bad)
    assert r.status_code == 422 and r.json()["code"] == "invalid_plan"
    for extra in (
        {"kind": "exclude_exhibit", "file_id": "E9"},
        {"kind": "exclude_control", "file_id": "E1", "point_id": "zz"},
        {"kind": "placement_sigma", "value_px": 2.0, "file_id": "E9"},
    ):
        r = _post(cc, case_id, {**body, "perturbations": [extra]})
        assert r.status_code == 422 and r.json()["code"] == "invalid_perturbation", extra
    other, _ = _image_case(cc)
    r = _post(cc, other, body)
    assert r.status_code == 422 and r.json()["code"] == "invalid_plan"  # refs of another case
    stale = json.loads(json.dumps(body))
    stale["input"]["views"][0]["image"]["file_sha256"] = "0" * 64
    r = _post(cc, case_id, stale)
    assert r.status_code == 409 and r.json()["code"] == "revision_incompatible"
    assert cc.get(f"/v1/cases/{case_id}/fragility").json()["runs"] == []


def _csv(rows: list[str]) -> bytes:
    lines = ["who,at,thread,body"] + [
        f"Synth A,{at},t1,synthetic line {i} about the tide" for i, at in enumerate(rows)
    ]
    return ("\n".join(lines) + "\n").encode()


def test_timeline_run_names_the_driving_exhibit_and_its_identical_copy(cc: TestClient) -> None:
    case_id: str = cc.post("/v1/cases", json={"name": "Timeline (synthetic)"}).json()["case_id"]
    d1, d2 = "2026-03-01T12:00:00Z", "2026-03-02T12:00:00Z"
    exhibits = {"E1": _csv([d1] * 5), "E2": _csv([d1] + [d2] * 3)}
    exhibits["E3"] = exhibits["E1"]
    for fid, data in exhibits.items():
        r = cc.post(
            f"/v1/cases/{case_id}/files",
            files={"file": (f"{fid}.csv", data, "text/csv")},
            data={"file_id": fid, "mapping": json.dumps(MAPPING), "mapping_source": "examiner"},
        )
        assert r.status_code == 201, r.text
    body = {
        "input": {"analysis": "timeline_counts", "quantity": "peak_bucket_count"},
        "tolerance": {"absolute": 1, "unit": "records"},
        "perturbations": [
            {"kind": "exclude_exhibit", "file_id": "E1"},
            {"kind": "exclude_exhibit", "file_id": "E2"},
            {"kind": "timezone", "timezone": "America/New_York"},
            {"kind": "include_assumed", "value": True},
        ],
    }
    r = _post(cc, case_id, body)
    assert r.status_code == 201, r.text
    run = r.json()["run"]
    assert run["experimental"] is False
    assert run["baseline"]["value"] == 11 and run["baseline"]["detail"] == "2026-03-01"
    e1, e2, ny, assumed = run["perturbations"]
    assert e1["verdict"] == "beyond_tolerance" and e1["change"] == -5
    assert e1["driver"]["file_id"] == "E1" and e1["driver"]["same_source_as"] == ["E3"]
    assert e2["verdict"] == "within_tolerance" and e2["change"] == -1
    assert ny["verdict"] == "within_tolerance" and assumed["verdict"] == "within_tolerance"
    eligible = {x["name"]: x["count"] for x in run["baseline"]["eligible"]}
    assert eligible == {"records_in_scope": 14, "records_counted": 14, "exhibits_contributing": 3}
    e7 = [{"kind": "exclude_exhibit", "file_id": "E7"}]
    r = _post(cc, case_id, {**body, "perturbations": e7})
    assert r.status_code == 422 and r.json()["code"] == "invalid_perturbation"
    r = _post(cc, case_id, {**body, "tolerance": {"absolute": 1, "unit": "mm"}})
    assert r.status_code == 422 and r.json()["code"] == "invalid_plan"
