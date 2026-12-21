"""Cross-case correlation (XCASE): pool opt-in as the permission boundary, matches by exact
identifier, same-name collisions never matched, audit in both cases. Every name, id, address
and text here is synthetic."""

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

WORDS = "synthetic harbour tide tables and gull counts"


def _telegram(rows: list[tuple[str, str | None]], n: int = 3, chat: int = 7) -> bytes:
    msgs: list[dict[str, Any]] = []
    for k, (name, fid) in enumerate(r for r in rows for _ in range(n)):
        m: dict[str, Any] = {
            "id": k + 1,
            "type": "message",
            "date": f"2026-01-01T10:00:{k:02d}",
            "from": name,
            "text": f"{WORDS} {k}",
        }
        if fid is not None:
            m["from_id"] = fid
        msgs.append(m)
    kind = "private_group" if any(f for _, f in rows) else "personal_chat"
    return json.dumps({"name": "synthetic", "type": kind, "id": chat, "messages": msgs}).encode()


def _discord(rows: list[tuple[str, str]], n: int = 3) -> bytes:
    msgs = [
        {
            "id": str(1000 + k),
            "timestamp": f"2026-01-01T10:00:{k:02d}+00:00",
            "content": f"{WORDS} {k}",
            "author": {"id": aid, "name": name, "isBot": False},
        }
        for k, (name, aid) in enumerate(r for r in rows for _ in range(n))
    ]
    chan = {"id": "chan", "type": "GuildTextChat"}
    return json.dumps({"guild": {"id": "g"}, "channel": chan, "messages": msgs}).encode()


def _mbox(sender: str, to: str, n: int = 2) -> bytes:
    parts = []
    for i in range(n):
        parts.append(
            f"From {sender} Thu Jan  1 10:00:0{i} 2026\n"
            f"From: Synthetic Sender <{sender}>\n"
            f"To: Synthetic Reader <{to}>\n"
            f"Subject: tide {i}\n"
            f"Date: Thu, 01 Jan 2026 10:00:0{i} +0000\n"
            f"Message-ID: <{i}.{sender}>\n\n"
            f"{WORDS} {i}\n\n"
        )
    return "".join(parts).encode()


SHARED = _telegram([("Sam Synth", "user1001"), ("Ann", "user3")])
"""The same bytes in two cases: an identical exhibit."""


@pytest.fixture
def cc(make_client: Callable[..., TestClient], tmp_path: Path, clock: FakeClock) -> TestClient:
    return make_client(settings=Settings(cases_dir=tmp_path / "store"), audit=AuditLog(clock))


def _case(c: TestClient, files: list[tuple[str, bytes, str]], pool: str | None = None) -> str:
    r = c.post("/v1/cases", json={"name": "xcase"})
    assert r.status_code == 201, r.text
    cid: str = r.json()["case_id"]
    for fid, data, ext in files:
        route = "exhibits" if ext == "bin" else "files"
        r = c.post(
            f"/v1/cases/{cid}/{route}",
            files={"file": (f"{fid}.{ext}", data, "application/octet-stream")},
            data={"file_id": fid},
        )
        assert r.status_code == 201, r.text
    if pool is not None:
        r = c.put(f"/v1/cases/{cid}/correlation-pool", json={"pool": pool})
        assert r.status_code == 200, r.text
    return cid


def _ref(c: TestClient, cid: str, fid: str, row: int | None) -> dict[str, Any]:
    m = c.get(f"/v1/cases/{cid}/manifest").json()
    src = next(e["source"] for e in m["exhibits"] if e["source"]["file_id"] == fid)
    loc = {"kind": "whole"} if row is None else {"kind": "message", "row_index": row}
    return {
        "case_id": cid,
        "file_id": fid,
        "file_sha256": src["file_sha256"],
        "parse_revision": src["parse_revision"],
        "locator": loc,
    }


def _query(c: TestClient, cid: str, ref: dict[str, Any]) -> dict[str, Any]:
    r = c.post(f"/v1/cases/{cid}/correlations", json={"ref": ref})
    assert r.status_code == 200, r.text
    out: dict[str, Any] = r.json()
    return out


def _by_kind(res: dict[str, Any], kind: str) -> list[dict[str, Any]]:
    return [i for i in res["identifiers"] if i["identifier"]["kind"] == kind]


def _events(c: TestClient, cid: str, prefix: str = "correlation_") -> list[dict[str, Any]]:
    r = c.get(f"/v1/cases/{cid}/history")
    assert r.status_code == 200, r.text
    return [e for e in r.json()["events"] if e["event"].startswith(prefix)]


def test_a_case_outside_a_pool_cannot_query(cc: TestClient) -> None:
    a = _case(cc, [("E1", SHARED, "json")])
    _case(cc, [("E1", SHARED, "json")], pool="harbour")
    r = cc.post(f"/v1/cases/{a}/correlations", json={"ref": _ref(cc, a, "E1", None)})
    assert r.status_code == 409
    assert r.json()["code"] == "correlation_pool_not_joined"
    assert _events(cc, a) == []


