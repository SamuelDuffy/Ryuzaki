"""LeadDraft v2 through the API (Harbour Dispatch demo, synthetic only).

The baseline emits `investigation-lead-v2` drafts (typed claim, per-citation observed detail,
creation offset); stored v1 drafts still load; a v2 draft sent to lead review (AI-3) keeps its
typed claim and observed detail hidden until the reveal, and a stale draft is refused.
The `cc` fixture (from test_investigations) fails the test if message text reaches a response,
the audit trail or the logs.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from ryuzaki_api.audit import AuditLog
from ryuzaki_api.settings import Settings
from ryuzaki_core.schemas.artifacts import ArtifactRef

from .conftest import FakeClock
from .test_investigations import TEXTS, _create, _leads, _load, _refs, _run, _term

VIEWS = ("/artifacts/view", "/artifacts/content")
"""The audited content views: the reviewer's own reading, which returns the original."""


@pytest.fixture
def cc(
    make_client: Callable[..., TestClient],
    tmp_path: Path,
    clock: FakeClock,
    caplog: pytest.LogCaptureFixture,
) -> Iterator[TestClient]:
    """As in test_investigations, except that the reviewer's content views are not checked."""
    c = make_client(
        settings=Settings(cases_dir=tmp_path / "store"),
        audit=AuditLog(clock, tmp_path / "audit.jsonl"),
    )
    seen: list[str] = []
    request = c.request

    def recording(method: str, url: Any, *args: Any, **kwargs: Any) -> Any:
        r = request(method, url, *args, **kwargs)
        if not str(url).endswith(VIEWS):
            seen.append(r.text)
        return r

    c.request = recording  # type: ignore[method-assign]
    caplog.set_level(logging.DEBUG)
    yield c
    blob = "\n".join(seen) + (tmp_path / "audit.jsonl").read_text(encoding="utf-8")
    assert not [t for t in TEXTS if t in blob], "message text in a payload or the audit trail"
    assert not [t for t in TEXTS if t in caplog.text], "message text in the logs"


@pytest.fixture
def case_id(cc: TestClient) -> str:
    return str(_load("seed_demo_case").seed_case(cc))


def _job_leads(cc: TestClient, case_id: str) -> tuple[str, list[dict[str, Any]]]:
    job = _create(cc, case_id, queries=[_term()])["job"]
    _run(cc, case_id, job["job_id"])
    return job["job_id"], _leads(cc, case_id, job["job_id"])


def test_baseline_emits_v2_drafts(cc: TestClient, case_id: str) -> None:
    _, leads = _job_leads(cc, case_id)
    lead = leads[0]
    assert lead["schema_version"] == "investigation-lead-v2"
    assert lead["created_offset_ms"] >= 0
    claim = lead["claim"]
    assert claim["kind"] == "term_match"
    assert claim["subjects"][0]["type"] == "query" and claim["subjects"][0]["index"] == 1
    assert {s["file_id"] for s in claim["subjects"][1:]} == {
        r["file_id"] for r in lead["supporting_refs"]
    }
    obs = {o["artifact_id"]: o for o in lead["observations"]}
    # Every matched artifact is observed as text, by hash and span: never the text.
    for ref in lead["observed_facts"]:
        o = obs[_aid(ref)]
        assert o["field"] == "text" and o["value"] is None
        assert set(o["span"]) == {"view_sha256", "start", "end"}
        assert o["span"]["end"] > o["span"]["start"]
    # A contrary record is observed by its time (or account), as a value.
    contrary_ids = {_aid(r) for r in lead["contrary_refs"]}
    assert contrary_ids and all(
        obs[a]["field"] in ("time_utc", "account") and obs[a]["span"] is None
        for a in contrary_ids
        if a in obs
    )
    assert set(obs) <= {_aid(r) for r in _refs(lead)}


def _aid(ref: dict[str, Any]) -> str:
    return ArtifactRef.model_validate(ref).artifact_id()


def test_v1_drafts_still_load(cc: TestClient, case_id: str, tmp_path: Path) -> None:
    job_id, leads = _job_leads(cc, case_id)
    path = tmp_path / "store" / case_id / "investigations.json"
    data = json.loads(path.read_text())
    v1 = {
        k: v for k, v in leads[0].items() if k not in ("claim", "observations", "created_offset_ms")
    }
    v1["schema_version"] = "investigation-v1"
    data["jobs"][-1]["leads"] = [v1]
    path.write_text(json.dumps(data))
    got = _leads(cc, case_id, job_id)
    assert got[0]["schema_version"] == "investigation-v1" and "claim" not in got[0]
    # A v1 draft can still be queued; its interpretation then has no typed detail.
    r = cc.post(f"/v1/cases/{case_id}/lead-reviews", json={"draft": got[0]})
    assert r.status_code == 201, r.text


