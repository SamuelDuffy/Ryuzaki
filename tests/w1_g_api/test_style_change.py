"""Phase 04 style-change case route: the Harbour Dispatch stream walkthrough, replay and stale
snapshots, errors, and the exclusion of exploratory results from every comparison verdict and
printable report. Every file and name here is synthetic."""

from __future__ import annotations

import importlib.util
import json
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from textstyle_api.audit import AuditLog
from textstyle_api.settings import Settings
from textstyle_core.schemas import AnalysisResult, ComparisonReport
from textstyle_core.schemas.style_change import StyleChangeResult

from .conftest import FakeClock, comparison_files, make_chat
from .test_evidence_foundation import HARBOUR, TEXTS, _add, _case

STREAM = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic_only" / "harbour_stream"
SEXP = json.loads((STREAM / "expected.json").read_text(encoding="utf-8"))
E3 = {**SEXP["exhibit"], "mapping": None}
STREAM_TEXTS = [
    m["content"]
    for m in json.loads((STREAM / E3["filename"]).read_text(encoding="utf-8"))["messages"]
    if len(m["content"]) > 20
]


@pytest.fixture
def cc(make_client: Callable[..., TestClient], tmp_path: Path, clock: FakeClock) -> TestClient:
    return make_client(settings=Settings(cases_dir=tmp_path / "store"), audit=AuditLog(clock))


def _harbour_case(c: TestClient) -> tuple[str, str]:
    """Harbour Dispatch E1 and E2 plus the E3 stream; the E3 `harbour-desk` account ref."""
    case_id = _case(c, HARBOUR)
    raw = (STREAM / E3["filename"]).read_bytes()
    files = {"file": (E3["filename"], raw, E3["media_type"])}
    r = c.post(f"/v1/cases/{case_id}/files", files=files, data={"file_id": "E3"})
    assert r.status_code == 201, r.text
    page = c.get(f"/v1/cases/{case_id}/evidence/events", params={"limit": 200, "file_id": "E3"})
    acct = next(
        e["account"]["account_ref"]
        for e in page.json()["events"]
        if e["account_label"] == SEXP["account_label"]
    )
    return case_id, acct


def _params(acct: str, **kw: Any) -> dict[str, Any]:
    return {
        "account_ref": acct,
        "start": SEXP["start"],
        "reference_end": SEXP["reference_end"],
        "end": SEXP["end"],
    } | kw


def _scan(c: TestClient, case_id: str, acct: str, **kw: Any) -> dict[str, Any]:
    r = c.get(f"/v1/cases/{case_id}/style-change", params=_params(acct, **kw))
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    body: dict[str, Any] = r.json()
    return body


def test_committed_stream_fixture_matches_its_generator() -> None:
    script = STREAM.parents[2].parent / "scripts" / "make_harbour_stream.py"
    spec = importlib.util.spec_from_file_location("make_harbour_stream", script)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    built = mod.build()
    assert sorted(built) == sorted(p.name for p in STREAM.iterdir())
    for name, data in built.items():
        assert (STREAM / name).read_bytes() == data, f"regenerate the fixture ({name})"


