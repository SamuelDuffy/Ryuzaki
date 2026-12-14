# ruff: noqa: RUF001  (the report's typographic minus and en dash are asserted as printed)
"""Audit trail (hash chain), evidence hashes and the printable report document."""

from __future__ import annotations

import hashlib
import json
import os
from html.parser import HTMLParser
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from textstyle_api.app import create_app
from textstyle_api.audit import AuditLog, verify
from textstyle_api.sessions import Job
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
    assert "about 39.8 times more likely" in html and "moderate support" in html
    assert "0% (0 of 36; 95% CI 0–15%)" in html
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


# --- T04: the printable report and the web views show the same material information ----------
# The fixtures are synthetic ReportResponse bodies. `*_facts.json` and `labels.json` hold the
# expected wording; the web side (apps/web/e2e/workspace-report.spec.ts) checks its own
# formatter and pages against the same files. Regenerate with T04_REGEN=1 after a deliberate
# wording change, and review the diff.

PARITY = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic_only" / "report_parity"


def _parity_job(name: str) -> Job:
    from datetime import UTC, datetime

    from textstyle_api.transport import ReportResponse

    body = ReportResponse.model_validate_json((PARITY / f"{name}_report.json").read_text())
    now = datetime(2026, 1, 1, tzinfo=UTC)
    return Job(
        job_id=body.job_id,
        owner="o",
        status=body.status,
        stages_completed=["REPORTED"],
        model_profile="luar",
        model_version="profile-luar:synthetic",
        created_at=now,
        expires_at=now,
        warnings=[],
        report=body.report,
        evidence=body.evidence,
        case_reference=body.case_reference,
        examiner=body.examiner,
        report_sha256=body.report_sha256,
        audit_entry_sha256=body.audit_entry_sha256,
    )


class _FactParser(HTMLParser):
    """Text of every `data-fact` element (tags stripped, entities decoded, spaces folded)."""

    def __init__(self) -> None:
        super().__init__()
        self.facts: list[tuple[str, str]] = []
        self._open: list[tuple[str | None, list[str]]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"br", "meta"}:
            return
        self._open.append((dict(attrs).get("data-fact"), []))

    def handle_endtag(self, tag: str) -> None:
        key, parts = self._open.pop()
        text = "".join(parts)
        if key is not None:
            self.facts.append((key, " ".join(text.split())))
        if self._open:
            self._open[-1][1].append(text)

    def handle_data(self, data: str) -> None:
        if self._open:
            self._open[-1][1].append(data)


def _printed_facts(job: Job) -> list[tuple[str, str]]:
    from textstyle_api.document import render_document

    html = render_document(job, code_version="v", exported_at="t", audit_persistent=True)
    p = _FactParser()
    p.feed(html)
    return p.facts


def _golden(name: str, value: object) -> object:
    path = PARITY / name
    if os.environ.get("T04_REGEN"):
        path.write_text(json.dumps(value, indent=1, ensure_ascii=False) + "\n")
    return json.loads(path.read_text())


@pytest.mark.parametrize("name", ["t04", "old"])
def test_printable_report_shows_exactly_the_material_facts(name: str) -> None:
    from textstyle_api.report_format import material_facts

    job = _parity_job(name)
    facts = [list(f) for f in material_facts(job.report, job.evidence)]
    assert facts == _golden(f"{name}_facts.json", facts)
    # Every fact once, in a data-fact element, with exactly the shared wording, in order.
    assert sorted(list(f) for f in _printed_facts(job)) == sorted(facts)


def test_wording_tables_match_the_web() -> None:
    from textstyle_api import report_format as rf

    labels = {
        **rf.LABEL_TABLES,
        "strength_bands": list(rf.STRENGTH_BANDS),
        "scale_source": rf.VERBAL_SCALE_SOURCE,
    }
    assert labels == _golden("labels.json", labels)


