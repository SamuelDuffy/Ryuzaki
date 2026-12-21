"""Gap 13: local Sigma and YARA rule matching over the synthetic fixture
tests/fixtures/synthetic_only/rule_match (a process-event JSONL export, a text file, an
over-limit export and two profiles written for the fixture), checked against its hand-written
expected.json: known benign match, near miss, unsupported format and resource-limit statuses,
reproducible run to run."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from ryuzaki_api.audit import AuditLog
from ryuzaki_api.settings import Settings
from ryuzaki_core.schemas.rule_match import RuleRunResult

from .conftest import FakeClock

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic_only" / "rule_match"
EXPECTED: dict[str, Any] = json.loads((FIX / "expected.json").read_text())
FILES = ["E1", "E2", "E3"]


@pytest.fixture
def audit(clock: FakeClock, tmp_path: Path) -> AuditLog:
    return AuditLog(clock, tmp_path / "audit.jsonl")


@pytest.fixture
def cc(make_client: Callable[..., TestClient], tmp_path: Path, audit: AuditLog) -> TestClient:
    return make_client(settings=Settings(cases_dir=tmp_path / "store"), audit=audit)


@pytest.fixture
def case_id(cc: TestClient) -> str:
    cid: str = cc.post("/v1/cases", json={"name": "Rule matching synthetic"}).json()["case_id"]
    for fid, name in EXPECTED["exhibits"].items():
        r = cc.post(
            f"/v1/cases/{cid}/exhibits",
            files={"file": (name, (FIX / name).read_bytes(), "application/octet-stream")},
            data={"file_id": fid},
        )
        assert r.status_code == 201, r.text
    return cid


def _import(cc: TestClient, case_id: str, name: str, data: bytes | None = None) -> Any:
    body = (FIX / name).read_bytes() if data is None else data
    return cc.post(
        f"/v1/cases/{case_id}/rule-profiles", files={"file": (name, body, "application/yaml")}
    )


def _run(cc: TestClient, case_id: str, profile_id: str, files: list[str], **kw: Any) -> Any:
    return cc.get(
        f"/v1/cases/{case_id}/rule-profiles/{profile_id}/matches",
        params={"file_id": files, **kw},
    )


@pytest.mark.parametrize("name", ["sigma-profile.yaml", "yara-profile.yaml"])
def test_profile_runs_match_the_hand_written_statuses(
    cc: TestClient, case_id: str, name: str
) -> None:
    exp = EXPECTED["profiles"][name]
    r = _import(cc, case_id, name)
    assert r.status_code == 201, r.text
    info = r.json()
    assert info["engine"]["engine"] == exp["engine"]
    got_rules = [
        [x["rule_id"], x["declared_status"], x["load_status"], x["refusal"]] for x in info["rules"]
    ]
    assert got_rules == exp["rules"]
    assert all(len(x["rule_sha256"]) == 64 for x in info["rules"])

    r = _run(cc, case_id, info["profile_id"], FILES)
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    result = RuleRunResult.model_validate(r.json()["result"])
    assert result.observation_class == "algorithmic_candidate"
    assert result.status == exp["status"]
    assert list(result.reasons) == exp["reasons"]
    p = result.payload
    assert p.engine == p.profile.engine
    targets = {
        t.file_id: [t.status, t.reason, t.reason_line, t.n_records, t.n_candidates]
        for t in p.targets
    }
    assert targets == exp["targets"]
    outcomes: dict[str, dict[str, str]] = {}
    for o in p.outcomes:
        outcomes.setdefault(str(o.rule_ordinal), {})[o.file_id] = o.outcome
    assert outcomes == exp["outcomes"]
    assert len(p.candidates) == len(exp["candidates"])
    for c, e in zip(p.candidates, exp["candidates"], strict=True):
        assert c.review == "examiner_review_candidate"
        assert (c.rule_ordinal, c.file_id) == (e["rule"], e["file"])
        assert c.rule_sha256 == info["rules"][e["rule"]]["rule_sha256"]
        data = (FIX / EXPECTED["exhibits"][c.file_id]).read_bytes()
        if exp["engine"] == "sigma":
            assert [x.line for x in c.citations] == e["lines"]
            assert [list(x.selections) for x in c.citations] == e["selections"]
            assert [list(x.fields) for x in c.citations] == e["fields"]
            lines = data.split(b"\n")
            for x in c.citations:
                assert x.line is not None
                cited = data[x.byte_offset : x.byte_offset + x.byte_length]
                assert cited == lines[x.line - 1]
        else:
            assert c.n_hits == e["n_hits"]
            marker = e["marker"].encode()
            for x in c.citations:
                cited = data[x.byte_offset : x.byte_offset + x.byte_length]
                assert cited.lower() == marker.lower()
                assert x.string_id == "$marker"
    # Reproducible: the same inputs give the same sealed result.
    again = _run(cc, case_id, info["profile_id"], FILES).json()["result"]
    assert again["result_id"] == result.result_id
    # No matched bytes or record values in the response.
    text = r.text
    for needle in (
        "RYZ-SYNTH-BENIGN",
        "synthetic-notepad",
        "synthetic-host-01",
        "examiner-fixture",
    ):
        assert needle not in text


@pytest.mark.parametrize("name,code", sorted(EXPECTED["unsupported_profiles"].items()))
def test_unsupported_profiles_are_refused_with_a_reason(
    cc: TestClient, case_id: str, name: str, code: str
) -> None:
    r = _import(cc, case_id, name)
    assert (r.status_code, r.json()["code"]) == (422, code)


def test_profiles_are_read_only_and_versioned(cc: TestClient, case_id: str, tmp_path: Path) -> None:
    first = _import(cc, case_id, "sigma-profile.yaml").json()
    assert _import(cc, case_id, "sigma-profile.yaml").json()["code"] == "rule_profile_exists"
    raw = (FIX / "sigma-profile.yaml").read_text()
    changed = raw.replace("status: stable", "status: test")
    r = _import(cc, case_id, "sigma-profile.yaml", changed.encode())
    assert (r.status_code, r.json()["code"]) == (409, "rule_profile_version_exists")
    r = _import(cc, case_id, "x.yaml", changed.replace('"1.0.0"', '"1.0.1"').encode())
    assert r.status_code == 201
    listed = cc.get(f"/v1/cases/{case_id}/rule-profiles").json()
    assert [p["version"] for p in listed["profiles"]] == ["1.0.0", "1.0.1"]
    assert {e["engine"]: e["available"] for e in listed["engines"]} == {
        "sigma": True,
        "yara": True,
    }
    assert "CommandLine" in listed["log_schema_fields"]
    # No update route: only import and delete.
    assert cc.put(f"/v1/cases/{case_id}/rule-profiles/{first['profile_id']}").status_code == 405
    r = cc.delete(f"/v1/cases/{case_id}/rule-profiles/{first['profile_id']}")
    assert r.status_code == 204
    assert _run(cc, case_id, first["profile_id"], ["E1"]).status_code == 404
    events = [
        e
        for e in cc.get(f"/v1/cases/{case_id}/history").json()["events"]
        if e["event"].startswith("rule_profile_")
    ]
    assert [(e["event"], e["rule_engine"], e["n_rules"], e["n_rules_loaded"]) for e in events] == [
        ("rule_profile_imported", "sigma", 7, 3),
        ("rule_profile_imported", "sigma", 7, 3),
        ("rule_profile_removed", "sigma", 7, 3),
    ]
    trail = (tmp_path / "audit.jsonl").read_text()
    assert "Synthetic process rules" not in trail and "sigma-profile.yaml" not in trail


def test_resource_limits_and_bounds(cc: TestClient, case_id: str) -> None:
    raw = (FIX / "sigma-profile.yaml").read_text()
    tight = raw.replace('"1.0.0"', '"tight"').replace(
        "max_target_bytes: 4096", "max_target_bytes: 4096\n  max_records: 2\n  max_targets: 2"
    )
    info = _import(cc, case_id, "t.yaml", tight.encode()).json()
    r = _run(cc, case_id, info["profile_id"], ["E1"])
    t = r.json()["result"]["payload"]["targets"][0]
    assert (t["status"], t["reason"], t["reason_line"]) == ("resource_limit", "records", 3)
    r = _run(cc, case_id, info["profile_id"], FILES)
    assert (r.status_code, r.json()["code"]) == (422, "too_many_targets")
    assert _run(cc, case_id, info["profile_id"], ["E9"]).json()["code"] == "unknown_exhibit"
    assert _run(cc, case_id, info["profile_id"], ["x"]).status_code == 400
    loose = raw.replace("max_target_bytes: 4096", "max_target_bytes: 999999999999")
    r = _import(cc, case_id, "l.yaml", loose.encode())
    assert (r.status_code, r.json()["code"]) == (422, "invalid_limits")
    cap = raw.replace('"1.0.0"', '"cap"').replace(
        "max_target_bytes: 4096", "max_target_bytes: 4096\n  max_candidates: 1"
    )
    info = _import(cc, case_id, "c.yaml", cap.encode()).json()
    res = _run(cc, case_id, info["profile_id"], ["E1"]).json()["result"]
    assert res["status"] == "partial" and res["reasons"] == ["candidates_truncated"]
    assert len(res["payload"]["candidates"]) == 1
    assert [o["outcome"] for o in res["payload"]["outcomes"]] == ["match", "no_match", "match"]


def test_snapshot_pin_and_no_text_in_logs(
    cc: TestClient, case_id: str, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    info = _import(cc, case_id, "yara-profile.yaml").json()
    r = _run(cc, case_id, info["profile_id"], ["E2"], snapshot_id="0" * 32)
    assert (r.status_code, r.json()["code"]) == (409, "snapshot_changed")
    assert _run(cc, case_id, info["profile_id"], ["E2"]).status_code == 200
    for needle in ("RYZ-SYNTH-BENIGN", "Synthetic file markers", "synthetic_benign_marker"):
        assert needle not in caplog.text


def test_a_missing_source_is_not_read(cc: TestClient, case_id: str, tmp_path: Path) -> None:
    info = _import(cc, case_id, "yara-profile.yaml").json()
    for p in (tmp_path / "store").rglob("*"):
        if p.is_file() and p.read_bytes() == (FIX / "E2-notes.txt").read_bytes():
            p.write_bytes(b"changed")
    res = _run(cc, case_id, info["profile_id"], ["E2"]).json()["result"]
    t = res["payload"]["targets"][0]
    assert (t["status"], t["reason"]) == ("not_read", "source_unavailable")
    assert res["reasons"] == ["source_unavailable"]
