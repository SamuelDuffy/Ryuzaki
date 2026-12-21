"""FF13 integrity: case and deployment log verification and the offline verifier. Synthetic only.

Fixtures are made by the API and then altered on disk: the original log, an edited entry, two
entries reordered, a truncated tail (found against the service's own head, the custody entries
in the trail and a saved report) and a removed middle entry. The signed checkpoint is always
unavailable. Marker strings in the case name, custody parties and notes must never reach a
report or a package.
"""

from __future__ import annotations

import io
import json
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from ryuzaki_api import integrity_verify as iv
from ryuzaki_api.audit import AuditLog, verify_entries
from ryuzaki_api.settings import Settings
from ryuzaki_core.custody import verify_chain
from ryuzaki_core.schemas.custody import CustodyEvent

from .conftest import FakeClock, make_chat

CASE_NAME = "Integrity case QZI-NAME (synthetic)"
MARKERS = ("QZI-NAME", "QZI-PARTY", "QZI-LOC", "QZI-DESC", "Alpha Synth")


@pytest.fixture
def audit_path(tmp_path: Path) -> Path:
    return tmp_path / "audit" / "audit.jsonl"


@pytest.fixture
def cases_dir(tmp_path: Path) -> Path:
    return tmp_path / "store"


@pytest.fixture
def c(
    make_client: Callable[..., TestClient], clock: FakeClock, audit_path: Path, cases_dir: Path
) -> TestClient:
    s = Settings(cases_dir=cases_dir, case_retention_days=30, intake_worker=False)
    return make_client(settings=s, audit=AuditLog(clock, audit_path))


def _ok(r: Any, code: int = 200) -> dict[str, Any]:
    assert r.status_code == code, r.text
    out: dict[str, Any] = r.json()
    return out


def _case(c: TestClient) -> str:
    case_id: str = _ok(c.post("/v1/cases", json={"name": CASE_NAME}), 201)["case_id"]
    chat = make_chat({"Alpha Synth": 6, "Beta Synth": 6})
    _ok(c.post(f"/v1/cases/{case_id}/files", files={"file": ("c.txt", chat, "text/plain")}), 201)
    body = {
        "base_seq": 0,
        "actor_role": "custodian",
        "description": "Phone QZI-DESC",
        "item_kind": "device",
        "exhibit_ids": ["E1"],
        "to_party": "Store QZI-PARTY",
        "location": "Shelf QZI-LOC",
        "condition": "sealed_intact",
    }
    _ok(c.post(f"/v1/cases/{case_id}/custody/items", json=body), 201)
    tf = {
        "base_seq": 1,
        "actor_role": "custodian",
        "from_party": "Store QZI-PARTY",
        "to_party": "Examiner QZI-PARTY",
        "location": "Bench QZI-LOC",
        "reason": "examination",
        "condition": "sealed_intact",
    }
    _ok(c.post(f"/v1/cases/{case_id}/custody/items/C1/transfers", json=tf))
    return case_id


def _lines(p: Path) -> list[str]:
    return p.read_text(encoding="utf-8").splitlines()


def _no_markers(text: str) -> None:
    for m in MARKERS:
        assert m not in text, m


def _log(report: dict[str, Any], key: str) -> dict[str, Any]:
    return next(x for x in report["logs"] if x["key"] == key)


# -- the original logs ------------------------------------------------------------------------


