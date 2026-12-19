"""BT04 API: `POST /v1/cases/{id}/measure/plane` on a rendered synthetic image.

Fixture: tests/fixtures/synthetic_only/plane_measure (scripts/make_plane_measure.py). The
declaration uses the fixture's control pixels and plane coordinates; the true length is read
here only to check the result.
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

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic_only" / "plane_measure"
EXP: dict[str, Any] = json.loads((FIX / "expected.json").read_text())
PNG = (FIX / EXP["image"]["filename"]).read_bytes()


@pytest.fixture
def cc(make_client: Callable[..., TestClient], tmp_path: Path, clock: FakeClock) -> TestClient:
    return make_client(settings=Settings(cases_dir=tmp_path / "store"), audit=AuditLog(clock))


def _case(c: TestClient, extra: bytes | None = None) -> tuple[str, dict[str, Any], str]:
    r = c.post("/v1/cases", json={"name": "Plane (synthetic)"})
    assert r.status_code == 201, r.text
    case_id: str = r.json()["case_id"]
    r = c.post(
        f"/v1/cases/{case_id}/exhibits",
        files={"file": (EXP["image"]["filename"], PNG, "image/png")},
        data={"file_id": "E1"},
    )
    assert r.status_code == 201, r.text
    if extra is not None:
        r = c.post(
            f"/v1/cases/{case_id}/exhibits",
            files={"file": ("x.bin", extra, "application/octet-stream")},
            data={"file_id": "E2"},
        )
        assert r.status_code == 201, r.text
    page = c.get(f"/v1/cases/{case_id}/artifacts", params={"kind": "image"}).json()
    (row,) = page["rows"]
    return case_id, row["ref"], page["snapshot"]["snapshot_id"]


def _decl(**over: Any) -> dict[str, Any]:
    d = {
        "unit": "mm",
        "placement_sigma_px": 1.0,
        "control_sigma": 0.5,
        "distortion": {"max_displacement_px": 1.0, "basis": "examiner_estimate"},
        "controls": EXP["controls"],
        "measurements": [
            {
                "measurement_id": "m1",
                "start": EXP["measurement"]["start"],
                "end": EXP["measurement"]["end"],
                "membership": "on_plane",
            }
        ],
        "checks": [
            {
                "check_id": "k1",
                "start": EXP["check"]["start"],
                "end": EXP["check"]["end"],
                "known_length": EXP["check"]["known_length"],
                "known_tolerance": 1.0,
            }
        ],
    }
    d.update(over)
    return d


def _post(c: TestClient, case_id: str, body: dict[str, Any]) -> Any:
    return c.post(f"/v1/cases/{case_id}/measure/plane", json=body)


def test_measures_with_held_out_check(cc: TestClient, caplog: pytest.LogCaptureFixture) -> None:
    case_id, ref, snap = _case(cc)
    with caplog.at_level(logging.DEBUG):
        r = _post(cc, case_id, {"snapshot_id": snap, "image": ref, "declaration": _decl()})
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    res = r.json()["result"]
    assert res["feature"] == "plane_measurement"
    assert res["observation_class"] == "derived_measurement"
    assert res["status"] == "ready" and res["reasons"] == []
    assert res["scope"]["file_ids"] == ["E1"]
    p = res["payload"]
    assert p["status"] == "experimental" and p["image"] == ref
    (m,) = p["measurements"]
    est = m["estimate"]
    assert est["interval_low"] <= EXP["measurement"]["true_length"] <= est["interval_high"]
    assert p["checks"][0]["status"] == "agrees"
    cov = {x["name"]: x for x in res["coverage"]}
    assert cov["lengths_measured"]["count"] == 1 and cov["checks_agreeing"]["count"] == 1
    # The declaration has no text; nothing from it reaches the logs.
    assert str(EXP["check"]["known_length"]) not in caplog.text


def test_reasons_when_uncalibrated(cc: TestClient) -> None:
    case_id, ref, _ = _case(cc)
    body = {"image": ref, "declaration": _decl(distortion=None, checks=[])}
    res = _post(cc, case_id, body).json()["result"]
    assert res["status"] == "partial"
    assert res["reasons"] == ["lens_distortion_not_declared", "no_check_length"]
    few = _decl(controls=EXP["controls"][:3])
    res = _post(cc, case_id, {"image": ref, "declaration": few}).json()["result"]
    assert res["status"] == "insufficient"
    assert "too_few_controls" in res["reasons"]
    assert res["payload"]["measurements"][0]["estimate"] is None


def test_errors(cc: TestClient) -> None:
    case_id, ref, _ = _case(cc, extra=b"\x00not an image")
    ok = {"image": ref, "declaration": _decl()}
    assert _post(cc, case_id, {**ok, "snapshot_id": "0" * 32}).json()["code"] == (
        "snapshot_changed"
    )
    other, _, _ = _case(cc)
    r = _post(cc, other, ok)
    assert r.status_code == 422 and r.json()["code"] == "ref_other_case"
    manifest = cc.get(f"/v1/cases/{case_id}/manifest").json()
    e2 = next(x for x in manifest["exhibits"] if x["source"]["file_id"] == "E2")["source"]
    bin_ref = {
        **ref,
        "file_id": "E2",
        "file_sha256": e2["file_sha256"],
        "parse_revision": e2["parse_revision"],
        "locator": {"kind": "whole"},
    }
    r = _post(cc, case_id, {**ok, "image": bin_ref})
    assert r.status_code == 422 and r.json()["code"] == "not_an_image"
    region = {"points": [{"x": 0, "y": 0}, {"x": 10, "y": 0}, {"x": 10, "y": 10}]}
    r = _post(cc, case_id, {**ok, "image": {**ref, "locator": {"kind": "image", "region": region}}})
    assert r.status_code == 422 and r.json()["code"] == "whole_image_required"
    far = _decl(
        measurements=[
            {
                "measurement_id": "m1",
                "start": {"x": 1, "y": 1},
                "end": {"x": 5000, "y": 1},
                "membership": "on_plane",
            }
        ]
    )
    r = _post(cc, case_id, {"image": ref, "declaration": far})
    assert r.status_code == 422 and r.json()["code"] == "point_out_of_bounds"
    assert "5000" not in r.text