def _url(case_id: str, rid: str, action: str = "") -> str:
    return f"/v1/cases/{case_id}/lead-reviews/{rid}" + (f"/{action}" if action else "")


def _secrets(lead: dict[str, Any]) -> list[str]:
    """Strings that only the typed interpretation carries (hashes, observed values)."""
    out = [lead["claim"]["subjects"][0]["sha256"]]
    for o in lead["observations"]:
        out.append(o["span"]["view_sha256"] if o["span"] else o["value"])
    return out


def test_observed_detail_hidden_until_reveal(cc: TestClient, case_id: str) -> None:
    _, leads = _job_leads(cc, case_id)
    lead = leads[0]
    r = cc.post(f"/v1/cases/{case_id}/lead-reviews", json={"draft": lead})
    assert r.status_code == 201, r.text
    rv = r.json()
    rid = rv["review_id"]
    hidden = _secrets(lead)

    def assert_hidden(body: str) -> None:
        for s in hidden:
            assert s not in body
        for k in ('"observed"', '"claim"', '"observations"', '"term_match"'):
            assert k not in body

    assert_hidden(r.text)
    assert cc.post(_url(case_id, rid, "start"), json={"round": 1}).status_code == 200
    for o in rv["originals"][:-1]:
        v = cc.post(f"/v1/cases/{case_id}/artifacts/view", json={"ref": o["ref"]})
        assert v.status_code == 200, v.text
    refused = cc.post(_url(case_id, rid, "reveal"), json={"round": 1})
    assert refused.status_code == 409 and refused.json()["code"] == "originals_not_opened"
    for body in (
        refused.text,
        cc.get(_url(case_id, rid)).text,
        cc.get(f"/v1/cases/{case_id}/lead-reviews").text,
    ):
        assert_hidden(body)

    last = rv["originals"][-1]["ref"]
    assert cc.post(f"/v1/cases/{case_id}/artifacts/view", json={"ref": last}).status_code == 200
    shown = cc.post(_url(case_id, rid, "reveal"), json={"round": 1})
    assert shown.status_code == 200, shown.text
    interp = shown.json()["interpretation"]
    assert interp["schema_version"] == "investigation-lead-v2"
    assert interp["claim"] == lead["claim"]
    by_id = {o["artifact_id"]: o for o in lead["observations"]}
    assert {c["artifact_id"]: c["observed"] for c in interp["citations"] if c["observed"]} == {
        c["artifact_id"]: by_id[c["artifact_id"]]
        for c in interp["citations"]
        if c["artifact_id"] in by_id
    }
    # The trail still carries no typed detail.
    hist = cc.get(f"/v1/cases/{case_id}/history").text
    for s in hidden:
        assert s not in hist


def test_stale_v2_draft_is_refused(cc: TestClient, case_id: str) -> None:
    _, leads = _job_leads(cc, case_id)
    m = cc.get(f"/v1/cases/{case_id}/manifest").json()
    other = m["exhibits"][-1]["source"]["file_id"]
    assert cc.delete(f"/v1/cases/{case_id}/files/{other}").status_code == 204
    r = cc.post(f"/v1/cases/{case_id}/lead-reviews", json={"draft": leads[0]})
    assert r.status_code == 409 and r.json()["code"] == "lead_snapshot_stale"


def test_offset_is_not_content(cc: TestClient, case_id: str) -> None:
    _, leads = _job_leads(cc, case_id)
    lead = leads[0]
    first = cc.post(f"/v1/cases/{case_id}/lead-reviews", json={"draft": lead}).json()
    again = cc.post(
        f"/v1/cases/{case_id}/lead-reviews",
        json={"draft": {**lead, "created_offset_ms": lead["created_offset_ms"] + 1}},
    )
    # Same content digest: the review is not reopened by a different timing.
    assert again.status_code == 200
    assert again.json()["round"] == first["round"] == 1
    assert again.json()["draft_digest"] == first["draft_digest"]