def test_parity_fixture_states_bound_mismatch_and_asymmetric_rates() -> None:
    """The acceptance fixture: an LR beyond its empirical bound, a mismatch warning and
    asymmetric error rates, each stated with its population, interval and distinct authors."""
    from textstyle_api.report_format import material_facts

    job = _parity_job("t04")
    f = dict(material_facts(job.report, job.evidence))
    assert f["lr"] == "log10 likelihood ratio 2.60"  # the value is never changed
    assert f["lr.bounds"] == "log10 LR −1.47 to 1.14"
    assert "stated at the bound (moderate support)" in f["lr.bounds.position"]
    assert f["lr.verbal"].startswith("The findings provide moderate support")  # not "strong"
    assert "synthetic email population" in f["lr.verbal"]
    assert "23 distinct authors" in f["lr.bounds.basis"]
    assert f["cell.0.title"] == (
        "Not validated for this condition: kind of writing (email) (too few validation authors; "
        "its SUPPORTS threshold is above what the data support)"
    )
    assert f["elig.0.rates"] == (
        "False SUPPORTS (different writers): 3% (3 of 120; 95% CI 1–7%), 41 distinct authors. "
        "False INCONSISTENT (same writer): 12% (11 of 90; 95% CI 6–21%), 38 distinct authors."
    )
    assert f["elig.0.withheld"] == "Not given: SUPPORTS, INCONSISTENT."
    assert f["validation.different_author.supports"] == "0% (5 of 1,250; 95% CI 0–1%)"
    assert f["validation.different_author.n_authors"] == "31"
    assert f["spec"].startswith("Comparison specification: " + "5e" * 16)
    assert f["checks.0"].endswith("(copied_text; reviewed)")
    assert f["checks.1"].endswith("(dates_partial; for information)")
    assert f["evidence.known.pooled.0"].endswith(
        "link basis: case documents; 2 repeated messages removed"
    )


def test_old_report_states_what_is_unavailable() -> None:
    from textstyle_api.report_format import material_facts

    job = _parity_job("old")
    f = dict(material_facts(job.report, job.evidence))
    assert f["eligibility"].startswith("Not recorded: this report (format 1.3)")
    assert f["cells"].startswith("Not recorded: this report (format 1.3)")
    assert f["lr.bounds"] == "unavailable for this report"
    assert f["validation"].startswith("Unavailable:")
    assert f["checks"] == "Evidence checks: not recorded for this comparison."
    assert f["spec"].startswith("Comparison specification: none recorded")
    assert f["component.0"] == (
        "luar (synthetic): raw unavailable, uncalibrated similarity (not a probability)"
    )


def test_number_formatting_matches_javascript_tofixed() -> None:
    from textstyle_api.report_format import fixed, signed, times

    assert fixed(12.5, 0) == "13" and fixed(0.125, 2) == "0.13"  # exact ties round up
    assert fixed(2.675, 2) == "2.67"  # 2.675 is just below the tie in binary, as in JS
    assert signed(-1.0) == "−1.00" and signed(0.004) == "0.00"
    assert times(2.07) == "117" and times(1.6) == "39.8" and times(4) == "10,000"


LARGE_LRS = [2.07, -1.6, 14.9, 15.0, -15.3, 28.0, -28.0, 28.5, 309.2, -399.99999, 1234.5]


def test_large_finite_lrs_format_without_overflow() -> None:
    """A large finite LR (the unclipped Platt branch allows one) is written in scientific form
    from the log, never by forming the ratio, and the printable report still renders. The TS
    formatter is checked against the same golden file (workspace-report.spec.ts)."""
    import dataclasses

    from textstyle_api.report_format import fixed, material_facts, times

    shown = [[v, times(v)] for v in LARGE_LRS]
    assert shown == _golden("times.json", shown)
    assert times(28.0) == "1.0 × 10^28" and times(-399.99999) == "1.0 × 10^400"
    assert times(1234.5) == "3.2 × 10^1,234"
    assert fixed(1e30, 2) == f"{int(1e30)}.00"  # wide enough precision, no InvalidOperation
    job = _parity_job("t04")
    for v in (28.0, -28.0, 400.0):
        assert job.report is not None
        rep = job.report.model_copy(update={"log10_likelihood_ratio": v})
        big = dataclasses.replace(job, report=rep)
        facts = dict(material_facts(rep, big.evidence))
        assert facts["lr"] == f"log10 likelihood ratio {'−' if v < 0 else ''}{fixed(abs(v), 2)}"
        assert "× 10^" in facts["lr.sentence"]
        assert sorted(list(f) for f in _printed_facts(big)) == sorted(
            list(f) for f in material_facts(rep, big.evidence)
        )
