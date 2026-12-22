"""Originals first outside the review pane (redesign brief item 12; synthetic only).

`GET .../investigations/{job}/lead-summaries` lists a job's leads without any interpretation,
and `POST .../investigations/{job}/leads/{lead}/review` queues the stored draft by id, so the
browser never holds a draft's prose. Neither a lead list, a queue answer, a review read before
the reveal nor any audit entry may carry the claim, the uncertainty, the alternative, the
discriminator or a v2 draft's observed detail. The deprecated routes keep working for a
release. The `cc` fixture fails the test if message text reaches a response, the trail or logs.
"""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from . import test_lead_draft_v2 as v2
from .test_lead_draft_v2 import _job_leads, _secrets, _url

cc = v2.cc
case_id = v2.case_id

PROSE = ("scoped_claim", "uncertainty", "alternative_explanation", "discriminator")
KEYS = ('"scoped_claim"', '"observations"', '"observed"', '"claim"', '"interpretation":{')


def _hidden(lead: dict[str, Any]) -> list[str]:
    return [lead[k] for k in PROSE] + _secrets(lead)


def _assert_hidden(body: str, leads: list[dict[str, Any]]) -> None:
    for lead in leads:
        for s in _hidden(lead):
            assert s not in body, "interpretation before the reveal"
    for k in KEYS:
        assert k not in body.replace(" ", ""), k


def _summaries(cc: TestClient, case_id: str, job_id: str) -> dict[str, Any]:
    r = cc.get(f"/v1/cases/{case_id}/investigations/{job_id}/lead-summaries")
    assert r.status_code == 200, r.text
    _assert_hidden(r.text, [])
    out: dict[str, Any] = r.json()
    return out


def test_lists_and_trail_carry_no_interpretation_before_the_reveal(
    cc: TestClient,
    case_id: str,
) -> None:
    job_id, leads = _job_leads(cc, case_id)  # the deprecated read: the test's own reference
    assert leads

    got = _summaries(cc, case_id, job_id)
    _assert_hidden(
        cc.get(f"/v1/cases/{case_id}/investigations/{job_id}/lead-summaries").text, leads
    )
    assert got["current"] is True
    by_id = {x["lead_id"]: x for x in got["leads"]}
    assert set(by_id) == {x["lead_id"] for x in leads}
    for lead in leads:
        s = by_id[lead["lead_id"]]
        assert set(s) == {
            "lead_id",
            "job_id",
            "schema_version",
            "status",
            "verification",
            "claim_kind",
            "n_cited",
            "review_id",
            "review_state",
            "review_round",
        }
        assert s["status"] == lead["status"] and s["verification"] == "Draft, not verified"
        assert s["claim_kind"] == lead["claim"]["kind"]
        refs = {
            str(sorted(r.items()))
            for k in ("observed_facts", "supporting_refs", "contrary_refs")
            for r in lead[k]
        }
        assert s["n_cited"] == len(refs)
        assert s["review_id"] is None and s["review_state"] is None

    # Queue by id: the server copies the stored draft; nothing is posted back.
    lead = leads[0]
    url = f"/v1/cases/{case_id}/investigations/{job_id}/leads/{lead['lead_id']}/review"
    r = cc.post(url)
    assert r.status_code == 201, r.text
    _assert_hidden(r.text, leads)
    rv = r.json()
    rid = rv["review_id"]
    assert rv["lead_id"] == lead["lead_id"] and rv["interpretation"] is None
    again = cc.post(url)
    assert again.status_code == 200 and again.json()["review_id"] == rid
    # The deprecated route still works and finds the same review (same draft digest).
    old = cc.post(f"/v1/cases/{case_id}/lead-reviews", json={"draft": lead})
    assert old.status_code == 200 and old.json()["review_id"] == rid
    assert old.json()["draft_digest"] == rv["draft_digest"]

    s = {x["lead_id"]: x for x in _summaries(cc, case_id, job_id)["leads"]}[lead["lead_id"]]
    assert (s["review_id"], s["review_state"], s["review_round"]) == (rid, "not_started", 1)

    # Started, some originals opened: still nothing in any list, read or the trail.
    assert cc.post(_url(case_id, rid, "start"), json={"round": 1}).status_code == 200
    for o in rv["originals"][:-1]:
        v = cc.post(f"/v1/cases/{case_id}/artifacts/view", json={"ref": o["ref"]})
        assert v.status_code == 200, v.text
    s = {x["lead_id"]: x for x in _summaries(cc, case_id, job_id)["leads"]}[lead["lead_id"]]
    assert s["review_state"] == "opening_originals"
    for body in (
        cc.get(f"/v1/cases/{case_id}/investigations/{job_id}/lead-summaries").text,
        cc.get(f"/v1/cases/{case_id}/lead-reviews").text,
        cc.get(_url(case_id, rid)).text,
        cc.get(f"/v1/cases/{case_id}/investigations").text,
        cc.get(f"/v1/cases/{case_id}/investigations/{job_id}").text,
    ):
        _assert_hidden(body, leads)
    history = cc.get(f"/v1/cases/{case_id}/history").text
    _assert_hidden(history, leads)
    assert '"lead_review_queued"' in history

    # After the reveal the review carries the prose; the list and the trail still do not.
    last = rv["originals"][-1]["ref"]
    assert cc.post(f"/v1/cases/{case_id}/artifacts/view", json={"ref": last}).status_code == 200
    shown = cc.post(_url(case_id, rid, "reveal"), json={"round": 1})
    assert shown.status_code == 200 and shown.json()["interpretation"]["scoped_claim"]
    s = {x["lead_id"]: x for x in _summaries(cc, case_id, job_id)["leads"]}[lead["lead_id"]]
    assert s["review_state"] == "interpretation_shown"
    _assert_hidden(cc.get(f"/v1/cases/{case_id}/history").text, leads)


