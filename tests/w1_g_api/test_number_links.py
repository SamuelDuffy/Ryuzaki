"""Reviewed number-to-alias links (gap 11): propose with cited CDR rows, confirm, reject, revoke;
shared, recycled and same-label controls stay separate; exports invalidated by a revocation;
confirmed links and CDR numbers in "Seen in other cases" inside the pool only. Every number,
name and text here is synthetic (Ofcom drama range, tests/fixtures/synthetic_only/cdr_carrier).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from ryuzaki_api.audit import AuditLog
from ryuzaki_api.settings import Settings

from .conftest import FakeClock
from .test_correlation import _telegram

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic_only" / "cdr_carrier"
EXP: dict[str, Any] = json.loads((FIX / "expected.json").read_text())
SERVED = "+447700900101"
OTHER = "+447700900202"  # other party of profile-a rows 0, 2, 9
NOTE = "synthetic note naming nobody"


@pytest.fixture
def audit(clock: FakeClock) -> AuditLog:
    return AuditLog(clock)


@pytest.fixture
def cc(make_client: Callable[..., TestClient], tmp_path: Path, audit: AuditLog) -> TestClient:
    return make_client(settings=Settings(cases_dir=tmp_path / "store"), audit=audit)


def _case(c: TestClient, pool: str | None = None, chats: bool = True) -> str:
    r = c.post("/v1/cases", json={"name": "links"})
    assert r.status_code == 201, r.text
    cid: str = r.json()["case_id"]
    r = c.post(
        f"/v1/cases/{cid}/exhibits",
        files={"file": ("profile-a.csv", (FIX / "profile-a.csv").read_bytes(), "text/csv")},
        data={
            "file_id": "E1",
            "reader": "carrier_cdr_csv",
            "declaration": json.dumps(EXP["profiles"]["profile-a.csv"]),
        },
    )
    assert r.status_code == 201, r.text
    if chats:
        for fid, data in (
            ("E2", _telegram([("Sam Synth", "user1001"), ("Ann", "user3")])),
            ("E3", _telegram([("Sam Synth", "user9009")], chat=9)),
        ):
            r = c.post(
                f"/v1/cases/{cid}/files",
                files={"file": (f"{fid}.json", data, "application/octet-stream")},
                data={"file_id": fid},
            )
            assert r.status_code == 201, r.text
    if pool is not None:
        r = c.put(f"/v1/cases/{cid}/correlation-pool", json={"pool": pool})
        assert r.status_code == 200, r.text
    return cid


def _src(c: TestClient, cid: str, fid: str) -> dict[str, Any]:
    m = c.get(f"/v1/cases/{cid}/manifest").json()
    src: dict[str, Any] = next(e["source"] for e in m["exhibits"] if e["source"]["file_id"] == fid)
    return src


def _row(c: TestClient, cid: str, idx: int, fid: str = "E1") -> dict[str, Any]:
    s = _src(c, cid, fid)
    return {
        "case_id": cid,
        "file_id": fid,
        "file_sha256": s["file_sha256"],
        "parse_revision": s["parse_revision"],
        "locator": {"kind": "record", "record_index": idx},
    }


def _msg(c: TestClient, cid: str, fid: str, row: int) -> dict[str, Any]:
    s = _src(c, cid, fid)
    return {
        "case_id": cid,
        "file_id": fid,
        "file_sha256": s["file_sha256"],
        "parse_revision": s["parse_revision"],
        "locator": {"kind": "message", "row_index": row},
    }


def _propose(c: TestClient, cid: str, **over: Any) -> Any:
    body: dict[str, Any] = {
        "alias": {"file_id": "E2", "account": "Sam Synth"},
        "sources": [_row(c, cid, 0), _row(c, cid, 2)],
        "number": OTHER,
        "rationale": {"basis": "subscriber_record", "confidence": "moderate", "note": NOTE},
    }
    body.update(over)
    return c.post(f"/v1/cases/{cid}/number-links", json=body)


def _decide(c: TestClient, cid: str, link_id: str, **body: Any) -> Any:
    return c.post(f"/v1/cases/{cid}/number-links/{link_id}/decisions", json=body)


def _links(c: TestClient, cid: str) -> dict[str, Any]:
    r = c.get(f"/v1/cases/{cid}/number-links")
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    out: dict[str, Any] = r.json()
    return out


def _history(c: TestClient, cid: str) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = c.get(f"/v1/cases/{cid}/history").json()["events"]
    return events


def test_a_proposal_cites_rows_and_is_not_an_assertion(cc: TestClient) -> None:
    cid = _case(cc)
    r = _propose(cc, cid)
    assert r.status_code == 201, r.text
    k = r.json()
    assert k["status"] == "proposed" and k["assertion"] is False
    assert k["number"] == {"compared": OTHER, "status": "e164"}
    assert [(s["ref"]["locator"]["record_index"], s["role"]) for s in k["sources"]] == [
        (0, "other_party"),
        (2, "other_party"),
    ]
    assert all(s["written"] == OTHER for s in k["sources"])
    assert k["rationale"] == {"basis": "subscriber_record", "confidence": "moderate", "note": NOTE}
    assert [o["op"] for o in k["history"]] == ["propose"]
    # The same label in another exhibit is another account: listed, never covered.
    assert {
        "kind": "same_label_other_exhibit",
        "link_id": None,
        "alias": {"file_id": "E3", "account": "Sam Synth"},
    } in k["controls"]
    # Served side too, and the link never touches the case's account links.
    r = _propose(cc, cid, number=SERVED, sources=[_row(cc, cid, 1)])
    assert r.status_code == 201 and r.json()["sources"][0]["role"] == "served"
    assert cc.get(f"/v1/cases/{cid}").json()["links"] == []
    listed = _links(cc, cid)
    assert len(listed["links"]) == 2 and listed["exports"] == []
    assert "proposal_is_not_an_assertion" in listed["limits"]


@pytest.mark.parametrize(
    ("over", "status", "code"),
    [
        ({"alias": {"file_id": "E2", "account": "Nobody"}}, 422, "unknown_alias"),
        ({"alias": {"file_id": "E1", "account": "Sam Synth"}}, 422, "unknown_alias"),
        ({"number": "+447700900303"}, 422, "number_not_in_source"),
        (
            {"rationale": {"basis": "other", "confidence": "limited", "note": "  "}},
            422,
            "link_note_missing",
        ),
    ],
)
def test_proposal_refusals(cc: TestClient, over: dict[str, Any], status: int, code: str) -> None:
    cid = _case(cc)
    r = _propose(cc, cid, **over)
    assert (r.status_code, r.json()["code"]) == (status, code)
    assert _links(cc, cid)["links"] == []


def test_sources_must_be_cdr_rows_of_this_case(cc: TestClient) -> None:
    cid = _case(cc)
    other = _case(cc)
    r = _propose(cc, cid, sources=[_msg(cc, cid, "E2", 0)])
    assert (r.status_code, r.json()["code"]) == (422, "source_not_cdr_row")
    r = _propose(cc, cid, sources=[_row(cc, other, 0)])
    assert (r.status_code, r.json()["code"]) == (422, "ref_other_case")
    r = _propose(cc, cid, sources=[_row(cc, cid, 0), _row(cc, cid, 0)])
    assert (r.status_code, r.json()["code"]) == (422, "duplicate_source")
    stale = {**_row(cc, cid, 0), "file_sha256": "0" * 64}
    r = _propose(cc, cid, sources=[stale])
    assert (r.status_code, r.json()["code"]) == (409, "revision_incompatible")


def test_confirm_reject_revoke_transitions(cc: TestClient, audit: AuditLog) -> None:
    cid = _case(cc)
    lid = _propose(cc, cid).json()["link_id"]
    assert _propose(cc, cid).json()["code"] == "link_exists"
    r = _decide(cc, cid, lid, op="revoke", reason="new_information")
    assert (r.status_code, r.json()["code"]) == (409, "link_state_conflict")
    r = _decide(cc, cid, lid, op="confirm", reason="other")
    assert (r.status_code, r.json()["code"]) == (422, "reason_not_applicable")
    k = _decide(cc, cid, lid, op="confirm").json()
    assert k["status"] == "confirmed" and k["assertion"] is True
    assert _decide(cc, cid, lid, op="reject").json()["code"] == "link_state_conflict"
    assert _decide(cc, cid, lid, op="revoke").json()["code"] == "revoke_reason_missing"
    k = _decide(cc, cid, lid, op="revoke", reason="number_recycled", note=NOTE).json()
    # Revoked: both identities, the rationale and every operation are kept.
    assert k["status"] == "revoked" and k["assertion"] is False
    assert k["alias"] == {"file_id": "E2", "account": "Sam Synth"}
    assert k["number"]["compared"] == OTHER and len(k["sources"]) == 2
    assert [o["op"] for o in k["history"]] == ["propose", "confirm", "revoke"]
    assert k["history"][-1]["reason"] == "number_recycled"
    assert _decide(cc, cid, lid, op="confirm").json()["code"] == "link_state_conflict"
    # A revoked link no longer blocks a fresh proposal for the same pair.
    assert _propose(cc, cid).status_code == 201
    # A rejected proposal is kept too.
    rid = _propose(cc, cid, number=SERVED, sources=[_row(cc, cid, 1)]).json()["link_id"]
    assert _decide(cc, cid, rid, op="reject").json()["status"] == "rejected"
    assert _decide(cc, cid, "f" * 32, op="confirm").json()["code"] == "link_not_found"
    # The trail: ids, codes and hashes only; never the number, the label or a note.
    names = [e["event"] for e in _history(cc, cid) if e["event"].startswith("number_link_")]
    assert names == [
        "number_link_proposed",
        "number_link_confirmed",
        "number_link_revoked",
        "number_link_proposed",
        "number_link_proposed",
        "number_link_rejected",
    ]
    revoked = next(e for e in _history(cc, cid) if e["event"] == "number_link_revoked")
    assert revoked["number_link_id"] == lid and revoked["number_link_reason"] == "number_recycled"
    assert revoked["number_link_basis"] == "subscriber_record" and revoked["a_file_id"] == "E2"
    text = json.dumps(audit.entries())
    for secret in (OTHER, SERVED, "Sam Synth", NOTE):
        assert secret not in text


def test_shared_and_recycled_numbers_stay_separate(cc: TestClient) -> None:
    cid = _case(cc)
    a = _propose(
        cc, cid, scope={"valid_from": "2026-10-01T00:00:00Z", "valid_to": "2026-10-22T00:00:00Z"}
    ).json()["link_id"]
    b = _propose(
        cc,
        cid,
        alias={"file_id": "E2", "account": "Ann"},
        scope={"valid_from": "2026-10-23T00:00:00Z"},
    ).json()["link_id"]
    c = _propose(cc, cid, alias={"file_id": "E3", "account": "Sam Synth"}).json()["link_id"]
    for lid in (a, b, c):
        assert _decide(cc, cid, lid, op="confirm").status_code == 200
    got = {k["link_id"]: k for k in _links(cc, cid)["links"]}
    kinds = {lid: {(x["kind"], x["link_id"]) for x in got[lid]["controls"]} for lid in got}
    assert ("recycled_number", b) in kinds[a] and ("recycled_number", a) in kinds[b]
    assert ("shared_number", c) in kinds[a] and ("shared_number", c) in kinds[b]
    # Three links, three aliases: nothing merged, the case's account links untouched.
    assert {got[x]["alias"]["account"] for x in (a, b)} == {"Sam Synth", "Ann"}
    assert cc.get(f"/v1/cases/{cid}").json()["links"] == []
    # A revoked rival is no longer a control.
    _decide(cc, cid, c, op="revoke", reason="entered_in_error")
    got = {k["link_id"]: k for k in _links(cc, cid)["links"]}
    assert all(x["link_id"] != c for x in got[a]["controls"])
    r = _propose(
        cc, cid, scope={"valid_from": "2026-10-21T00:00:00Z", "valid_to": "2026-10-20T00:00:00Z"}
    )
    assert r.status_code == 400  # request validation: valid_to is after valid_from


def test_revocation_invalidates_display_and_exports(cc: TestClient) -> None:
    cid = _case(cc)
    lid = _propose(cc, cid).json()["link_id"]
    pid = _propose(cc, cid, number=SERVED, sources=[_row(cc, cid, 1)]).json()["link_id"]
    _decide(cc, cid, lid, op="confirm")
    r = cc.post(f"/v1/cases/{cid}/number-links/export", json={})
    assert r.status_code == 200, r.text
    first = r.json()
    assert [x["link_id"] for x in first["links"]] == [lid] and first["n_not_exported"] == 1
    assert first["links"][0]["number"]["compared"] == OTHER
    assert "note" not in json.dumps(first["links"][0])  # notes stay with the case
    assert _links(cc, cid)["exports"][0]["state"] == "current"
    _decide(cc, cid, lid, op="revoke", reason="new_information")
    listed = _links(cc, cid)
    (ex,) = listed["exports"]
    assert ex["export_id"] == first["export_id"] and ex["state"] == "invalidated"
    assert ex["invalidated_by"] == [lid]
    again = cc.post(f"/v1/cases/{cid}/number-links/export", json={"link_ids": [lid, pid]}).json()
    assert again["links"] == [] and again["n_not_exported"] == 2
    r = cc.post(f"/v1/cases/{cid}/number-links/export", json={"link_ids": ["a" * 32]})
    assert r.json()["code"] == "link_not_found"
    exported = [e for e in _history(cc, cid) if e["event"] == "case_exported"]
    assert [e["export_kind"] for e in exported] == ["number_links", "number_links"]
    assert [e["n_items"] for e in exported] == [1, 0]
    viewed = [e for e in _history(cc, cid) if e.get("kind") == "number_links"]
    assert viewed and all(e["n_shown"] == 2 for e in viewed)


def test_deleted_source_is_flagged_not_dropped(cc: TestClient) -> None:
    cid = _case(cc)
    lid = _propose(cc, cid).json()["link_id"]
    assert cc.delete(f"/v1/cases/{cid}/files/E1").status_code in (200, 204)
    (k,) = _links(cc, cid)["links"]
    assert k["link_id"] == lid and k["status"] == "proposed"
    assert {"kind": "source_unresolved", "link_id": None, "alias": None} in k["controls"]
    # An unresolved link is never exported, even once confirmed.
    _decide(cc, cid, lid, op="confirm")
    out = cc.post(f"/v1/cases/{cid}/number-links/export", json={}).json()
    assert out["links"] == [] and out["n_not_exported"] == 1


def _corr(c: TestClient, cid: str, ref: dict[str, Any]) -> dict[str, Any]:
    r = c.post(f"/v1/cases/{cid}/correlations", json={"ref": ref})
    assert r.status_code == 200, r.text
    out: dict[str, Any] = r.json()
    return out


def _phone_hits(res: dict[str, Any], value: str) -> list[dict[str, Any]]:
    return [
        h
        for i in res["identifiers"]
        if i["identifier"]["kind"] == "phone_number" and i["identifier"]["value"] == value
        for h in i["hits"]
    ]


def test_seen_in_other_cases_reads_cdr_numbers_and_confirmed_links(cc: TestClient) -> None:
    a = _case(cc, pool="harbour")
    b = _case(cc, pool="harbour", chats=False)
    c = _case(cc, pool="elsewhere")
    lid = _propose(cc, a).json()["link_id"]
    _propose(cc, c).json()  # in another pool: never read
    # A CDR row of case B: its numbers are record identifiers, matched in A's export only.
    res = _corr(cc, b, _row(cc, b, 0))
    assert res["schema_version"] == "xcase-v3"
    hits = _phone_hits(res, OTHER)
    assert {(h["case_id"], h["field"], h["exhibit"]["file_id"]) for h in hits} == {
        (a, "record_column", "E1")
    }
    assert {h["case_id"] for h in _phone_hits(res, SERVED)} == {a}
    # A proposal is not read; a confirmed link is, with its id and window.
    _decide(cc, a, lid, op="confirm")
    hits = _phone_hits(_corr(cc, b, _row(cc, b, 0)), OTHER)
    linked = [h for h in hits if h["field"] == "confirmed_number_link"]
    assert len(linked) == 1 and linked[0]["case_id"] == a
    assert linked[0]["exhibit"]["file_id"] == "E2" and linked[0]["link_id"] == lid
    assert linked[0]["relation"] == "match" and linked[0]["n_refs"] == 3
    assert {r_["locator"]["kind"] for r_ in linked[0]["refs"]} == {"message"}
    # From the alias's message in A: the link gives a number, matched in B's CDR.
    res = _corr(cc, a, _msg(cc, a, "E2", 0))
    (ident,) = [
        i for i in res["identifiers"] if i["identifier"]["field"] == "confirmed_number_link"
    ]
    assert ident["identifier"]["link_id"] == lid and ident["identifier"]["value"] == OTHER
    assert {(h["case_id"], h["field"]) for h in ident["hits"]} == {(b, "record_column")}
    # The same label in A's other exhibit gets no number from the link.
    res = _corr(cc, a, _msg(cc, a, "E3", 0))
    assert not [
        i for i in res["identifiers"] if i["identifier"]["field"] == "confirmed_number_link"
    ]
    # Revoked: gone from correlation on both sides.
    _decide(cc, a, lid, op="revoke", reason="entered_in_error")
    hits = _phone_hits(_corr(cc, b, _row(cc, b, 0)), OTHER)
    assert all(h["field"] != "confirmed_number_link" for h in hits)
    res = _corr(cc, a, _msg(cc, a, "E2", 0))
    assert not [
        i for i in res["identifiers"] if i["identifier"]["field"] == "confirmed_number_link"
    ]
