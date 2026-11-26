"""Audit trail (hash chain), evidence hashes and the printable report document."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from textstyle_api.app import create_app
from textstyle_api.audit import AuditLog, verify
from textstyle_api.settings import utc_now

KNOWN = "\n".join(f"[2026-01-01 10:{i:02d}:00] Ava: synthetic known line {i} ok" for i in range(12))
QUEST = "\n".join(
    f"[2026-01-01 11:{i:02d}:00] Ben: synthetic questioned line {i} lol" for i in range(8)
)


def _client(audit: AuditLog) -> TestClient:
    c = TestClient(create_app(audit=audit))
    c.get("/v1/health")
    return c


def _compare(c: TestClient) -> str:
    res = c.post(
        "/v1/comparisons",
        files={
            "file_a": ("a.txt", KNOWN.encode(), "text/plain"),
            "file_b": ("b.txt", QUEST.encode(), "text/plain"),
        },
        data={
            "speaker_a": "Ava",
            "speaker_b": "Ben",
            "case_reference": "CASE-7",
            "examiner": "E. Xam",
        },
    )
    assert res.status_code == 201, res.text
    return str(res.json()["job_id"])


def test_report_carries_evidence_hashes_and_audit_chain(tmp_path: Path) -> None:
    log = tmp_path / "audit.jsonl"
    c = _client(AuditLog(utc_now, log))
    job = _compare(c)
    body = c.get(f"/v1/comparisons/{job}/report").json()
    assert body["evidence"]["file_a"]["sha256"] == hashlib.sha256(KNOWN.encode()).hexdigest()
    assert body["evidence"]["file_b"]["speaker"] == "Ben"
    assert body["case_reference"] == "CASE-7"
    doc = c.get(f"/v1/comparisons/{job}/report/document")
    assert doc.status_code == 200 and doc.headers["content-type"].startswith("text/html")
    html = doc.text
    assert body["report_sha256"] in html and body["audit_entry_sha256"] in html
    assert (
        "CASE-7" in html and "Signature" in html and "MOCK" in html
    )  # default profile is the mock
    assert "synthetic known line" not in html  # no message text in the document
    assert c.delete(f"/v1/comparisons/{job}").status_code == 204
    problems, last = verify(log)
    assert problems == [] and last is not None
    entries = [json.loads(x) for x in log.read_text().splitlines()]
    assert [e["event"] for e in entries] == [
        "comparison_created",
        "report_exported",
        "comparison_deleted",
    ]
    created = entries[0]
    assert created["file_a_sha256"] == body["evidence"]["file_a"]["sha256"]
    assert "Ava" not in log.read_text()  # subjects only as hashes
    assert created["speaker_a_sha256"] == hashlib.sha256(b"Ava").hexdigest()
    assert "synthetic" not in log.read_text()


def test_tampering_is_detected_and_a_broken_log_is_not_extended(tmp_path: Path) -> None:
    log = tmp_path / "audit.jsonl"
    a = AuditLog(utc_now, log)
    for i in range(3):
        a.append("comparison_created", job_id=f"j{i}", decision="INCONCLUSIVE")
    assert verify(log)[0] == []
    lines = log.read_text().splitlines()
    edited = lines[1].replace("INCONCLUSIVE", "SUPPORTS")
    log.write_text("\n".join([lines[0], edited, lines[2]]) + "\n")
    assert any("edited" in p for p in verify(log)[0])
    log.write_text("\n".join([lines[0], lines[2]]) + "\n")  # an entry removed
    assert any("chain broken" in p or "sequence" in p for p in verify(log)[0])
    with pytest.raises(RuntimeError):
        AuditLog(utc_now, log)
    # a fresh process continues an intact chain
    log.write_text("\n".join(lines) + "\n")
    b = AuditLog(utc_now, log)
    b.append("comparison_deleted", job_id="j0")
    assert verify(log)[0] == [] and verify(log)[1]["seq"] == 3  # type: ignore[index]