def test_original_logs_pass_and_report_is_self_hashed(c: TestClient, cases_dir: Path) -> None:
    case_id = _case(c)
    dep = _ok(c.get("/v1/integrity"))
    assert dep["result"] == "pass" and dep["failures"] == []
    assert dep["report_sha256"] == iv.report_digest(dep)
    trail = _log(dep, "audit_trail")
    assert trail["status"] == "intact" and trail["checked_from_seq"] == 0
    assert trail["checked_to_seq"] == trail["head_seq"] == trail["n_entries"] - 1
    assert trail["intact_through_seq"] == trail["head_seq"]
    assert trail["cross_check"]["status"] == "consistent"
    assert _log(dep, f"{case_id}/custody")["n_entries"] == 2
    assert dep["persistence"]["audit_trail"] == "file"
    assert dep["persistence"]["fit_for_examination"] is True
    assert dep["checkpoint"]["status"] == "unavailable"
    assert dep["proves"] == list(iv.PROVES) and dep["does_not_prove"] == list(iv.DOES_NOT_PROVE)

    rep = _ok(c.get(f"/v1/cases/{case_id}/integrity"))
    assert rep["result"] == "pass" and rep["scope"] == "case"
    cust = _log(rep, f"{case_id}/custody")
    assert cust["status"] == "intact" and cust["checked_from_seq"] == 1
    assert cust["cross_check"]["status"] == "consistent"
    assert _log(rep, f"{case_id}/lifecycle")["status"] == "empty"
    assert rep["originals"]["n_exhibits"] == rep["originals"]["n_match"] == 1
    assert rep["case_trail"]["n_entries"] >= 4
    _no_markers(json.dumps(dep) + json.dumps(rep))


def test_parity_with_existing_chain_checks(
    c: TestClient, audit_path: Path, cases_dir: Path
) -> None:
    case_id = _case(c)
    entries = [json.loads(x) for x in _lines(audit_path)]
    assert iv.check_chain("audit_trail", entries)["status"] == "intact"
    assert verify_entries(entries) == []
    raw = json.loads((cases_dir / case_id / "lab" / "custody.json").read_text())["events"]
    events = [CustodyEvent.model_validate(e) for e in raw]
    assert verify_chain(events) == [] and iv.check_chain("custody", raw)["status"] == "intact"
    raw[0]["location"] = "Elsewhere"
    events = [CustodyEvent.model_validate(e) for e in raw]
    assert verify_chain(events) and iv.check_chain("custody", raw)["status"] == "broken"
    entries[1]["event"] = "case_updated"
    assert verify_entries(entries) and iv.check_chain("audit_trail", entries)["status"] == "broken"


# -- edited, reordered, truncated -------------------------------------------------------------


def test_edited_entry_names_exact_failure(c: TestClient, audit_path: Path) -> None:
    case_id = _case(c)
    lines = _lines(audit_path)
    e = json.loads(lines[2])
    e["file_bytes"] = 1
    lines[2] = json.dumps(e)
    audit_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    rep = _ok(c.get(f"/v1/cases/{case_id}/integrity"))
    trail = _log(rep, "audit_trail")
    assert rep["result"] == "fail" and trail["status"] == "broken"
    assert trail["first_problem_seq"] == 2 and trail["intact_through_seq"] == 1
    assert trail["problems"][0] == {
        "position": 3,
        "seq": 2,
        "code": "edited",
        "detail": "its content does not match its hash",
    }
    assert any("chain broken at entry 2 (line 3)" in f for f in rep["failures"])


def test_reordered_entries(c: TestClient, audit_path: Path) -> None:
    _case(c)
    lines = _lines(audit_path)
    lines[1], lines[2] = lines[2], lines[1]
    audit_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    trail = _log(_ok(c.get("/v1/integrity")), "audit_trail")
    assert trail["status"] == "broken" and trail["intact_through_seq"] == 0
    codes = {(p["seq"], p["code"]) for p in trail["problems"]}
    assert (1, "sequence") in codes and (1, "link") in codes and (2, "link") in codes


def test_removed_middle_entry(c: TestClient, audit_path: Path) -> None:
    _case(c)
    lines = _lines(audit_path)
    del lines[1]
    audit_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    trail = _log(_ok(c.get("/v1/integrity")), "audit_trail")
    assert trail["first_problem_seq"] == 1 and trail["problems"][0]["code"] == "sequence"


