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


def test_document_renders_full_schema_13_report() -> None:
    from datetime import UTC, datetime

    from textstyle_api.document import render_document
    from textstyle_api.sessions import Job
    from textstyle_api.transport import Evidence, EvidenceFile
    from textstyle_core.schemas import (
        CaseValidation,
        ComparisonReport,
        QualityReport,
        StyleFeature,
        StyleFeatures,
    )

    q = QualityReport(eligible_messages=25, total_tokens=300, n_windows=1, sufficient=True)

    def rate(n: int, d: int) -> dict[str, object]:
        return {"value": n / d, "ci_lower": 0.0, "ci_upper": 0.15, "numerator": n, "denominator": d}

    out = {
        "n_authors": 22,
        "n_pairs": 36,
        "supports": rate(0, 36),
        "inconclusive": rate(36, 36),
        "inconsistent": rate(0, 36),
        "misleading_lr": rate(1, 36),
    }
    cv = CaseValidation.model_validate(
        {
            "writing_register": "sms",
            "calibration_population": "synthetic population",
            "validated_run": "synthetic-run",
            "condition_known_messages": 25,
            "condition_questioned_messages": 25,
            "case_known_messages": 30,
            "case_questioned_messages": 25,
            "same_author": out,
            "different_author": out,
            "cllr": 0.39,
            "note": "synthetic <note> & test",
        }
    )
    sf = StyleFeatures(
        writing_register="sms",
        source_analysis="synthetic",
        note="habits note",
        features=[
            StyleFeature(
                name="ellipsis_rate",
                label="uses ellipses (...)",
                units="count per word token",
                value_known=0.03,
                value_questioned=0.04,
                percentile_known=94.0,
                percentile_questioned=95.0,
                difference="within_normal_variation",
                shared_unusual=True,
                validated_auc=0.69,
                validated_auc_ci_lower=0.58,
                validated_auc_ci_upper=0.81,
                validated_n_authors=47,
            )
        ],
    )
    rep = ComparisonReport(
        decision="SUPPORTS",
        components=[],
        log10_likelihood_ratio=1.6,
        calibration_population="synthetic population",
        quality_a=q,
        quality_b=q,
        model_versions={"scorer": "x"},
        limitations=["a <b> limitation"],
        case_validation=cv,
        style_features=sf,
    )
    now = datetime(2026, 1, 1, tzinfo=UTC)
    ev = Evidence(
        file_a=EvidenceFile(
            sha256="a" * 64, n_bytes=1, format="txt", speaker="<A>", n_messages_used=30
        ),
        file_b=EvidenceFile(
            sha256="b" * 64, n_bytes=1, format="txt", speaker="B", n_messages_used=25
        ),
        declared_register="sms",
    )
    job = Job(
        job_id="j",
        owner="o",
        status="COMPLETED",
        stages_completed=["REPORTED"],
        model_profile="luar",
        model_version="profile-luar:x",
        created_at=now,
        expires_at=now,
        warnings=[],
        report=rep,
        evidence=ev,
        case_reference="C-1",
        examiner="E",
        report_sha256="c" * 64,
        audit_entry_sha256="d" * 64,
    )
    html = render_document(
        job, code_version="v", exported_at=now.isoformat(), audit_persistent=True
    )
    assert "about 39.8 times more probable" in html and "moderate support" in html
    assert "0% (0/36; 95% CI 0 to 15%)" in html
    assert "uses ellipses (...)" in html and "shared unusual habit" in html
    assert "&lt;A&gt;" in html and "<A>" not in html  # speaker names are escaped
    assert "synthetic &lt;note&gt; &amp; test" in html and "a &lt;b&gt; limitation" in html
    assert "MOCK" not in html and "held in memory only" not in html
    assert "Replay manifest: unavailable for this job." in html  # a job without a manifest


def test_manifest_binds_report_audit_and_document(tmp_path: Path) -> None:
    """T05: the exported manifest names the report and audit hashes the document prints, its own
    hash is printed on the document, its export is in the audit chain, and it holds no text or
    names. A changed report or audit entry fails against it."""
    from textstyle_api.replay import verify_manifest

    log = tmp_path / "audit.jsonl"
    c = _client(AuditLog(utc_now, log))
    job = _compare(c)
    body = c.get(f"/v1/comparisons/{job}/report").json()
    manifest = c.get(f"/v1/comparisons/{job}/manifest").json()
    assert manifest["result"]["report_sha256"] == body["report_sha256"]
    assert manifest["result"]["audit_entry_sha256"] == body["audit_entry_sha256"]
    assert manifest["result"]["audit_persistent"] is True
    html = c.get(f"/v1/comparisons/{job}/report/document").text
    assert manifest["manifest_sha256"] in html and "scripts/verify_manifest.py" in html
    text = json.dumps(manifest)
    for secret in ("Ava", "Ben", "synthetic", "CASE-7", "E. Xam"):
        assert secret not in text
    entries = [json.loads(x) for x in log.read_text().splitlines()]
    assert [e["event"] for e in entries] == [
        "comparison_created",
        "manifest_exported",
        "report_exported",
    ]
    assert entries[1]["manifest_sha256"] == manifest["manifest_sha256"]
    assert verify(log)[0] == []
    inputs = {"known": KNOWN.encode(), "questioned": QUEST.encode()}
    ok = verify_manifest(manifest, inputs=inputs, report=body, audit=entries)
    assert ok.status == "verified", ok.checks
    body["report"]["limitations"] = body["report"]["limitations"][1:]
    entries[0]["decision"] = "SUPPORTS"
    bad = verify_manifest(manifest, inputs=inputs, report=body, audit=entries)
    assert bad.status == "failed"
    assert {c.code for c in bad.checks if c.status == "fail"} == {
        "report_changed",
        "audit_chain_broken",
    }