def test_pool_membership_is_explicit_and_audited(cc: TestClient) -> None:
    a = _case(cc, [], pool="harbour")
    b = _case(cc, [], pool="harbour")
    c = _case(cc, [], pool="elsewhere")
    r = cc.get(f"/v1/cases/{a}/correlation-pool")
    assert r.json()["pool"] == "harbour"
    assert r.json()["member_case_ids"] == [b]
    assert c not in r.json()["member_case_ids"]
    # Switching pools leaves the first one; leaving removes the case from the others' view.
    r = cc.put(f"/v1/cases/{b}/correlation-pool", json={"pool": "elsewhere"})
    assert r.json()["member_case_ids"] == [c]
    assert cc.get(f"/v1/cases/{a}/correlation-pool").json()["member_case_ids"] == []
    assert cc.delete(f"/v1/cases/{b}/correlation-pool").status_code == 204
    assert cc.get(f"/v1/cases/{b}/correlation-pool").json()["pool"] is None
    names = [e["event"] for e in _events(cc, b)]
    assert names == [
        "correlation_pool_joined",
        "correlation_pool_left",
        "correlation_pool_joined",
        "correlation_pool_left",
    ]
    assert all(e["pool_sha256"] and "harbour" not in json.dumps(e) for e in _events(cc, b))
    bad = cc.put(f"/v1/cases/{a}/correlation-pool", json={"pool": "../x"})
    assert bad.status_code == 400


def test_identical_exhibit_matches_only_inside_the_pool(cc: TestClient) -> None:
    a = _case(cc, [("E1", SHARED, "json")], pool="harbour")
    blob = b"\x00synthetic unsupported bytes"
    b = _case(cc, [("E4", blob, "bin"), ("E5", SHARED, "json")], pool="harbour")
    c = _case(cc, [("E1", SHARED, "json")], pool="elsewhere")
    d = _case(cc, [("E1", SHARED, "json")])  # in no pool
    res = _query(cc, a, _ref(cc, a, "E1", None))
    assert res["status"] == "searched"
    assert [m["case_id"] for m in res["members"]] == [b]
    (sha,) = _by_kind(res, "file_sha256")
    assert sha["n_match_cases"] == 1
    (hit,) = sha["hits"]
    assert hit["case_id"] == b and hit["relation"] == "match"
    assert hit["exhibit"]["file_id"] == "E5" and hit["field"] == "exhibit_sha256"
    assert all(h["case_id"] not in (c, d) for i in res["identifiers"] for h in i["hits"])
    # Any exhibit kind correlates by its bytes: the unsupported file in B, from a copy in A.
    a2 = _case(cc, [("E9", blob, "bin")], pool="harbour")
    res2 = _query(cc, a2, _ref(cc, a2, "E9", None))
    (sha2,) = _by_kind(res2, "file_sha256")
    hits = {(h["case_id"], h["exhibit"]["file_id"]) for h in sha2["hits"]}
    assert hits == {(b, "E4")}
    # A whole-exhibit query carries no account identifier.
    kinds = {k["kind"]: k["status"] for k in res["kinds"]}
    assert kinds["native_account"] == "not_in_artifact"
    # xcase-v2: a Telegram export is read for shared contact cards (none here); no reader
    # parses device ids from a chat export.
    assert kinds["phone_number"] == "not_in_artifact"
    assert kinds["device_id"] == "not_parsed"


def test_native_account_matches_and_same_name_collides(cc: TestClient) -> None:
    a = _case(cc, [("E1", SHARED, "json")], pool="harbour")
    other = _telegram([("Sam Synth", "user1001"), ("Sam Synth", "user2002")], chat=9)
    b = _case(cc, [("E2", other, "json")], pool="harbour")
    c = _case(cc, [("E2", other, "json")], pool="elsewhere")
    # Same digits on another platform: a different namespace, never a match.
    dc = _discord([("Sam Synth", "user1001")])
    b2 = _case(cc, [("E3", dc, "json")], pool="harbour")
    res = _query(cc, a, _ref(cc, a, "E1", 0))  # a message by Sam Synth (user1001)
    (acct,) = _by_kind(res, "native_account")
    assert acct["identifier"] == {
        "kind": "native_account",
        "namespace": "telegram",
        "value": "user1001",
        "field": "sender_native_id",
        "link_id": None,
    }
    matches = [h for h in acct["hits"] if h["relation"] == "match"]
    collisions = [h for h in acct["hits"] if h["relation"] == "collision"]
    assert [(h["case_id"], h["exhibit"]["file_id"]) for h in matches] == [(b, "E2")]
    assert matches[0]["n_refs"] == 3
    assert {r["locator"]["row_index"] for r in matches[0]["refs"]} == {0, 1, 2}
    assert all(r["case_id"] == b for r in matches[0]["refs"])
    got = {(h["case_id"], h["other_namespace"], h["other_value"], h["reason"]) for h in collisions}
    assert got == {
        (b, "telegram", "user2002", "same_display_name_different_native_id"),
        (b2, "discord", "user1001", "same_display_name_different_native_id"),
    }
    assert acct["n_match_cases"] == 1
    assert all(h["case_id"] != c for h in acct["hits"])
    # Identifiers and refs only: no message text, no display name.
    body = json.dumps(res)
    assert WORDS not in body and "Sam Synth" not in body and "sam synth" not in body