def test_truncated_tail_found_by_service_head_and_saved_report(
    c: TestClient, audit_path: Path
) -> None:
    case_id = _case(c)
    saved = _ok(c.get(f"/v1/cases/{case_id}/integrity"))
    lines = _lines(audit_path)
    audit_path.write_text("\n".join(lines[:-2]) + "\n", encoding="utf-8")
    # The chain that is left is intact: only another record of the head shows the cut.
    rep = _ok(c.post(f"/v1/cases/{case_id}/integrity/check", json={"anchor": saved}))
    trail = _log(rep, "audit_trail")
    assert trail["status"] == "intact"
    assert trail["cross_check"]["status"] == "inconsistent"
    assert f"this service last wrote entry {len(lines) - 1}" in trail["cross_check"]["detail"]
    a = next(x for x in rep["anchor"]["logs"] if x["key"] == "audit_trail")
    assert rep["anchor"]["status"] == "accepted" and a["status"] == "truncated"
    assert a["anchored_seq"] == len(lines) - 1
    assert rep["result"] == "fail"


def test_truncated_custody_log_found_by_trail(c: TestClient, cases_dir: Path) -> None:
    case_id = _case(c)
    p = cases_dir / case_id / "lab" / "custody.json"
    doc = json.loads(p.read_text())
    doc["events"] = doc["events"][:1]
    p.write_text(json.dumps(doc))
    rep = _ok(c.get(f"/v1/cases/{case_id}/integrity"))
    cust = _log(rep, f"{case_id}/custody")
    assert cust["status"] == "intact" and cust["cross_check"]["status"] == "inconsistent"
    assert "K2" in cust["cross_check"]["detail"]
    assert rep["result"] == "fail"


def test_saved_report_extends_and_rejects_altered(c: TestClient) -> None:
    case_id = _case(c)
    saved = _ok(c.get(f"/v1/cases/{case_id}/integrity"))
    later = _ok(c.post(f"/v1/cases/{case_id}/integrity/check", json={"anchor": saved}))
    a = {x["key"]: x for x in later["anchor"]["logs"]}
    assert later["result"] == "pass"
    # The trail has grown by nothing yet: the check is recorded after the report is made.
    assert a["audit_trail"]["status"] == "matches"
    again = _ok(c.post(f"/v1/cases/{case_id}/integrity/check", json={"anchor": saved}))
    a = {x["key"]: x for x in again["anchor"]["logs"]}
    assert a["audit_trail"]["status"] == "extends"
    assert a["audit_trail"]["unanchored_from_seq"] == saved["logs"][0]["head_seq"] + 1
    altered = {**saved, "result": "fail"}
    bad = _ok(c.post(f"/v1/cases/{case_id}/integrity/check", json={"anchor": altered}))
    assert bad["anchor"]["status"] == "rejected" and bad["result"] == "fail"
    other = _ok(c.post("/v1/integrity/check", json={"anchor": saved}))
    assert other["anchor"]["status"] == "rejected"


def test_changed_original(c: TestClient, cases_dir: Path) -> None:
    case_id = _case(c)
    f = cases_dir / case_id / "files" / "E1.bin"
    f.write_bytes(f.read_bytes() + b"x")
    rep = _ok(c.get(f"/v1/cases/{case_id}/integrity"))
    assert rep["originals"]["rows"][0]["status"] == "bytes_changed"
    assert "Original E1" in rep["failures"][0]


# -- persistence labels and the checkpoint ----------------------------------------------------


def test_in_memory_launch_is_labelled(
    make_client: Callable[..., TestClient], clock: FakeClock
) -> None:
    c = make_client(audit=AuditLog(clock))
    rep = _ok(c.get("/v1/integrity"))
    p = rep["persistence"]
    assert p["audit_trail"] == "memory" and p["fit_for_examination"] is False
    assert "Not for examination" in p["label"]
    assert _log(rep, "audit_trail")["cross_check"]["status"] == "not_applicable"
    assert rep["checkpoint"] == {"status": "unavailable", "reason": rep["checkpoint"]["reason"]}