def test_harbour_stream_walkthrough(cc: TestClient, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    case_id, acct = _harbour_case(cc)
    body = _scan(cc, case_id, acct)
    result = StyleChangeResult.model_validate(body["result"])
    assert AnalysisResult.model_validate(body["result"]).result_id == result.result_id
    assert result.feature == "style_change_scan"
    assert result.observation_class == "algorithmic_candidate"
    assert result.scope.file_ids == ("E3",) and result.scope.account_refs == (acct,)
    p = result.payload
    # Only the E3 account: E2's matching `harbour-desk` label is another account.
    assert p.counts.n_account_messages == SEXP["n_account_messages"]
    assert dict(p.counts.n_excluded) == SEXP["excluded"]
    assert p.counts.n_reference_windows == SEXP["n_reference_windows"]
    assert len(p.windows) == SEXP["n_windows"]
    shift = SEXP["shift_boundary"]
    assert p.windows[shift - 1].last_ref.row_index == SEXP["shift_last_row_before"]
    assert p.windows[shift].first_ref.row_index == SEXP["shift_first_row_after"]
    loc = p.localization
    assert loc is not None and loc.status == "localized"
    assert loc.region_first <= shift <= loc.region_last
    assert [r.row_index for r in result.evidence_refs] == [
        p.windows[loc.peak_boundary - 1].last_ref.row_index,
        p.windows[loc.peak_boundary].first_ref.row_index,
    ]
    assert all(r.file_id == "E3" and r.case_id == case_id for r in result.evidence_refs)
    # Exploratory: no claim and an abstention until a null calibration passes the gate.
    assert p.claim_enabled is False and p.outcome == "abstain"
    assert p.abstentions == ("null_not_calibrated",) and result.status == "ready"
    confounds = {c.name: c.status for c in p.confounds}
    assert confounds["platform"] == "measured" and confounds["topic"] == "not_measured"
    # A selected source row opens through the audited foundation view.
    view = cc.post(
        f"/v1/cases/{case_id}/evidence/message-view",
        json={"ref": p.windows[shift].first_ref.model_dump(mode="json")},
    )
    assert view.status_code == 200
    # Replay of the same selection is identical.
    assert _scan(cc, case_id, acct)["result"] == body["result"]
    # No message text or label in the result or the logs.
    raw = json.dumps(body)
    assert not any(t in raw for t in STREAM_TEXTS + TEXTS)
    assert not any(t in caplog.text for t in STREAM_TEXTS + TEXTS)


def test_a_stale_snapshot_blocks_replay(cc: TestClient) -> None:
    case_id, acct = _harbour_case(cc)
    snap = _scan(cc, case_id, acct)["result"]["snapshot_id"]
    assert _scan(cc, case_id, acct, snapshot_id=snap)["result"]["snapshot_id"] == snap
    extra = {**HARBOUR["exhibits"]["E2"], "filename": "E2-dispatch-log.csv"}
    _add(cc, case_id, "E4", extra)
    r = cc.get(f"/v1/cases/{case_id}/style-change", params=_params(acct, snapshot_id=snap))
    assert r.status_code == 409 and r.json()["code"] == "snapshot_changed"
    fresh = _scan(cc, case_id, acct)["result"]
    assert fresh["snapshot_id"] != snap


def test_style_change_errors_use_the_envelope(cc: TestClient) -> None:
    case_id, acct = _harbour_case(cc)
    url = f"/v1/cases/{case_id}/style-change"

    def code(r: Any) -> tuple[int, str]:
        return r.status_code, r.json()["code"]

    bad = _params(acct, reference_end=SEXP["end"])
    assert code(cc.get(url, params=bad)) == (400, "invalid_selection")
    assert code(cc.get(url, params=_params("0" * 32))) == (422, "unknown_account_ref")
    assert code(cc.get(url, params=_params(acct, start="2026-03-03T06:00:00"))) == (
        400,
        "invalid_scope",
    )
    assert code(cc.get(url, params={"account_ref": acct})) == (400, "malformed_request")
    sparse = _params(acct, end="2026-03-05T12:00:00+00:00")
    body = _scan(cc, case_id, acct, end=sparse["end"])["result"]
    assert body["status"] == "insufficient" and body["reasons"] == ["insufficient_scan"]


def test_exploratory_results_never_enter_a_comparison_verdict_or_report(
    cc: TestClient,
) -> None:
    def job() -> tuple[dict[str, Any], str]:
        chat = make_chat({"Alpha Synth": 48, "Beta Synth": 48})
        r = cc.post(
            "/v1/comparisons",
            files=comparison_files(chat, chat),
            data={"speaker_a": "Alpha Synth", "speaker_b": "Beta Synth"},
        )
        assert r.status_code == 201, r.text
        jid = r.json()["job_id"]
        report = cc.get(f"/v1/comparisons/{jid}/report").json()["report"]
        doc = cc.get(f"/v1/comparisons/{jid}/report/document")
        assert doc.status_code == 200
        return report, doc.text

    before, doc_before = job()
    case_id, acct = _harbour_case(cc)
    scanned = _scan(cc, case_id, acct)["result"]
    after, doc_after = job()
    volatile = {"report_id", "created_at", "generated_at", "job_id"}
    assert {k: v for k, v in before.items() if k not in volatile} == {
        k: v for k, v in after.items() if k not in volatile
    }
    for text in (json.dumps(after), doc_after, doc_before):
        assert scanned["result_id"] not in text
        assert "style_change" not in text and "style change" not in text.lower()
    # The report contract has no place for one.
    schema = json.dumps(ComparisonReport.model_json_schema())
    assert "StyleChange" not in schema and "style_change" not in schema
