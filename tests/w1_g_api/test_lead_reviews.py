"""AI-3: original-first verification of agent-drafted leads.

The case is the Harbour Dispatch demo plus the mixed exhibits (`seed_demo_case.py --mixed`);
the leads are the synthetic `lead_drafts/leads.json` fixture in AI-1's `LeadDraft` shape. L1 is
independently supported (E8 record 2, E7 image, contrary E1 message 0); L2 cites E10 messages
that resolve but do not support its claim.

Covered: the interpretation is not in any response until every cited original was opened in
the round (and the reveal recorded), views before the round do not count, a decision needs
the reveal, promotion needs the reviewer's verified decision, every state is audited without
text, and a changed exhibit or snapshot reopens the review.
"""

from __future__ import annotations

import copy
import importlib.util
import json
import logging
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from fastapi.testclient import TestClient
from ryuzaki_api.audit import AuditLog
from ryuzaki_api.settings import Settings

from .conftest import FakeClock

ROOT = Path(__file__).resolve().parents[2]
FIXTURE: dict[str, Any] = json.loads(
    (ROOT / "tests" / "fixtures" / "synthetic_only" / "lead_drafts" / "leads.json").read_text(
        encoding="utf-8"
    )
)
TEXT_FIELDS = ("scoped_claim", "uncertainty", "alternative_explanation", "discriminator")
JOB = "ab" * 16


