"""ER07: sequential disclosure and blinded examination.

The case is the Harbour Dispatch demo (E1-E6) plus harbour_mixed (E7 PNG, E8 device log, E9
unsupported, E10 chat), seeded through the API, with synthetic context (notes, description, a
tag). The session declares three stages:

- stage 0: E1 and E2, no context;
- stage 1: E3 and E7, with the case notes;
- stage 2: E8, with the description, tags and filenames.

E4-E6, E9, E10 and the case name are never released. Withheld material is identified by values
read before the session starts (hashes, filenames, a message text, the context strings) and
must not appear in any answer while it is withheld. Synthetic only.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from ryuzaki_api.audit import AuditLog
from ryuzaki_api.review_blinding import SESSION_GETS, SESSION_READS
from ryuzaki_api.settings import Settings

from .conftest import FakeClock
from .test_artifacts_routes import SEED

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "tests" / "fixtures" / "synthetic_only"
DEMO = json.loads((FIX / "harbour_demo" / "expected.json").read_text(encoding="utf-8"))
MIXED = json.loads((FIX / "harbour_mixed" / "expected.json").read_text(encoding="utf-8"))
FILENAMES = {k: v["filename"] for k, v in {**DEMO["exhibits"], **MIXED["exhibits"]}.items()}
NOTES = "Synthetic briefing SENTINEL-NOTE-7f3: the questioned writer is said to be the pilot."
DESCRIPTION = "SENTINEL-DESC-91a synthetic"
TAG = "SENTINEL-TAG-2c"
REVIEW_TAG = "SENTINEL-REVIEW-8e"
CASE_NAME = "SENTINEL-NAME-55e Harbour (synthetic)"
STATEMENT = "Stage 0: the E1 and E2 writing is consistent with one writer (synthetic decision)."
STAGES = [
    {"label": "Questioned and known messages", "file_ids": ["E1", "E2"]},
    {"label": "Mail and image", "file_ids": ["E3", "E7"], "context": ["case_notes"]},
    {
        "label": "Device log and case context",
        "file_ids": ["E8"],
        "context": ["case_description", "exhibit_tags", "exhibit_filenames"],
    },
]
ALL = [f"E{i}" for i in range(1, 11)]
CID = "{case_id}"


@pytest.fixture
def audit_path(tmp_path: Path) -> Path:
    return tmp_path / "audit.jsonl"


@pytest.fixture
def app(
    make_client: Callable[..., TestClient], tmp_path: Path, audit_path: Path, clock: FakeClock
) -> Callable[[], TestClient]:
    """A fresh app over the same case directory and audit file (a reopen)."""

    def factory() -> TestClient:
        return make_client(
            settings=Settings(cases_dir=tmp_path / "store"), audit=AuditLog(clock, audit_path)
        )

    return factory


@pytest.fixture
def cc(app: Callable[[], TestClient]) -> TestClient:
    return app()


class Prior:
    """What the examiner could read before the session: used to recognise withheld material."""

    def __init__(self, cc: TestClient, case_id: str) -> None:
        self.case_id = case_id
        manifest = cc.get(f"/v1/cases/{case_id}/manifest").json()
        self.sha = {
            x["source"]["file_id"]: x["source"]["file_sha256"] for x in manifest["exhibits"]
        }
        self.message_refs: dict[str, dict[str, Any]] = {}
        for f in ("E1", "E3", "E4"):
            ev = cc.get(f"/v1/cases/{case_id}/evidence/events?file_id={f}&limit=1").json()
            self.message_refs[f] = ev["events"][0]["ref"]
            if f == "E1":
                self.focus: str = ev["events"][0]["account"]["account_ref"]
        self.artifact_refs: dict[str, dict[str, Any]] = {}
        for f in ("E1", "E7", "E8", "E9"):
            rows = cc.get(f"/v1/cases/{case_id}/artifacts?file_id={f}&limit=1").json()["rows"]
            self.artifact_refs[f] = rows[0]["ref"]
        view = cc.post(
            f"/v1/cases/{case_id}/evidence/message-view", json={"ref": self.message_refs["E3"]}
        )
        assert view.status_code == 200, view.text
        self.e3_text: str = view.json()["text"]
        run = cc.post(f"/v1/cases/{case_id}/search", json={"query": "harbour"})
        assert run.status_code == 200, run.text
        self.search_id: str = run.json()["search_id"]
        assert len(self.e3_text) >= 8


def _seed(cc: TestClient) -> tuple[str, Prior]:
    case_id: str = SEED.seed_case(cc, name=CASE_NAME)
    SEED.seed_mixed(cc, case_id)
    r = cc.patch(f"/v1/cases/{case_id}", json={"notes": NOTES, "description": DESCRIPTION})
    assert r.status_code == 200, r.text
    assert cc.put(f"/v1/cases/{case_id}/files/E1/tags", json={"tags": [TAG]}).status_code == 200
    # RP05: an examiner review tag on released rows (E1): withheld during a session too.
    rows = cc.get(f"/v1/cases/{case_id}/artifacts?file_id=E1&limit=3").json()["rows"]
    items = [{"ref": r["ref"], "expected_rev": 0} for r in rows]
    r = cc.post(
        f"/v1/cases/{case_id}/review/bulk",
        json={"action": "tag", "tag": REVIEW_TAG, "items": items},
    )
    assert r.status_code == 200, r.text
    assert REVIEW_TAG in cc.get(f"/v1/cases/{case_id}/artifacts?file_id=E1&limit=3").text
    return case_id, Prior(cc, case_id)


def _start(cc: TestClient, case_id: str, stages: list[dict[str, Any]] = STAGES) -> dict[str, Any]:
    r = cc.post(f"/v1/cases/{case_id}/review-sessions", json={"stages": stages})
    assert r.status_code == 201, r.text
    body: dict[str, Any] = r.json()
    return body


def _decide(cc: TestClient, case_id: str, sid: str, stage: int, text: str) -> dict[str, Any]:
    r = cc.post(
        f"/v1/cases/{case_id}/review-sessions/{sid}/decisions",
        json={"stage_index": stage, "statement": text},
    )
    assert r.status_code == 200, r.text
    body: dict[str, Any] = r.json()
    return body


def _secrets(prior: Prior, withheld: list[str], context: list[str]) -> list[str]:
    out = [prior.sha[f] for f in withheld] + [FILENAMES[f] for f in withheld]
    if "E3" in withheld:
        out.append(prior.e3_text)
    out += context
    return out


def _leaks(text: str, secrets: list[str], withheld: list[str]) -> list[str]:
    hits = [s for s in secrets if s in text]
    hits += [f for f in withheld if re.search(rf'"{f}"', text)]
    return hits


# -- every case route ---------------------------------------------------------------------------

Call = tuple[str, str, dict[str, Any]]
"""(method, url template, httpx keyword arguments); `{case_id}` is filled in."""


def _ref_body(prior: Prior, f: str, artifact: bool = False) -> dict[str, Any]:
    if artifact or f not in prior.message_refs:
        return {"ref": prior.artifact_refs[f]}
    return {"ref": prior.message_refs[f]}


def _mail_body(item: int | None) -> dict[str, Any]:
    ptr: dict[str, Any] = {"file_id": "E3", "item": item, "part": None if item is not None else "1"}
    return {"pointer": ptr, "file_sha256": "0" * 64}


def _probes(
    prior: Prior, snapshot_id: str = "0" * 32
) -> dict[tuple[str, str], tuple[list[Call], list[Call]]]:
    """Per route: calls that aim at withheld material (refused), and calls the session view
    makes (answered from released material, or refused as a write). `snapshot_id` is the
    session view's snapshot."""
    c = f"/v1/cases/{CID}"
    snap: dict[str, Any] = {}
    sid = f"snapshot_id={snapshot_id}"
    focus = f"focus={prior.focus}&{sid}"
    window = (
        "start=2020-01-01T00:00:00Z&reference_end=2030-01-01T00:00:00Z&end=2031-01-01T00:00:00Z"
    )
    timeline_q = {
        "": "",
        "/records": f"?{sid}",
        "/heatmap": "",
        "/event": "?event=2026-03-01T00:00:00Z&duration_seconds=86400",
        "/latency": "",
    }
    plain_export = {"items": [{"kind": "coverage"}, {"kind": "timeline"}]}
    return {
        ("GET", "/v1/cases/{case_id}"): ([], [("GET", c, snap)]),
        ("PATCH", "/v1/cases/{case_id}"): ([("PATCH", c, {"json": {"notes": "x"}})], []),
        ("DELETE", "/v1/cases/{case_id}"): ([("DELETE", c, snap)], []),
        ("GET", "/v1/cases/{case_id}/files"): ([], [("GET", f"{c}/files", snap)]),
        ("POST", "/v1/cases/{case_id}/files"): (
            [
                (
                    "POST",
                    f"{c}/files",
                    {"files": {"file": ("x.txt", b"[2026-01-01 10:00:00] a: hi\n")}},
                )
            ],
            [],
        ),
        ("PUT", "/v1/cases/{case_id}/files/{file_id}/tags"): (
            [
                ("PUT", f"{c}/files/E3/tags", {"json": {"tags": []}}),
                ("PUT", f"{c}/files/E1/tags", {"json": {"tags": []}}),
            ],
            [],
        ),
        ("GET", "/v1/cases/{case_id}/files/{file_id}/content"): (
            [("GET", f"{c}/files/{f}/content", snap) for f in ("E3", "E4", "E10", "E99")],
            [("GET", f"{c}/files/E1/content", snap)],
        ),
        ("DELETE", "/v1/cases/{case_id}/files/{file_id}"): (
            [("DELETE", f"{c}/files/E3", snap), ("DELETE", f"{c}/files/E1", snap)],
            [],
        ),
        ("GET", "/v1/cases/{case_id}/history"): ([], [("GET", f"{c}/history", snap)]),
        ("POST", "/v1/cases/{case_id}/plan-approvals"): (
            [
                (
                    "POST",
                    f"{c}/plan-approvals",
                    {
                        "json": {
                            "tool": "compare_accounts",
                            "known": {"file_id": "E1", "account": "a"},
                            "questioned": {"file_id": "E2", "account": "b"},
                        }
                    },
                )
            ],
            [],
        ),
        ("GET", "/v1/cases/{case_id}/evidence/events"): (
            [("GET", f"{c}/evidence/events?file_id=E3", snap)],
            [("GET", f"{c}/evidence/events?limit=200", snap)],
        ),
        ("POST", "/v1/cases/{case_id}/evidence/message-view"): (
            [("POST", f"{c}/evidence/message-view", {"json": _ref_body(prior, "E3")})],
            [("POST", f"{c}/evidence/message-view", {"json": _ref_body(prior, "E1")})],
        ),
        **{
            ("GET", f"/v1/cases/{{case_id}}/timeline{p}"): (
                [("GET", f"{c}/timeline{p}?file_id=E4", snap)],
                [("GET", f"{c}/timeline{p}{q}", snap)],
            )
            for p, q in timeline_q.items()
        },
        ("GET", "/v1/cases/{case_id}/manifest"): ([], [("GET", f"{c}/manifest", snap)]),
        ("POST", "/v1/cases/{case_id}/artifacts/resolve"): (
            [
                ("POST", f"{c}/artifacts/resolve", {"json": _ref_body(prior, f)})
                for f in ("E7", "E9")
            ],
            [("POST", f"{c}/artifacts/resolve", {"json": _ref_body(prior, "E1", True)})],
        ),
        ("POST", "/v1/cases/{case_id}/exhibits"): (
            [("POST", f"{c}/exhibits", {"files": {"file": ("x.bin", b"\x00\x01")}})],
            [],
        ),
        ("GET", "/v1/cases/{case_id}/artifacts"): (
            [
                ("GET", f"{c}/artifacts?file_id=E7", snap),
                ("GET", f"{c}/artifacts?file_id=E8", snap),
            ],
            [
                ("GET", f"{c}/artifacts?limit=200", snap),
                ("GET", f"{c}/artifacts?undated=only", snap),
            ],
        ),
        ("POST", "/v1/cases/{case_id}/artifacts/content"): (
            [("POST", f"{c}/artifacts/content", {"json": _ref_body(prior, "E7")})],
            [],
        ),
        ("POST", "/v1/cases/{case_id}/artifacts/view"): (
            [("POST", f"{c}/artifacts/view", {"json": _ref_body(prior, f)}) for f in ("E8", "E3")],
            [("POST", f"{c}/artifacts/view", {"json": _ref_body(prior, "E1", True)})],
        ),
        ("POST", "/v1/cases/{case_id}/specs"): ([("POST", f"{c}/specs", {"json": {}})], []),
        ("GET", "/v1/cases/{case_id}/specs/{spec_id}"): (
            [],
            [("GET", f"{c}/specs/{'a' * 32}", snap)],
        ),
        ("POST", "/v1/cases/{case_id}/specs/{spec_id}/comparisons"): (
            [("POST", f"{c}/specs/{'a' * 32}/comparisons", {"json": {}})],
            [],
        ),
        ("POST", "/v1/cases/{case_id}/cross-compare"): (
            [
                (
                    "POST",
                    f"{c}/cross-compare",
                    {"json": {"questioned_file_id": "E3", "candidates_file_id": "E1"}},
                )
            ],
            [
                (
                    "POST",
                    f"{c}/cross-compare",
                    {"json": {"questioned_file_id": "E1", "candidates_file_id": "E2"}},
                )
            ],
        ),
        ("GET", "/v1/cases/{case_id}/reuse"): (
            [("GET", f"{c}/reuse?file_id=E4", snap)],
            [("GET", f"{c}/reuse", snap)],
        ),
        ("GET", "/v1/cases/{case_id}/style-change"): (
            [("GET", f"{c}/style-change?file_id=E3", snap)],
            [("GET", f"{c}/style-change?account_ref={prior.focus}&{window}", snap)],
        ),
        # ER08: refused during a session (default; its reads are not limited to released files).
        ("GET", "/v1/cases/{case_id}/accommodation"): (
            [
                ("GET", f"{c}/accommodation", snap),
                ("GET", f"{c}/accommodation?file_id=E1", snap),
            ],
            [],
        ),
        ("GET", "/v1/cases/{case_id}/accommodation/dyad"): (
            [
                (
                    "GET",
                    f"{c}/accommodation/dyad?{sid}&focal_account_ref={prior.focus}"
                    f"&partner_account_ref={'a' * 32}",
                    snap,
                )
            ],
            [],
        ),
        ("GET", "/v1/cases/{case_id}/writing-features"): (
            [("GET", f"{c}/writing-features?file_id=E3", snap)],
            [("GET", f"{c}/writing-features", snap)],
        ),
        ("GET", "/v1/cases/{case_id}/writing-features/records"): (
            [("GET", f"{c}/writing-features/records?file_id=E3", snap)],
            [("GET", f"{c}/writing-features/records?{sid}&feature=char_count", snap)],
        ),
        ("POST", "/v1/cases/{case_id}/exports"): (
            [
                (
                    "POST",
                    f"{c}/exports",
                    {"json": {"items": [{"kind": "coverage", "scope": {"file_ids": ["E3"]}}]}},
                ),
                (
                    "POST",
                    f"{c}/exports",
                    {"json": {"items": [{"kind": "message", "ref": prior.message_refs["E4"]}]}},
                ),
            ],
            [("POST", f"{c}/exports", {"json": plain_export})],
        ),
        **{
            ("GET", f"/v1/cases/{{case_id}}/communications{p}"): (
                [("GET", f"{c}/communications{p}?file_id=E3", snap)],
                [("GET", f"{c}/communications{p}?{focus}", snap)],
            )
            for p in ("", "/edges", "/accounts")
        },
        ("GET", "/v1/cases/{case_id}/communications/edges/{edge_id}/records"): (
            [("GET", f"{c}/communications/edges/{'e' * 32}/records?file_id=E3", snap)],
            [("GET", f"{c}/communications/edges/{'e' * 32}/records?{focus}", snap)],
        ),
        ("POST", "/v1/cases/{case_id}/device-logs"): (
            [("POST", f"{c}/device-logs", {"files": {"file": ("x.csv", b"a,b\n1,2\n")}})],
            [],
        ),
        ("GET", "/v1/cases/{case_id}/device-records"): (
            [("GET", f"{c}/device-records?file_id=E8", snap)],
            [("GET", f"{c}/device-records", snap)],
        ),
        ("POST", "/v1/cases/{case_id}/clocks/reconcile"): (
            [
                (
                    "POST",
                    f"{c}/clocks/reconcile",
                    {
                        "json": {
                            "reference_file_id": "E8",
                            "anchors": [],
                            "targets": [prior.artifact_refs["E8"]],
                        }
                    },
                )
            ],
            [],
        ),
        ("POST", "/v1/cases/{case_id}/clocks/fit"): (
            [
                (
                    "POST",
                    f"{c}/clocks/fit",
                    {
                        "json": {
                            "reference_file_id": "E8",
                            "anchors": [],
                            "targets": [prior.artifact_refs["E8"]],
                        }
                    },
                )
            ],
            [],
        ),
        # Saved clock declarations live in the case record outside the session view: refused.
        ("GET", "/v1/cases/{case_id}/clock-declarations"): (
            [("GET", f"{c}/clock-declarations", snap)],
            [],
        ),
        ("POST", "/v1/cases/{case_id}/clock-declarations"): (
            [("POST", f"{c}/clock-declarations", {"json": {"declaration": {}}})],
            [],
        ),
        ("GET", "/v1/cases/{case_id}/clocks/declared"): (
            [("GET", f"{c}/clocks/declared?policy=latest_saved", snap)],
            [],
        ),
        # Routes that read their own storage (RP02 intake, RP04 search and derivatives): the
        # session view does not reach it, so they are refused whole while a session is active.
        **{
            (m, f"/v1/cases/{{case_id}}{p}"): (
                [(m, c + re.sub(r"\{[a-z_]+\}", "a" * 32, p), body)],
                [],
            )
            for m, p, body in (
                ("POST", "/intake/batches", {"json": {}}),
                ("GET", "/intake/batches", snap),
                ("GET", "/intake/batches/{batch_id}", snap),
                ("PUT", "/intake/batches/{batch_id}/items/{item_id}/content", {"content": b"x"}),
                ("POST", "/intake/batches/{batch_id}/items/{item_id}/retry", snap),
                ("POST", "/intake/batches/{batch_id}/items/{item_id}/cancel", snap),
                ("POST", "/intake/batches/{batch_id}/cancel", snap),
                ("POST", "/artifacts/derivatives", {"json": {}}),
                ("GET", "/artifacts/derivatives", snap),
                ("POST", "/artifacts/derivatives/{derivative_id}/approve", snap),
                ("POST", "/artifacts/derivatives/{derivative_id}/revoke", snap),
                ("POST", "/search", {"json": {"query": "harbour"}}),
                ("GET", "/search/runs/{search_id}", snap),
                ("GET", "/search/runs/{search_id}/breadcrumb", snap),
                ("POST", "/search/runs/{search_id}/rerun", snap),
                ("POST", "/search/context", {"json": {}}),
                ("POST", "/search/saved", {"json": {}}),
                ("GET", "/search/saved", snap),
                ("GET", "/search/saved/{saved_id}", snap),
                # RP05 review state and notes: the examiner's own annotations.
                ("POST", "/review/bulk", {"json": {"action": "reviewed", "items": []}}),
                ("GET", "/review/ops/{op_id}", snap),
                ("GET", "/review/history", snap),
                ("GET", "/review/items/{artifact_id}", snap),
                ("POST", "/review/notes", {"json": {}}),
                ("PUT", "/review/notes/{note_id}", {"json": {}}),
                ("DELETE", "/review/notes/{note_id}", snap),
                # RP07 previews: generated into the case's derivative storage.
                ("POST", "/artifacts/previews", {"json": {"refs": []}}),
                ("POST", "/artifacts/preview", {"json": {}}),
                # ER04 hypothesis matrices: examiner assertions in their own storage.
                ("GET", "/hypotheses", snap),
                ("POST", "/hypotheses", {"json": {}}),
                ("PUT", "/hypotheses/{matrix_id}", {"json": {}}),
                ("DELETE", "/hypotheses/{matrix_id}", snap),
                # AI-3 lead verification: agent drafts and reviewer decisions in own storage.
                ("GET", "/lead-reviews", snap),
                ("POST", "/lead-reviews", {"json": {}}),
                ("GET", "/lead-reviews/{review_id}", snap),
                ("POST", "/lead-reviews/{review_id}/start", {"json": {"round": 1}}),
                ("POST", "/lead-reviews/{review_id}/reveal", {"json": {"round": 1}}),
                ("POST", "/lead-reviews/{review_id}/decision", {"json": {}}),
                ("POST", "/lead-reviews/{review_id}/promote", {"json": {"round": 1}}),
                # Case findings: investigator statements and the report, in own storage.
                ("GET", "/findings", snap),
                ("POST", "/findings", {"json": {}}),
                ("PUT", "/findings/{finding_id}", {"json": {}}),
                ("DELETE", "/findings/{finding_id}", snap),
                ("POST", "/findings/report", {"json": {}}),
                # RP10 redactions and RP09 exhibit packages: derivative storage and writes.
                ("POST", "/redactions", {"json": {}}),
                ("GET", "/redactions", snap),
                ("POST", "/redactions/{derivative_id}/check", snap),
                ("POST", "/redactions/{derivative_id}/content", snap),
                ("POST", "/redactions/{derivative_id}/image", snap),
                ("POST", "/redactions/{derivative_id}/export", snap),
                ("POST", "/exhibit-packages/plan", {"json": {}}),
                ("POST", "/exhibit-packages", {"json": {}}),
                # Wave 3 analyses and examiner records, refused by default during a session
                # (each reads its own storage or analyses the whole case): ER02 objections,
                # ER03 fragility, ER06 acquisitions, ER09 dependencies, BT02 video timing,
                # BT04 plane measurement, BT05 sector check, RP11 mixed timeline.
                ("GET", "/objections", snap),
                ("POST", "/objections/review", {"json": {}}),
                ("PUT", "/objections/{objection_id}", {"json": {}}),
                ("GET", "/fragility", snap),
                ("POST", "/fragility", {"json": {}}),
                # AI-1 investigation jobs: an agent reading the case is refused in a session.
                ("GET", "/investigations", snap),
                ("POST", "/investigations", {"json": {}}),
                ("GET", "/investigations/{job_id}", snap),
                ("POST", "/investigations/{job_id}/run", snap),
                ("GET", "/investigations/{job_id}/leads", snap),
                ("GET", "/investigations/{job_id}/lead-summaries", snap),
                ("POST", "/investigations/{job_id}/leads/{lead_id}/review", snap),
                # Evidence-first notes review: reads notes and records in their own storage.
                ("GET", "/investigations/{job_id}/notes-review", snap),
                ("PUT", "/investigations/{job_id}/notes-authorization", {"json": {}}),
                ("POST", "/investigations/{job_id}/reconcile", snap),
                ("GET", "/acquisitions", snap),
                ("PUT", "/acquisitions/{matrix_id}", {"json": {}}),
                ("DELETE", "/acquisitions/{matrix_id}", snap),
                ("GET", "/dependencies", snap),
                ("POST", "/dependencies/declarations", {"json": {}}),
                ("DELETE", "/dependencies/declarations/{declaration_id}", snap),
                ("POST", "/exhibits/{file_id}/video-timing", {"json": {}}),
                # BT03 audio review: the overview reduces original samples; the records are
                # the examiner's own storage.
                ("POST", "/exhibits/{file_id}/audio-overview", {"json": {}}),
                ("GET", "/exhibits/{file_id}/audio-records", snap),
                ("POST", "/exhibits/{file_id}/audio-marks", {"json": {}}),
                ("DELETE", "/exhibits/{file_id}/audio-marks/{mark_id}", snap),
                ("PUT", "/exhibits/{file_id}/audio-conditions", {"json": {}}),
                # LOWLEVEL SQLite inspection: refused during a session (not yet shown to filter).
                ("POST", "/exhibits/{file_id}/sqlite-inspect", {"json": {}}),
                ("POST", "/exhibits/{file_id}/sqlite-page", {"json": {"source": "db", "page": 1}}),
                ("POST", "/measure/plane", {"json": {}}),
                # BT06 footwear review: examiner declarations in their own storage, refused.
                ("GET", "/footwear", snap),
                ("PUT", "/footwear/images/{file_id}", {"json": {}}),
                ("DELETE", "/footwear/images/{file_id}", snap),
                ("PUT", "/footwear/comparisons", {"json": {}}),
                ("DELETE", "/footwear/comparisons/{comparison_id}", snap),
                ("PUT", "/footwear/gallery", {"json": {}}),
                ("POST", "/sectors/check", {"json": {}}),
                ("GET", "/timeline/mixed", snap),
                ("GET", "/timeline/mixed/records", snap),
                ("GET", "/timeline/mixed/locate", snap),
                # P07 evidence channels: reads every scoped exhibit's context (refused).
                ("GET", "/evidence-channels", snap),
                # XCASE: pool membership and cross-case correlation.
                ("GET", "/correlation-pool", snap),
                ("PUT", "/correlation-pool", {"json": {"pool": "p"}}),
                ("DELETE", "/correlation-pool", snap),
                ("POST", "/correlations", {"json": {}}),
                # XCASE-PHONE: identifier columns and parsed identifiers (refused by default).
                ("GET", "/exhibits/{file_id}/identifier-columns", snap),
                ("PUT", "/exhibits/{file_id}/identifier-columns", {"json": {}}),
                ("DELETE", "/exhibits/{file_id}/identifier-columns", snap),
                ("POST", "/identifiers", {"json": {}}),
                # Optional 11 entity mentions: the examiner's records in their own storage.
                ("POST", "/entities/mentions", {"json": {}}),
                ("POST", "/entities/mentions/review", {"json": {}}),
                ("GET", "/entities", snap),
                ("POST", "/entities", {"json": {}}),
                ("POST", "/entities/export", {"json": {}}),
                # Phase 08 conversation reconstruction (analyses the whole case; decisions are
                # examiner records in their own storage).
                ("GET", "/reconstruction", snap),
                ("POST", "/reconstruction/decisions", {"json": {}}),
                ("DELETE", "/reconstruction/decisions/{decision_id}", snap),
                # Lab slice: examination requests, processing runs and retention policy.
                ("GET", "/lab/requests", snap),
                ("POST", "/lab/requests", {"json": {}}),
                ("GET", "/lab/requests/{request_id}", snap),
                ("PATCH", "/lab/requests/{request_id}", {"json": {}}),
                ("POST", "/lab/requests/{request_id}/transitions", {"json": {}}),
                ("POST", "/lab/requests/{request_id}/runs", {"json": {}}),
                ("POST", "/lab/requests/{request_id}/runs/{run_id}/retry", {"json": {}}),
                ("POST", "/lab/requests/{request_id}/runs/{run_id}/cancel", {"json": {}}),
                ("GET", "/retention", snap),
                ("PUT", "/retention", {"json": {}}),
                # LE01 custody log and LE03 holds, purge scope and purge.
                ("GET", "/custody", snap),
                ("POST", "/custody/items", {"json": {}}),
                ("POST", "/custody/items/{item_id}/transfers", {"json": {}}),
                ("POST", "/custody/items/{item_id}/receipts", {"json": {}}),
                ("POST", "/custody/items/{item_id}/links", {"json": {}}),
                ("POST", "/custody/items/{item_id}/corrections", {"json": {}}),
                ("GET", "/holds", snap),
                ("POST", "/holds", {"json": {}}),
                ("POST", "/holds/{hold_id}/release", {"json": {}}),
                ("GET", "/purge-scope", snap),
                ("POST", "/purge", {"json": {}}),
                # file-triage: file checks read every exhibit's bytes; hash sets their storage.
                ("GET", "/file-checks", snap),
                ("GET", "/hash-sets", snap),
                ("POST", "/hash-sets", {"json": {}}),
                ("DELETE", "/hash-sets/{set_id}", snap),
                # Phase 10 cross-platform eligibility: specifications, diagnostics (read the
                # two sides' messages) and the enrollment record, in their own storage.
                ("GET", "/cross-platform", snap),
                ("POST", "/cross-platform/specs", {"json": {}}),
                ("DELETE", "/cross-platform/specs/{spec_id}", snap),
                ("GET", "/cross-platform/specs/{spec_id}/eligibility", snap),
                ("POST", "/cross-platform/enrollment/specimens", {"json": {}}),
                ("POST", "/cross-platform/enrollment/units", {"json": {}}),
                ("DELETE", "/cross-platform/enrollment/{entry_id}", snap),
                # P06 boundary review: the examiner's marks and groups in their own storage.
                ("GET", "/boundary-review", snap),
                ("PUT", "/boundary-review/marks", {"json": {}}),
                ("PUT", "/boundary-review/groups", {"json": {}}),
            )
        },
        # RP06 context views, RP08 locations, BT07 parser comparison: read through the store.
        ("POST", "/v1/cases/{case_id}/context/thread"): (
            [
                (
                    "POST",
                    f"{c}/context/thread",
                    {"json": {**_ref_body(prior, "E3"), "snapshot_id": snapshot_id}},
                )
            ],
            [
                (
                    "POST",
                    f"{c}/context/thread",
                    {"json": {**_ref_body(prior, "E1"), "snapshot_id": snapshot_id}},
                )
            ],
        ),
        ("GET", "/v1/cases/{case_id}/context/contacts"): (
            [("GET", f"{c}/context/contacts?file_id=E3", snap)],
            [("GET", f"{c}/context/contacts", snap)],
        ),
        # FF08 mail and containers: not session-safe (refused while a session is active).
        ("GET", "/v1/cases/{case_id}/mail/containers"): (
            [("GET", f"{c}/mail/containers?file_id=E3", snap)],
            [],
        ),
        ("GET", "/v1/cases/{case_id}/mail/exhibits/{file_id}"): (
            [("GET", f"{c}/mail/exhibits/E3", snap)],
            [],
        ),
        ("POST", "/v1/cases/{case_id}/mail/html"): (
            [("POST", f"{c}/mail/html", {"json": _mail_body(0)})],
            [],
        ),
        ("POST", "/v1/cases/{case_id}/mail/bytes"): (
            [("POST", f"{c}/mail/bytes", {"json": _mail_body(None)})],
            [],
        ),
        ("POST", "/v1/cases/{case_id}/locations"): (
            [
                ("POST", f"{c}/locations", {"json": {"file_ids": ["E7"]}}),
                ("POST", f"{c}/locations", {"json": {"file_ids": ["E8"]}}),
            ],
            [("POST", f"{c}/locations", {"json": {}})],
        ),
        ("POST", "/v1/cases/{case_id}/exhibits/{file_id}/parser-compare"): (
            [("POST", f"{c}/exhibits/{f}/parser-compare", {"json": {}}) for f in ("E9", "E10")],
            [("POST", f"{c}/exhibits/E1/parser-compare", {"json": {}})],
        ),
        # The session's own routes: answered (they show released material only).
        ("POST", "/v1/cases/{case_id}/review-sessions"): (
            [("POST", f"{c}/review-sessions", {"json": {"stages": STAGES}})],
            [],
        ),
        ("GET", "/v1/cases/{case_id}/review-sessions"): (
            [],
            [("GET", f"{c}/review-sessions", snap)],
        ),
        ("GET", "/v1/cases/{case_id}/review-sessions/{session_id}"): ([], []),
        ("POST", "/v1/cases/{case_id}/review-sessions/{session_id}/decisions"): ([], []),
        ("POST", "/v1/cases/{case_id}/review-sessions/{session_id}/end"): ([], []),
    }