def test_compose_launch_is_labelled(c: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RYUZAKI_LAUNCH_MODE", "compose")
    p = _ok(c.get("/v1/integrity"))["persistence"]
    assert p["launch_mode"] == "compose" and p["durable"] is True
    assert "Durable Compose path" in p["label"]


# -- recording and the portable package -------------------------------------------------------


def test_check_is_recorded_in_case_history(c: TestClient) -> None:
    case_id = _case(c)
    rep = _ok(c.post(f"/v1/cases/{case_id}/integrity/check", json={}))
    ev = _ok(c.get(f"/v1/cases/{case_id}/history"))["events"][-1]
    assert ev["event"] == "integrity_checked" and ev["export_sha256"] == rep["report_sha256"]
    assert ev["integrity_result"] == "pass" and ev["n_failures"] == 0


def _package(c: TestClient, url: str, tmp: Path, name: str, body: Any = None) -> Path:
    r = c.post(url, json=body or {})
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    p = tmp / name
    p.write_bytes(r.content)
    return p


def test_case_package_verifies_offline(c: TestClient, tmp_path: Path, audit_path: Path) -> None:
    case_id = _case(c)
    pkg = _package(c, f"/v1/cases/{case_id}/integrity/package", tmp_path, "case.zip")
    with zipfile.ZipFile(pkg) as zf:
        assert sorted(zf.namelist()) == ["VERIFY.txt", "custody.json", "report.json"]
        report = json.loads(zf.read("report.json"))
        _no_markers(zf.read("report.json").decode() + zf.read("VERIFY.txt").decode())
    out = iv.verify(pkg, extra={"audit_trail": audit_path})
    assert out["ok"], out
    assert out["report_sha256"] == report["report_sha256"]
    assert {c["check"] for c in out["checks"]} >= {
        "report",
        "custody",
        "custody_head",
        "case_trail",
    }

    # A report edited after download fails; so does a truncated custody log.
    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(pkg) as zin, zipfile.ZipFile(bad, "w") as zout:
        for n in zin.namelist():
            data = zin.read(n)
            if n == "custody.json":
                doc = json.loads(data)
                doc["events"] = doc["events"][:1]
                data = json.dumps(doc).encode()
            zout.writestr(n, data)
    out = iv.verify(bad)
    head = next(x for x in out["checks"] if x["check"] == "custody_head")
    assert not out["ok"] and not head["ok"] and "ends at entry 1" in head["detail"]


def test_deployment_package_cli(c: TestClient, tmp_path: Path, capsys: Any) -> None:
    _case(c)
    first = _package(c, "/v1/integrity/package", tmp_path, "d1.zip")
    with zipfile.ZipFile(first) as zf:
        assert "audit.jsonl" in zf.namelist()
        (tmp_path / "d1.json").write_bytes(zf.read("report.json"))
    second = _package(c, "/v1/integrity/package", tmp_path, "d2.zip")
    assert iv.main([str(second), "--anchor", str(tmp_path / "d1.json")]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert any(x["check"] == "anchor_audit_trail" and x["ok"] for x in printed["checks"])
    # The older report the other way round: the newer head is beyond the older log.
    assert iv.main([str(tmp_path / "d1.json"), "--anchor", str(_report(second, tmp_path))]) == 1
    printed = json.loads(capsys.readouterr().out)
    assert any("ends at" in x["detail"] for x in printed["checks"] if not x["ok"])


def _report(pkg: Path, tmp: Path) -> Path:
    with zipfile.ZipFile(pkg) as zf:
        out = tmp / f"{pkg.stem}.json"
        out.write_bytes(zf.read("report.json"))
    return out


def test_unreadable_log(c: TestClient, cases_dir: Path) -> None:
    case_id = _case(c)
    (cases_dir / case_id / "lab" / "lifecycle.json").write_text("{not json")
    rep = _ok(c.get(f"/v1/cases/{case_id}/integrity"))
    life = _log(rep, f"{case_id}/lifecycle")
    assert life["status"] == "unreadable" and rep["result"] == "fail"


def test_unknown_case_404(c: TestClient) -> None:
    assert c.get(f"/v1/cases/{'a' * 32}/integrity").status_code == 404


def test_package_is_a_zip_with_fixed_times(c: TestClient) -> None:
    case_id = _case(c)
    r = c.post(f"/v1/cases/{case_id}/integrity/package", json={})
    with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
        assert {i.date_time for i in zf.infolist()} == {(1980, 1, 1, 0, 0, 0)}
    assert r.headers["x-report-sha256"][:12] in r.headers["content-disposition"]