def _script(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


SEED = _script("seed_demo_case")


@pytest.fixture
def app(
    make_client: Callable[..., TestClient], tmp_path: Path, clock: FakeClock
) -> Callable[[], TestClient]:
    def factory() -> TestClient:
        return make_client(
            settings=Settings(cases_dir=tmp_path / "store"),
            audit=AuditLog(clock, tmp_path / "audit.jsonl"),
        )

    return factory


@pytest.fixture
def cc(app: Callable[[], TestClient]) -> TestClient:
    return app()


@pytest.fixture
def case_id(cc: TestClient) -> str:
    cid: str = SEED.seed_case(cc)
    SEED.seed_mixed(cc, cid)
    return cid


def draft(c: TestClient, case_id: str, lead_id: str = "L1") -> dict[str, Any]:
    """The fixture lead with every ref filled in from the case manifest."""
    m = c.get(f"/v1/cases/{case_id}/manifest").json()
    src = {x["source"]["file_id"]: x["source"] for x in m["exhibits"]}
    lead = copy.deepcopy(next(x for x in FIXTURE["leads"] if x["lead_id"] == lead_id))
    for key in ("observed_facts", "supporting_refs", "contrary_refs"):
        lead[key] = [
            {
                "case_id": case_id,
                "file_id": r["file_id"],
                "file_sha256": src[r["file_id"]]["file_sha256"],
                "parse_revision": src[r["file_id"]]["parse_revision"],
                "locator": r["locator"],
            }
            for r in lead[key]
        ]
    return {
        **lead,
        "job_id": JOB,
        "case_id": case_id,
        "snapshot_id": m["snapshot"]["snapshot_id"],
    }


def queue(c: TestClient, case_id: str, lead_id: str = "L1") -> dict[str, Any]:
    r = c.post(f"/v1/cases/{case_id}/lead-reviews", json={"draft": draft(c, case_id, lead_id)})
    assert r.status_code == 201, r.text
    out: dict[str, Any] = r.json()
    return out


def url(case_id: str, rid: str, action: str = "") -> str:
    return f"/v1/cases/{case_id}/lead-reviews/{rid}" + (f"/{action}" if action else "")


def open_original(c: TestClient, case_id: str, ref: dict[str, Any]) -> None:
    """Open one original the way the artifact detail does (its audited view)."""
    if ref["locator"]["kind"] == "image":
        r = c.post(f"/v1/cases/{case_id}/artifacts/content", json={"ref": ref})
    elif ref["locator"]["kind"] == "record":
        # The detail sends the artifact table's ref (with the reader's line and native ids).
        rows = c.get(f"/v1/cases/{case_id}/artifacts?kind=record&limit=200").json()["rows"]
        row = next(
            x
            for x in rows
            if x["ref"]["file_id"] == ref["file_id"]
            and x["ref"]["locator"]["record_index"] == ref["locator"]["record_index"]
        )
        assert row["ref"] != ref
        r = c.post(f"/v1/cases/{case_id}/artifacts/view", json={"ref": row["ref"]})
    else:
        r = c.post(f"/v1/cases/{case_id}/artifacts/view", json={"ref": ref})
    assert r.status_code == 200, r.text


def open_all(c: TestClient, case_id: str, review: dict[str, Any]) -> None:
    for o in review["originals"]:
        open_original(c, case_id, o["ref"])


def history(c: TestClient, case_id: str) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = c.get(f"/v1/cases/{case_id}/history").json()["events"]
    return events


def assert_no_interpretation(body: str, lead_id: str = "L1") -> None:
    lead = next(x for x in FIXTURE["leads"] if x["lead_id"] == lead_id)
    for k in TEXT_FIELDS:
        assert lead[k] not in body
    for role in ("observed_fact", "supporting", "contrary"):
        assert f'"{role}"' not in body


def verify_lead(c: TestClient, case_id: str, rid: str, rnd: int = 1) -> dict[str, Any]:
    r = c.post(
        url(case_id, rid, "decision"),
        json={"round": rnd, "decision": "verified", "rationale": "Both originals show it."},
    )
    assert r.status_code == 200, r.text
    out: dict[str, Any] = r.json()
    return out


# -- original first ---------------------------------------------------------------------------


def test_interpretation_hidden_until_every_original_is_opened(cc: TestClient, case_id: str) -> None:
    rv = queue(cc, case_id)
    rid = rv["review_id"]
    assert rv["state"] == "not_started" and rv["interpretation"] is None
    assert rv["question"] == FIXTURE["leads"][0]["question"]
    # The originals are listed in exhibit order, without roles.
    assert [o["ref"]["file_id"] for o in rv["originals"]] == ["E1", "E7", "E8"]
    assert_no_interpretation(cc.get(f"/v1/cases/{case_id}/lead-reviews").text)

    # Not started: refused. Views made before the round began don't count.
    open_all(cc, case_id, rv)
    r = cc.post(url(case_id, rid, "reveal"), json={"round": 1})
    assert r.status_code == 409 and r.json()["code"] == "lead_review_not_started"
    r = cc.post(url(case_id, rid, "start"), json={"round": 1})
    assert r.status_code == 200 and r.json()["state"] == "opening_originals"
    assert r.json()["n_opened"] == 0

    # Opening two of three keeps it hidden, in every read.
    for o in rv["originals"][:2]:
        open_original(cc, case_id, o["ref"])
    r = cc.post(url(case_id, rid, "reveal"), json={"round": 1})
    assert r.status_code == 409 and r.json()["code"] == "originals_not_opened"
    assert_no_interpretation(r.text)
    one = cc.get(url(case_id, rid))
    assert one.json()["n_opened"] == 2
    assert_no_interpretation(one.text)
    assert_no_interpretation(cc.get(f"/v1/cases/{case_id}/lead-reviews").text)
    # A decision is refused before the reveal.
    r = cc.post(
        url(case_id, rid, "decision"),
        json={"round": 1, "decision": "verified", "rationale": "x"},
    )
    assert r.status_code == 409 and r.json()["code"] == "interpretation_not_shown"

    # The last original opens the gate.
    open_original(cc, case_id, rv["originals"][2]["ref"])
    r = cc.post(url(case_id, rid, "reveal"), json={"round": 1})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["state"] == "interpretation_shown"
    lead = FIXTURE["leads"][0]
    assert out["interpretation"]["scoped_claim"] == lead["scoped_claim"]
    roles = {c["role"] for c in out["interpretation"]["citations"]}
    assert roles == {"observed_fact", "supporting", "contrary"}
    # The reveal is in the trail after the three views.
    ev = [e["event"] for e in history(cc, case_id)]
    start = max(i for i, e in enumerate(ev) if e == "lead_review_started")
    assert ev[start + 1 : start + 5] == ["content_viewed"] * 3 + ["lead_interpretation_revealed"]


def test_a_view_of_another_row_or_revision_does_not_open(cc: TestClient, case_id: str) -> None:
    rv = queue(cc, case_id, "L2")
    rid = rv["review_id"]
    cc.post(url(case_id, rid, "start"), json={"round": 1})
    ref = rv["originals"][0]["ref"]
    other = {**ref, "locator": {"kind": "message", "row_index": 5}}
    open_original(cc, case_id, other)
    assert cc.get(url(case_id, rid)).json()["n_opened"] == 0


def test_rejection_of_a_resolving_citation_and_promotion_only_by_reviewer(
    cc: TestClient, case_id: str
) -> None:
    l1 = queue(cc, case_id, "L1")
    l2 = queue(cc, case_id, "L2")
    # L2: every citation resolves, the reviewer reads them and rejects the claim.
    cc.post(url(case_id, l2["review_id"], "start"), json={"round": 1})
    open_all(cc, case_id, l2)
    assert all(o["status"] == "ok" for o in l2["originals"])
    cc.post(url(case_id, l2["review_id"], "reveal"), json={"round": 1})
    r = cc.post(
        url(case_id, l2["review_id"], "decision"),
        json={
            "round": 1,
            "decision": "rejected",
            "rationale": "The cited messages say nothing of it.",
        },
    )
    assert r.status_code == 200 and r.json()["state"] == "rejected"
    r = cc.post(url(case_id, l2["review_id"], "promote"), json={"round": 1})
    assert r.status_code == 409 and r.json()["code"] == "lead_not_verified"

    # L1: promotion is refused until the reviewer verified it, then is explicit.
    rid = l1["review_id"]
    r = cc.post(url(case_id, rid, "promote"), json={"round": 1})
    assert r.status_code == 409
    cc.post(url(case_id, rid, "start"), json={"round": 1})
    open_all(cc, case_id, l1)
    cc.post(url(case_id, rid, "reveal"), json={"round": 1})
    assert verify_lead(cc, case_id, rid)["state"] == "verified"
    assert cc.get(url(case_id, rid)).json()["promoted_at"] is None
    r = cc.post(url(case_id, rid, "promote"), json={"round": 1})
    assert r.status_code == 200 and r.json()["state"] == "promoted"
    assert r.json()["promoted_at"] is not None

    names = [e["event"] for e in history(cc, case_id)]
    for name in (
        "lead_review_queued",
        "lead_review_started",
        "lead_interpretation_revealed",
        "lead_review_decided",
        "lead_promoted",
    ):
        assert name in names
    decided = [e for e in history(cc, case_id) if e["event"] == "lead_review_decided"]
    assert {e["lead_decision"] for e in decided} == {"rejected", "verified"}
    assert all(e["rationale_length"] > 0 for e in decided)


def test_a_draft_cannot_carry_review_state(cc: TestClient, case_id: str) -> None:
    d = draft(cc, case_id)
    for extra in ({"status": "verified"}, {"promoted": True}):
        r = cc.post(f"/v1/cases/{case_id}/lead-reviews", json={"draft": {**d, **extra}})
        assert r.status_code == 400
    r = cc.post(f"/v1/cases/{case_id}/lead-reviews", json={"draft": d, "state": "verified"})
    assert r.status_code == 400


# -- invalidation -----------------------------------------------------------------------------


def test_changed_exhibit_reopens_the_review(cc: TestClient, case_id: str) -> None:
    l1 = queue(cc, case_id, "L1")
    l2 = queue(cc, case_id, "L2")
    for rv in (l1, l2):
        cc.post(url(case_id, rv["review_id"], "start"), json={"round": 1})
        open_all(cc, case_id, rv)
        cc.post(url(case_id, rv["review_id"], "reveal"), json={"round": 1})
        verify_lead(cc, case_id, rv["review_id"])
    cc.post(url(case_id, l1["review_id"], "promote"), json={"round": 1})

    # E10 (cited by L2 only) leaves the case: the snapshot changes.
    assert cc.delete(f"/v1/cases/{case_id}/files/E10").status_code == 204
    body = cc.get(f"/v1/cases/{case_id}/lead-reviews").json()
    by = {r["lead_id"]: r for r in body["reviews"]}
    for lead in ("L1", "L2"):
        assert by[lead]["round"] == 2 and by[lead]["state"] == "reopened"
        assert by[lead]["interpretation"] is None
        assert by[lead]["promoted_at"] is None
        assert by[lead]["snapshot_id"] == body["snapshot_id"]
    l2_inv = by["L2"]["invalidations"][-1]
    assert l2_inv["reason"] == "cited_artifact_changed"
    assert sorted(l2_inv["changed_artifact_ids"]) == sorted(
        o["artifact_id"] for o in l2["originals"]
    )
    assert by["L1"]["invalidations"][-1] == {
        **by["L1"]["invalidations"][-1],
        "reason": "snapshot_changed",
        "changed_artifact_ids": [],
    }
    # Decisions are kept, append-only, with the round they were made in.
    assert [d["round"] for d in by["L1"]["decisions"]] == [1]
    assert_no_interpretation(json.dumps(body))
    assert_no_interpretation(json.dumps(body), "L2")
    # One reopening each, recorded once (a second read changes nothing).
    cc.get(f"/v1/cases/{case_id}/lead-reviews")
    inv = [e for e in history(cc, case_id) if e["event"] == "lead_review_invalidated"]
    assert len(inv) == 2

    # An old-round action is refused.
    r = cc.post(url(case_id, l1["review_id"], "promote"), json={"round": 1})
    assert r.status_code == 409 and r.json()["code"] == "lead_round_conflict"
    # L2's originals can't be opened now: it can't be verified, only rejected or unresolved.
    rid2 = l2["review_id"]
    r = cc.post(
        url(case_id, rid2, "decision"),
        json={"round": 2, "decision": "verified", "rationale": "x"},
    )
    assert r.status_code == 409 and r.json()["code"] == "originals_unavailable"
    r = cc.post(
        url(case_id, rid2, "decision"),
        json={"round": 2, "decision": "unresolved", "rationale": "Exhibit removed."},
    )
    assert r.status_code == 200 and r.json()["decisions"][-1]["opened_originals"] is False
    # L1 is verified again only after its originals are opened again in round 2.
    rid1 = l1["review_id"]
    cc.post(url(case_id, rid1, "start"), json={"round": 2})
    r = cc.post(url(case_id, rid1, "reveal"), json={"round": 2})
    assert r.status_code == 409 and r.json()["code"] == "originals_not_opened"
    open_all(cc, case_id, l1)
    assert cc.post(url(case_id, rid1, "reveal"), json={"round": 2}).status_code == 200
    assert verify_lead(cc, case_id, rid1, 2)["state"] == "verified"


def test_changed_draft_reopens_and_stale_draft_is_refused(cc: TestClient, case_id: str) -> None:
    rv = queue(cc, case_id)
    d = draft(cc, case_id)
    r = cc.post(f"/v1/cases/{case_id}/lead-reviews", json={"draft": d})
    assert r.status_code == 200 and r.json()["round"] == 1  # same draft: unchanged
    d2 = {**d, "uncertainty": "Changed by a rerun."}
    r = cc.post(f"/v1/cases/{case_id}/lead-reviews", json={"draft": d2})
    assert r.status_code == 200 and r.json()["review_id"] == rv["review_id"]
    assert r.json()["round"] == 2
    assert r.json()["invalidations"][-1]["reason"] == "draft_changed"

    stale = {**d, "lead_id": "L3", "snapshot_id": "0" * 32}
    r = cc.post(f"/v1/cases/{case_id}/lead-reviews", json={"draft": stale})
    assert r.status_code == 409 and r.json()["code"] == "lead_snapshot_stale"
    whole = {
        **d,
        "lead_id": "L4",
        "observed_facts": [{**d["observed_facts"][0], "locator": {"kind": "whole"}}],
    }
    r = cc.post(f"/v1/cases/{case_id}/lead-reviews", json={"draft": whole})
    assert r.status_code == 422 and r.json()["code"] == "citation_not_viewable"


# -- audit and text ---------------------------------------------------------------------------


def test_trail_and_logs_hold_no_text(
    cc: TestClient, case_id: str, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    rv = queue(cc, case_id)
    rid = rv["review_id"]
    cc.post(url(case_id, rid, "start"), json={"round": 1})
    open_all(cc, case_id, rv)
    cc.post(url(case_id, rid, "reveal"), json={"round": 1})
    rationale = "Reviewer rationale that must stay out of the trail."
    cc.post(
        url(case_id, rid, "decision"),
        json={"round": 1, "decision": "verified", "rationale": rationale},
    )
    trail = (tmp_path / "audit.jsonl").read_text(encoding="utf-8")
    lead = FIXTURE["leads"][0]
    for text in (rationale, lead["question"], *(lead[k] for k in TEXT_FIELDS)):
        assert text not in trail
        assert text not in caplog.text


def test_reopen_keeps_reviews(app: Callable[[], TestClient], case_id: str) -> None:
    c1 = app()
    rv = queue(c1, case_id)
    c1.post(url(case_id, rv["review_id"], "start"), json={"round": 1})
    open_all(c1, case_id, rv)
    c1.post(url(case_id, rv["review_id"], "reveal"), json={"round": 1})
    c2 = app()
    out = c2.get(url(case_id, rv["review_id"])).json()
    assert out["state"] == "interpretation_shown" and out["n_opened"] == 3