ANSWERED = {
    "/v1/cases/{case_id}/specs/{spec_id}": 404,
    "/v1/cases/{case_id}/communications/edges/{edge_id}/records": 404,
    # Stage 0 releases message exhibits only: the route answers for what E1 is (no such
    # non-message exhibit) after the session checks.
    "/v1/cases/{case_id}/exhibits/{file_id}/parser-compare": 404,
}


def _case_routes(cc: TestClient) -> set[tuple[str, str]]:
    out: set[tuple[str, str]] = set()
    for path, ops in cc.app.openapi()["paths"].items():  # type: ignore[attr-defined]
        if path.startswith("/v1/cases/{case_id}"):
            out |= {(m.upper(), path) for m in ops}
    return out


def test_every_case_route_is_classified(cc: TestClient) -> None:
    """A route added later must be listed here with its probes: it is then tested below."""
    case_id, prior = _seed(cc)
    assert _case_routes(cc) == set(_probes(prior)), "classify the new case route for ER07"
    assert case_id


def test_withheld_material_is_refused_by_every_route(
    cc: TestClient, audit_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    case_id, prior = _seed(cc)
    session = _start(cc, case_id)
    withheld = [f for f in ALL if f not in ("E1", "E2")]
    secrets = _secrets(
        prior,
        withheld,
        [NOTES, DESCRIPTION, TAG, REVIEW_TAG, CASE_NAME, FILENAMES["E1"], FILENAMES["E2"]],
    )
    caplog.set_level(logging.INFO)
    snapshot_id = cc.get(f"/v1/cases/{case_id}/evidence/events?limit=1").json()["snapshot"][
        "snapshot_id"
    ]
    for route, (refused, answered) in _probes(prior, snapshot_id).items():
        for method, url, kw in refused:
            r = cc.request(method, url.replace(CID, case_id), **kw)
            safe = SESSION_GETS if route[0] == "GET" else SESSION_READS
            read = route[1] in safe or "review-sessions" in route[1]
            want = (403, "not_released") if read else (409, "review_session_active")
            assert (r.status_code, r.json()["code"]) == want, (route, url, r.text[:200])
            assert not _leaks(r.text, secrets, withheld), (route, url)
        for method, url, kw in answered:
            r = cc.request(method, url.replace(CID, case_id), **kw)
            assert r.status_code == ANSWERED.get(route[1], 200), (
                route,
                url,
                r.text[:200],
            )
            assert not _leaks(r.text, secrets, withheld), (route, url)
    # The session view answers the main routes from the released exhibits.
    case = cc.get(f"/v1/cases/{case_id}").json()
    assert [f["file_id"] for f in case["files"]] == ["E1", "E2"]
    assert case["notes"] == "" and case["description"] == "" and case["name"] != CASE_NAME
    assert all(f["filename"].startswith(f["file_id"]) for f in case["files"])
    assert all(not f["tags"] for f in case["files"])
    manifest = cc.get(f"/v1/cases/{case_id}/manifest").json()
    assert [x["source"]["file_id"] for x in manifest["exhibits"]] == ["E1", "E2"]
    rows = cc.get(f"/v1/cases/{case_id}/artifacts?limit=200").json()["rows"]
    assert rows and {r["ref"]["file_id"] for r in rows} == {"E1", "E2"}
    events = cc.get(f"/v1/cases/{case_id}/evidence/events?limit=200").json()["events"]
    assert events and {e["ref"]["file_id"] for e in events} == {"E1", "E2"}
    # ER04 matrices are exported from their own storage: refused as an export item.
    r = cc.post(
        f"/v1/cases/{case_id}/exports",
        json={"items": [{"kind": "hypotheses", "matrix_id": "a" * 32}]},
    )
    assert (r.status_code, r.json()["code"]) == (409, "review_session_active")
    # A search run made before the session (RP04) cannot be read through the session.
    assert prior.search_id
    for url in (f"/artifacts?search_id={prior.search_id}", f"/search/runs/{prior.search_id}"):
        r = cc.get(f"/v1/cases/{case_id}{url}")
        assert (r.status_code, r.json()["code"]) == (409, "review_session_active"), url
    export = cc.post(f"/v1/cases/{case_id}/exports", json={"items": [{"kind": "coverage"}]}).json()[
        "document"
    ]
    assert [s["file_id"] for s in export["snapshot"]["sources"]] == ["E1", "E2"]
    assert [s["file_id"] for s in export["sources"]] == ["E1", "E2"]
    listed = cc.get("/v1/cases").json()["cases"]
    assert [x["name"] for x in listed if x["case_id"] == case_id] != [CASE_NAME]
    assert CASE_NAME not in cc.get("/v1/cases").text
    # Message-view routes outside /v1/cases refuse a withheld case file.
    for path in ("/v1/account-sample", "/v1/removed-sample"):
        r = cc.post(
            path,
            files={"file": ("x.txt", b"[2026-01-01 10:00:00] a: hi there\n")},
            data={"case_id": case_id, "file_id": "E3", "speaker": "a"},
        )
        assert r.status_code == 404, (path, r.text)
    # The session's own view names only released exhibits and context.
    view = cc.get(f"/v1/cases/{case_id}/review-sessions").json()
    assert view["active"]["session_id"] == session["session_id"]
    assert view["active"]["stages"][1]["file_ids"] is None
    assert not _leaks(json.dumps(view), secrets, withheld)
    # No withheld value reached the logs or the audit trail.
    for text in (caplog.text, audit_path.read_text(encoding="utf-8")):
        assert prior.e3_text not in text and NOTES not in text and STATEMENT not in text


def test_release_is_audited_and_decisions_survive_reopening(
    app: Callable[[], TestClient], audit_path: Path
) -> None:
    cc = app()
    case_id, prior = _seed(cc)
    session = _start(cc, case_id)
    sid = session["session_id"]
    assert session["current_stage"] == 0 and session["status"] == "active"
    assert cc.get(f"/v1/cases/{case_id}/files/E3/content").status_code == 403

    after = _decide(cc, case_id, sid, 0, STATEMENT)
    assert after["current_stage"] == 1
    assert after["released_file_ids"] == ["E1", "E2", "E3", "E7"]
    assert after["released_context"] == ["case_notes"]
    # Stage 1 is readable now; stage 2 and the never-released exhibits are not.
    assert cc.get(f"/v1/cases/{case_id}/files/E3/content").status_code == 200
    assert cc.get(f"/v1/cases/{case_id}").json()["notes"] == NOTES
    assert cc.get(f"/v1/cases/{case_id}/artifacts?file_id=E8").status_code == 403
    assert cc.get(f"/v1/cases/{case_id}/evidence/events?file_id=E4").status_code == 403
    # A repeated click on the old stage does not release stage 2.
    stale = cc.post(
        f"/v1/cases/{case_id}/review-sessions/{sid}/decisions",
        json={"stage_index": 0, "statement": "again"},
    )
    assert stale.status_code == 409 and stale.json()["code"] == "stage_conflict"

    hist = cc.get(f"/v1/cases/{case_id}/history").json()["events"]
    kinds = [e["event"] for e in hist if e["event"].startswith("review_")]
    assert kinds == [
        "review_session_started",
        "review_stage_released",
        "review_decision_recorded",
        "review_stage_released",
    ]
    released = [e for e in hist if e["event"] == "review_stage_released"]
    assert released[1]["stage_index"] == 1
    assert released[1]["released_file_ids"] == ["E3", "E7"]
    assert released[1]["released_context"] == ["case_notes"]
    recorded = next(e for e in hist if e["event"] == "review_decision_recorded")
    assert recorded["statement_length"] == len(STATEMENT)
    # History in the session lists no event about a withheld exhibit.
    assert not {e.get("file_id") for e in hist} & {"E4", "E5", "E6", "E8", "E9", "E10"}

    # Reopen: a fresh app over the same store and trail.
    cc = app()
    got = cc.get(f"/v1/cases/{case_id}/review-sessions/{sid}").json()
    assert got["current_stage"] == 1 and got["status"] == "active"
    (d,) = got["decisions"]
    assert d["statement"] == STATEMENT and d["stage_index"] == 0
    assert d["statement_sha256"] == hashlib.sha256(STATEMENT.encode()).hexdigest()
    access = d["access"]
    assert [s["file_id"] for s in access["snapshot"]["sources"]] == ["E1", "E2"]
    assert [s["file_sha256"] for s in access["snapshot"]["sources"]] == [
        prior.sha["E1"],
        prior.sha["E2"],
    ]
    assert access["context"] == [] and access["n_withheld_exhibits"] == 8
    assert d["access_sha256"] == recorded["access_sha256"]
    trail = [json.loads(x) for x in audit_path.read_text(encoding="utf-8").splitlines()]
    decided = next(e for e in trail if e["event"] == "review_decision_recorded")
    assert decided["statement_sha256"] == d["statement_sha256"]
    assert decided["snapshot_id"] == access["snapshot"]["snapshot_id"]

    # Stage 2, then completion: the case is whole again and every decision is kept.
    _decide(cc, case_id, sid, 1, "Stage 1 decision (synthetic).")
    assert cc.get(f"/v1/cases/{case_id}/artifacts?file_id=E8").status_code == 200
    assert cc.get(f"/v1/cases/{case_id}/evidence/events?file_id=E4").status_code == 403
    done = _decide(cc, case_id, sid, 2, "Final decision (synthetic).")
    assert done["status"] == "completed" and len(done["decisions"]) == 3
    assert [x["access"]["context"] for x in done["decisions"]] == [
        [],
        ["case_notes"],
        ["case_description", "case_notes", "exhibit_filenames", "exhibit_tags"],
    ]
    assert cc.get(f"/v1/cases/{case_id}/evidence/events?file_id=E4").status_code == 200
    assert cc.get(f"/v1/cases/{case_id}").json()["name"] == CASE_NAME
    kinds = [e["event"] for e in cc.get(f"/v1/cases/{case_id}/history").json()["events"]]
    assert kinds[-1] == "review_session_ended"
    assert cc.patch(f"/v1/cases/{case_id}", json={"description": "x"}).status_code == 200
    reopened = app().get(f"/v1/cases/{case_id}/review-sessions").json()
    assert reopened["active"] is None
    assert [len(s["decisions"]) for s in reopened["sessions"]] == [3]
    assert reopened["sessions"][0]["stages"][2]["file_ids"] == ["E8"]


def test_end_early_keeps_decisions_and_lifts_the_view(cc: TestClient) -> None:
    case_id, _ = _seed(cc)
    sid = _start(cc, case_id)["session_id"]
    _decide(cc, case_id, sid, 0, STATEMENT)
    r = cc.post(f"/v1/cases/{case_id}/review-sessions/{sid}/end")
    assert r.status_code == 200 and r.json()["status"] == "ended_early"
    assert r.json()["decisions"][0]["statement"] == STATEMENT
    assert cc.get(f"/v1/cases/{case_id}/evidence/events?file_id=E4").status_code == 200
    again = cc.post(f"/v1/cases/{case_id}/review-sessions/{sid}/end")
    assert again.status_code == 409 and again.json()["code"] == "review_session_ended"
    ended = [
        e
        for e in cc.get(f"/v1/cases/{case_id}/history").json()["events"]
        if e["event"] == "review_session_ended"
    ]
    assert ended[-1]["end_reason"] == "ended_early" and ended[-1]["stage_index"] == 1


@pytest.mark.parametrize(
    ("stages", "status", "code"),
    [
        ([{"label": "a", "file_ids": ["E1"]}], 400, "malformed_request"),
        ([{"label": "a", "file_ids": ["E1"]}, {"label": "b"}], 400, "malformed_request"),
        (
            [{"label": "a", "file_ids": ["E1"]}, {"label": "b", "file_ids": ["E1"]}],
            422,
            "invalid_review_plan",
        ),
        (
            [{"label": "a", "context": ["case_notes"]}, {"label": "b", "file_ids": ["E1"]}],
            422,
            "invalid_review_plan",
        ),
        (
            [{"label": "a", "file_ids": ["E1"]}, {"label": "b", "file_ids": ["E99"]}],
            422,
            "unknown_exhibit",
        ),
    ],
)
def test_plan_is_checked(
    cc: TestClient, stages: list[dict[str, Any]], status: int, code: str
) -> None:
    case_id: str = SEED.seed_case(cc)
    r = cc.post(f"/v1/cases/{case_id}/review-sessions", json={"stages": stages})
    assert r.status_code == status and r.json()["code"] == code, r.text
    assert "E99" not in r.text
    assert cc.get(f"/v1/cases/{case_id}/review-sessions").json()["sessions"] == []


def test_one_active_session_and_empty_decision(cc: TestClient) -> None:
    case_id: str = SEED.seed_case(cc)
    two = [{"label": "a", "file_ids": ["E1"]}, {"label": "b", "file_ids": ["E2"]}]
    sid = _start(cc, case_id, two)["session_id"]
    other = [{"label": "a", "file_ids": ["E1"]}, {"label": "c", "context": ["case_notes"]}]
    r = cc.post(f"/v1/cases/{case_id}/review-sessions", json={"stages": other})
    assert r.status_code == 409 and r.json()["code"] == "review_session_active"
    blank = cc.post(
        f"/v1/cases/{case_id}/review-sessions/{sid}/decisions",
        json={"stage_index": 0, "statement": "   "},
    )
    assert blank.status_code == 422 and blank.json()["code"] == "statement_empty"
    assert cc.get(f"/v1/cases/{case_id}/review-sessions/{'0' * 32}").status_code == 404


def test_audit_failure_releases_nothing(cc: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    case_id: str = SEED.seed_case(cc)
    two = [{"label": "a", "file_ids": ["E1"]}, {"label": "b", "file_ids": ["E2"]}]
    sid = _start(cc, case_id, two)["session_id"]
    store = cc.app.state.cases  # type: ignore[attr-defined]

    def fail(*_a: Any, **_k: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(store, "record", fail)
    r = cc.post(
        f"/v1/cases/{case_id}/review-sessions/{sid}/decisions",
        json={"stage_index": 0, "statement": STATEMENT},
    )
    assert r.status_code == 500
    monkeypatch.undo()
    got = cc.get(f"/v1/cases/{case_id}/review-sessions/{sid}").json()
    assert got["current_stage"] == 0 and got["decisions"] == []
    assert cc.get(f"/v1/cases/{case_id}/evidence/events?file_id=E2").status_code == 403