def test_display_name_only_sender_is_never_matched(cc: TestClient) -> None:
    no_ids = _telegram([("Sam Synth", None), ("Ann", None)])
    a = _case(cc, [("E1", no_ids, "json")], pool="harbour")
    b = _case(cc, [("E1", SHARED, "json"), ("E2", no_ids, "json")], pool="harbour")
    res = _query(cc, a, _ref(cc, a, "E1", 0))
    assert _by_kind(res, "native_account") == []
    (loose,) = res["uncorrelated"]
    assert loose["reason"] == "display_name_only"
    assert {h["relation"] for h in loose["hits"]} == {"collision"}
    got = {(h["exhibit"]["file_id"], h["other_value"], h["reason"]) for h in loose["hits"]}
    assert got == {
        ("E1", "user1001", "same_display_name_no_native_id"),
        ("E2", None, "same_display_name_no_native_id"),
    }
    assert all(h["case_id"] == b for h in loose["hits"])
    # The identical exhibit E2 still matches by its bytes: that is a file match only.
    (sha,) = _by_kind(res, "file_sha256")
    assert [h["exhibit"]["file_id"] for h in sha["hits"]] == ["E2"]


def test_email_addresses_match_across_sender_and_recipient(cc: TestClient) -> None:
    a = _case(cc, [("E1", _mbox("pat@example.test", "lee@example.test"), "mbox")], pool="p")
    b = _case(cc, [("E1", _mbox("Lee@Example.test", "kim@example.test"), "mbox")], pool="p")
    res = _query(cc, a, _ref(cc, a, "E1", 0))
    ids = {i["identifier"]["value"]: i for i in _by_kind(res, "email_address")}
    assert set(ids) == {"pat@example.test", "lee@example.test"}
    assert ids["pat@example.test"]["identifier"]["field"] == "sender_address"
    assert ids["pat@example.test"]["hits"] == []
    (hit,) = ids["lee@example.test"]["hits"]
    assert hit["case_id"] == b and hit["field"] == "sender_address" and hit["n_refs"] == 2
    assert WORDS not in json.dumps(res)


def test_every_query_is_audited_in_both_cases(cc: TestClient) -> None:
    a = _case(cc, [("E1", SHARED, "json")], pool="harbour")
    b = _case(cc, [("E1", SHARED, "json")], pool="harbour")
    c = _case(cc, [("E1", SHARED, "json")], pool="elsewhere")
    res = _query(cc, a, _ref(cc, a, "E1", 0))
    (asked,) = _events(cc, a, "correlation_queried")
    (searched,) = _events(cc, b, "correlation_searched")
    assert asked["query_id"] == searched["query_id"] == res["query_id"]
    assert asked["n_cases"] == 1 and asked["file_id"] == "E1"
    assert searched["peer_case_id"] == a
    assert asked["n_matches"] == searched["n_matches"] == 2  # the exhibit and the account
    assert _events(cc, c, "correlation_searched") == []
    trail = json.dumps(_events(cc, a) + _events(cc, b))
    assert "user1001" not in trail and WORDS not in trail


def test_no_other_member_is_inconclusive_and_foreign_refs_refused(cc: TestClient) -> None:
    a = _case(cc, [("E1", SHARED, "json")], pool="alone")
    res = _query(cc, a, _ref(cc, a, "E1", None))
    assert res["status"] == "no_other_members"
    assert res["members"] == [] and all(not i["hits"] for i in res["identifiers"])
    b = _case(cc, [("E1", SHARED, "json")], pool="alone")
    r = cc.post(f"/v1/cases/{a}/correlations", json={"ref": _ref(cc, b, "E1", None)})
    assert r.status_code == 422 and r.json()["code"] == "ref_other_case"


def test_a_deleted_member_leaves_the_pool(cc: TestClient) -> None:
    a = _case(cc, [("E1", SHARED, "json")], pool="harbour")
    b = _case(cc, [("E1", SHARED, "json")], pool="harbour")
    assert cc.delete(f"/v1/cases/{b}").status_code == 204
    res = _query(cc, a, _ref(cc, a, "E1", None))
    assert res["status"] == "no_other_members"