def test_queue_by_id_refuses_unknown_and_stale_leads(
    cc: TestClient,
    case_id: str,
) -> None:
    job_id, leads = _job_leads(cc, case_id)
    base = f"/v1/cases/{case_id}/investigations/{job_id}/leads"
    assert cc.post(f"{base}/L99/review").status_code == 404
    assert cc.post(f"{base}/bad/review").status_code in (400, 422)
    other = "0" * 32
    assert cc.post(f"/v1/cases/{case_id}/investigations/{other}/leads/L1/review").status_code == 404
    assert cc.get(f"/v1/cases/{case_id}/investigations/{other}/lead-summaries").status_code == 404

    m = cc.get(f"/v1/cases/{case_id}/manifest").json()
    assert (
        cc.delete(f"/v1/cases/{case_id}/files/{m['exhibits'][-1]['source']['file_id']}").status_code
        == 204
    )
    r = cc.post(f"{base}/{leads[0]['lead_id']}/review")
    assert r.status_code == 409 and r.json()["code"] == "lead_snapshot_stale"
    assert _summaries(cc, case_id, job_id)["current"] is False


def test_the_cached_draft_read_keeps_the_originals_first_gate(
    cc: TestClient,
    case_id: str,
) -> None:
    """`GET .../investigations/{job}/leads` (the stored drafts) withholds every lead's prose
    until its own review revealed it in the current round, and again once it is reopened."""
    job_id, leads = _job_leads(cc, case_id)
    base = f"/v1/cases/{case_id}/investigations/{job_id}"
    ids = [x["lead_id"] for x in leads]
    r = cc.get(f"{base}/leads")
    assert r.status_code == 200 and r.json()["leads"] == []
    assert r.json()["withheld_lead_ids"] == ids
    _assert_hidden(r.text, leads)
    rv = cc.post(f"{base}/leads/{ids[0]}/review").json()
    rid = rv["review_id"]
    assert cc.post(_url(case_id, rid, "start"), json={"round": 1}).status_code == 200
    for o in rv["originals"]:
        v = cc.post(f"/v1/cases/{case_id}/artifacts/view", json={"ref": o["ref"]})
        assert v.status_code == 200, v.text
    _assert_hidden(cc.get(f"{base}/leads").text, leads)  # opened, not yet revealed
    assert cc.post(_url(case_id, rid, "reveal"), json={"round": 1}).status_code == 200
    got = cc.get(f"{base}/leads").json()
    assert [x["lead_id"] for x in got["leads"]] == [ids[0]]
    assert got["leads"][0]["scoped_claim"] == leads[0]["scoped_claim"]
    assert got["withheld_lead_ids"] == ids[1:]
    # A changed case reopens the review: the cached prose is withheld again.
    m = cc.get(f"/v1/cases/{case_id}/manifest").json()
    last = m["exhibits"][-1]["source"]["file_id"]
    assert cc.delete(f"/v1/cases/{case_id}/files/{last}").status_code == 204
    again = cc.get(f"{base}/leads").json()
    assert again["leads"] == [] and again["withheld_lead_ids"] == ids
