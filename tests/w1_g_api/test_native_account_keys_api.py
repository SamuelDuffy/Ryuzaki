"""Native account keys through the API: the file preview, Cross-compare's account listing, the
communications account list behind the Evidence account filter, the filter itself, and the
refresh of a preview stored by the older parser. Every name, id and text here is synthetic.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from textstyle_api.audit import AuditLog
from textstyle_api.settings import Settings
from textstyle_core.ingest import PARSER_VERSION

from .conftest import FakeClock

WORDS = "synthetic harbour tide tables and gull counts"


def _telegram(
    rows: list[tuple[str, str | None]], kind: str = "private_group", n: int = 12
) -> bytes:
    msgs: list[dict[str, Any]] = []
    k = 0
    for name, fid in rows:
        for i in range(n):
            m: dict[str, Any] = {
                "id": k + 1,
                "type": "message",
                "date": f"2026-01-01T10:{k // 60:02d}:{k % 60:02d}",
                "from": name,
                "text": f"{WORDS} {name[:1]} {i}",
            }
            if fid is not None:
                m["from_id"] = fid
            msgs.append(m)
            k += 1
    return json.dumps({"name": "synthetic", "type": kind, "id": 7, "messages": msgs}).encode()


def _discord(rows: list[tuple[str, str]], n: int = 12) -> bytes:
    msgs = []
    k = 0
    for name, aid in rows:
        for i in range(n):
            msgs.append(
                {
                    "id": str(1000 + k),
                    "timestamp": f"2026-01-01T10:{k // 60:02d}:{k % 60:02d}+00:00",
                    "content": f"{WORDS} {i}",
                    "author": {"id": aid, "name": name, "isBot": False},
                }
            )
            k += 1
    chan = {"id": "chan", "type": "GuildTextChat"}
    return json.dumps({"guild": {"id": "g"}, "channel": chan, "messages": msgs}).encode()


SAME_NAME_TG = _telegram([("Sam Synth", "user1001"), ("Sam Synth", "user2002"), ("Ann", "user3")])
SAME_NAME_DC = _discord([("sam", "900000000000001234"), ("sam", "900000000000005678")])
# Without `from_id` the file is still recognised by its chat type (detect_format_from).
NO_ID_TG = _telegram([("Sam Synth", None), ("Ann", None)], "personal_chat")


@pytest.fixture
def cc(make_client: Callable[..., TestClient], tmp_path: Path, clock: FakeClock) -> TestClient:
    return make_client(settings=Settings(cases_dir=tmp_path / "store"), audit=AuditLog(clock))


def _case(c: TestClient, files: list[tuple[str, bytes]]) -> tuple[str, dict[str, Any]]:
    r = c.post("/v1/cases", json={"name": "native keys"})
    assert r.status_code == 201, r.text
    cid: str = r.json()["case_id"]
    for fid, data in files:
        r = c.post(
            f"/v1/cases/{cid}/files",
            files={"file": (f"{fid}.json", data, "application/json")},
            data={"file_id": fid},
        )
        assert r.status_code == 201, r.text
    r = c.get(f"/v1/cases/{cid}")
    assert r.status_code == 200, r.text
    return cid, r.json()


def _speakers(case: dict[str, Any], fid: str) -> dict[str, str]:
    f = next(f for f in case["files"] if f["file_id"] == fid)
    return {s["speaker"]: s["identity_basis"] for s in f["preview"]["speakers"]}


def test_preview_lists_same_name_accounts_apart(cc: TestClient) -> None:
    _, case = _case(cc, [("E1", SAME_NAME_TG), ("E2", SAME_NAME_DC), ("E3", NO_ID_TG)])
    assert _speakers(case, "E1") == {
        "Sam Synth (id …1001)": "native_id",
        "Sam Synth (id …2002)": "native_id",
        "Ann": "native_id",
    }
    assert _speakers(case, "E2") == {"sam (id …1234)": "native_id", "sam (id …5678)": "native_id"}
    assert _speakers(case, "E3") == {"Sam Synth": "display_name_only", "Ann": "display_name_only"}


def test_cross_compare_lists_and_selects_each_same_name_account(cc: TestClient) -> None:
    cid, _ = _case(cc, [("E1", SAME_NAME_TG), ("E2", SAME_NAME_DC)])
    body = {"questioned_file_id": "E1", "candidates_file_id": "E2", "plan_only": True}
    r = cc.post(f"/v1/cases/{cid}/cross-compare", json=body)
    assert r.status_code == 200, r.text
    listed = {(a["side"], a["account"]): a for a in r.json()["accounts"]}
    assert set(listed) == {
        ("questioned", "Sam Synth (id …1001)"),
        ("questioned", "Sam Synth (id …2002)"),
        ("questioned", "Ann"),
        ("candidate", "sam (id …1234)"),
        ("candidate", "sam (id …5678)"),
    }
    assert {a["identity_basis"] for a in listed.values()} == {"native_id"}
    # Each one is its own 12 messages, never the pooled 24.
    assert {a["n_messages"] for a in listed.values()} == {12}
    one = cc.post(f"/v1/cases/{cid}/cross-compare", json=body | {"account": "Sam Synth (id …2002)"})
    assert one.status_code == 200, one.text
    assert [a["account"] for a in one.json()["accounts"] if a["side"] == "questioned"] == [
        "Sam Synth (id …2002)"
    ]
    # The bare display name is no account of this file any more.
    bare = cc.post(f"/v1/cases/{cid}/cross-compare", json=body | {"account": "Sam Synth"})
    assert bare.status_code == 422 and bare.json()["code"] == "speaker_not_found"


def test_cross_compare_marks_display_name_only_accounts(cc: TestClient) -> None:
    cid, _ = _case(cc, [("E1", NO_ID_TG)])
    body = {"questioned_file_id": "E1", "candidates_file_id": "E1", "plan_only": True}
    r = cc.post(f"/v1/cases/{cid}/cross-compare", json=body)
    assert r.status_code == 200, r.text
    assert {a["identity_basis"] for a in r.json()["accounts"]} == {"display_name_only"}


def _snapshot(c: TestClient, cid: str) -> str:
    r = c.get(f"/v1/cases/{cid}/evidence/events", params={"limit": 1})
    assert r.status_code == 200, r.text
    snap: str = r.json()["snapshot"]["snapshot_id"]
    return snap


def test_evidence_account_filter_keeps_same_name_accounts_apart(cc: TestClient) -> None:
    cid, _ = _case(cc, [("E1", SAME_NAME_TG), ("E3", NO_ID_TG)])
    snap = _snapshot(cc, cid)
    r = cc.get(
        f"/v1/cases/{cid}/communications/accounts", params={"snapshot_id": snap, "limit": 50}
    )
    assert r.status_code == 200, r.text
    page = r.json()
    rows = {(a["account"]["file_id"], a["account"]["label"]): a for a in page["accounts"]}
    assert set(rows) == {
        ("E1", "Ann"),
        ("E1", "Sam Synth (id …1001)"),
        ("E1", "Sam Synth (id …2002)"),
        ("E3", "Ann"),
        ("E3", "Sam Synth"),
    }
    basis = page["identity_basis"]
    ref = {k: v["account"]["account"]["account_ref"] for k, v in rows.items()}
    assert basis[ref[("E1", "Sam Synth (id …1001)")]] == "native_id"
    assert basis[ref[("E3", "Sam Synth")]] == "display_name_only"
    assert set(basis) == set(ref.values())
    # The Evidence account filter (scope account_ref) admits that one account's events only.
    pick = ref[("E1", "Sam Synth (id …2002)")]
    r = cc.get(
        f"/v1/cases/{cid}/evidence/events",
        params={"limit": 200, "snapshot_id": snap, "account_ref": [pick]},
    )
    assert r.status_code == 200, r.text
    events = r.json()["events"]
    assert len(events) == 12
    assert {e["account_label"] for e in events} == {"Sam Synth (id …2002)"}
    assert {e["account"]["account_ref"] for e in events} == {pick}


def test_preview_stored_by_the_older_parser_is_read_again(cc: TestClient, tmp_path: Path) -> None:
    """A case saved before the fix kept the pooled speaker list; opening it re-reads the kept
    bytes once, so the speaker choice offers the two accounts."""
    cid, case = _case(cc, [("E1", SAME_NAME_TG)])
    path = tmp_path / "store" / cid / "case.json"
    stored = json.loads(path.read_text(encoding="utf-8"))
    f = stored["files"][0]
    old = f["preview"]["speakers"][0] | {"speaker": "Sam Synth", "n_messages": 24}
    f["preview"]["speakers"] = [old]
    f["preview"]["parser_version"] = PARSER_VERSION.replace("ingest-2", "ingest-1")
    path.write_text(json.dumps(stored), encoding="utf-8")
    r = cc.get(f"/v1/cases/{cid}")
    assert r.status_code == 200, r.text
    assert set(_speakers(r.json(), "E1")) == set(_speakers(case, "E1"))
    assert r.json()["files"][0]["preview"]["parser_version"] == PARSER_VERSION
    again = json.loads(path.read_text(encoding="utf-8"))["files"][0]["preview"]
    assert again["parser_version"] == PARSER_VERSION
