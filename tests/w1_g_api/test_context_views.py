"""RP06 context views: threads, attachments, contacts and calls, resolved by native ids inside
the exhibit only. Synthetic fixture tests/fixtures/synthetic_only/context_mixed (an mbox and a
Telegram export) checked against its hand-written expected.json."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from textstyle_api.audit import AuditLog
from textstyle_api.settings import Settings
from textstyle_core.ingest.context_readers import read_context
from textstyle_core.schemas.context import (
    AttachmentEntry,
    ContactsResult,
    ThreadItem,
    ThreadResult,
)
from textstyle_core.schemas.evidence import MessageRef

from .conftest import FakeClock

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic_only" / "context_mixed"
EXPECTED = json.loads((FIX / "expected.json").read_text())
MAIL = FIX / "E1-dispatch-mail.mbox"
CHAT = FIX / "E2-crew-chat.json"


@pytest.fixture
def cc(make_client: Callable[..., TestClient], tmp_path: Path, clock: FakeClock) -> TestClient:
    return make_client(settings=Settings(cases_dir=tmp_path / "store"), audit=AuditLog(clock))


def _case(cc: TestClient, name: str = "Context synthetic") -> str:
    case_id: str = cc.post("/v1/cases", json={"name": name}).json()["case_id"]
    for fid, path, mime in (("E1", MAIL, "application/mbox"), ("E2", CHAT, "application/json")):
        r = cc.post(
            f"/v1/cases/{case_id}/files",
            files={"file": (path.name, path.read_bytes(), mime)},
            data={"file_id": fid},
        )
        assert r.status_code == 201, r.text
    return case_id


def _events(cc: TestClient, case_id: str) -> dict[str, Any]:
    body: dict[str, Any] = cc.get(
        f"/v1/cases/{case_id}/evidence/events", params={"limit": 200}
    ).json()
    return body


def _ref(events: dict[str, Any], file_id: str, row: int) -> dict[str, Any]:
    return next(
        e["ref"]
        for e in events["events"]
        if e["ref"]["file_id"] == file_id and e["ref"]["row_index"] == row
    )


def _thread(cc: TestClient, case_id: str, file_id: str, row: int) -> dict[str, Any]:
    ev = _events(cc, case_id)
    r = cc.post(
        f"/v1/cases/{case_id}/context/thread",
        json={"ref": _ref(ev, file_id, row), "snapshot_id": ev["snapshot"]["snapshot_id"]},
    )
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    ThreadResult.model_validate(r.json()["result"])
    return dict(r.json()["result"])


def _names(items: list[dict[str, Any]]) -> list[str]:
    return [a["filename"] for a in items]


@pytest.mark.parametrize(
    "spec", EXPECTED["threads"], ids=lambda s: f"{s['focus'][0]}:{s['focus'][1]}"
)
def test_threads_match_the_hand_written_expectations(cc: TestClient, spec: dict[str, Any]) -> None:
    case_id = _case(cc)
    fid, row = spec["focus"]
    result = _thread(cc, case_id, fid, row)
    assert result["feature"] == "message_thread"
    assert result["observation_class"] == "observed_fact"
    assert result["status"] == "ready"
    p = result["payload"]
    assert p["basis"] == spec["basis"]
    assert p["namespace"] == f"exhibit:{fid}"
    items = p["items"]
    assert [i["ref"]["row_index"] for i in items] == spec["order"]
    assert all(i["ref"]["file_id"] == fid for i in items)  # never crosses an exhibit
    assert [i["selected"] for i in items].count(True) == 1
    if "depth" in spec:
        assert [i["depth"] for i in items] == spec["depth"]
    by_row = {i["ref"]["row_index"]: i for i in items}
    for parent, kids in spec.get("children", {}).items():
        assert [c["row_index"] for c in by_row[int(parent)]["children"]] == kids
    for r, native in spec.get("missing_parents", {}).items():
        reply = by_row[int(r)]["reply"]
        assert reply["status"] == "target_missing" and reply["native_target_id"] == native
    assert p["n_missing_parents"] == len(spec.get("missing_parents", {}))
    for r, n in spec.get("ambiguous_parents", {}).items():
        reply = by_row[int(r)]["reply"]
        assert reply["status"] == "ambiguous" and reply["n_candidates"] == n
        assert reply["target"] is None
    for native, rows in spec.get("duplicate_native_id", {}).items():
        for r in rows:
            assert by_row[r]["native_message_id"] == native
            assert by_row[r]["native_id_status"] == "duplicate"
    for r, names in spec.get("linked_attachments", {}).items():
        atts = by_row[int(r)]["attachments"]
        assert _names(atts) == names
        assert all(a["link"] == "linked" and a["parent"] == by_row[int(r)]["ref"] for a in atts)
    unlinked = {a["filename"]: a["link"] for a in p["unlinked_attachments"]}
    assert unlinked == spec.get("unlinked_attachments", {})


def test_email_attachment_facts_and_recipients(cc: TestClient) -> None:
    case_id = _case(cc)
    p = _thread(cc, case_id, "E1", 0)["payload"]
    root = p["items"][0]
    att = root["attachments"][0]
    assert (att["media_type"], att["content"], att["n_bytes"]) == ("text/csv", "in_source", 45)
    assert len(att["sha256"]) == 64
    # Phase 05 recipients, with the same exhibit-scoped key a sender gets.
    assert {(r["address"], tuple(r["fields"])) for r in root["recipients"]} == {
        ("ops@harbour-context.example", ("To",)),
        ("sam.ortiz@harbour-context.example", ("Cc",)),
    }
    ops_row = next(i for i in p["items"] if i["account_label"] == "ops@harbour-context.example")
    ops_to = next(r for r in root["recipients"] if r["address"] == "ops@harbour-context.example")
    assert ops_to["account"] == ops_row["account"]
    assert p["support"]["calls"] == "unsupported_by_reader"
    assert p["support"]["recipients"] == "available"
    assert {(u["name"], u["n_records"]) for u in p["unsupported_fields"]} == {
        ("embedded_message", 1)
    }
    scan = p["unlinked_attachments"][0]
    assert scan["parent_native_id"] == "<scan@harbour-context.example>"
    assert scan["n_candidates"] == 0 and scan["parent"] is None


def test_telegram_attachment_states(cc: TestClient) -> None:
    case_id = _case(cc)
    p = _thread(cc, case_id, "E2", 1)["payload"]
    photo = next(a for i in p["items"] for a in i["attachments"])
    assert photo["content"] == "referenced" and photo["sha256"] is None
    roster = p["unlinked_attachments"][0]
    assert (roster["content"], roster["media_type"]) == ("not_included", "application/pdf")
    assert p["support"]["recipients"] == "unsupported_by_reader"
    names = {u["name"] for u in p["unsupported_fields"]}
    assert names == set(EXPECTED["unsupported_fields"]["E2"])


def test_contacts_are_exhibit_scoped_and_never_merged(cc: TestClient) -> None:
    case_id = _case(cc)
    r = cc.get(f"/v1/cases/{case_id}/context/contacts")
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    result = r.json()["result"]
    ContactsResult.model_validate(result)
    assert result["feature"] == "case_contacts" and result["status"] == "ready"
    contacts = result["payload"]["contacts"]
    got = {(c["file_id"], c["label"]): c for c in contacts}
    assert len(got) == len(contacts)  # one record per exhibit-scoped key
    for fid, expected in EXPECTED["contacts"].items():
        assert {label for f, label in got if f == fid} == set(expected)
        for label, facts in expected.items():
            c = got[(fid, label)]
            assert c["namespace"] == f"exhibit:{fid}" == c["account"]["namespace"]
            assert c["merge_basis"] == "none"
            for k, v in facts.items():
                assert c[k] == v, (fid, label, k)
    # The same name in two exhibits stays two records with two account refs.
    dana_mail = got[("E1", "dana@harbour-context.example")]
    dana_chat = got[("E2", "Dana Reyes (id …7)")]
    assert dana_mail["account"]["account_ref"] != dana_chat["account"]["account_ref"]
    assert dana_mail["contact_id"] != dana_chat["contact_id"]
    # Sender accounts are the Phase 01 refs (nothing re-keyed).
    ev = _events(cc, case_id)
    sender = next(e for e in ev["events"] if e["account_label"] == "Dana Reyes (id …7)")
    assert sender["account"] == dana_chat["account"]


def test_calls_are_explicit_records(cc: TestClient) -> None:
    case_id = _case(cc)
    payload = cc.get(f"/v1/cases/{case_id}/context/contacts").json()["result"]["payload"]
    calls = payload["calls"]
    assert [
        {
            "file_id": c["file_id"],
            "source_item": c["source_item"],
            "native_id": c["native_id"],
            "caller_label": c["caller_label"],
            "duration_s": c["duration_s"],
            "outcome": c["outcome"],
            "time_status": c["timestamp"]["status"],
        }
        for c in calls
    ] == EXPECTED["calls"]
    lee = next(c for c in payload["contacts"] if c["label"] == "Lee Park")
    assert calls[1]["caller"] == lee["account"]
    support = {s["file_id"]: s for s in payload["support"]}
    assert support["E2"]["calls"] == "available" and support["E1"]["calls"] == (
        "unsupported_by_reader"
    )


def test_contacts_scope_by_exhibit(cc: TestClient) -> None:
    case_id = _case(cc)
    body = cc.get(f"/v1/cases/{case_id}/context/contacts", params={"file_id": "E2"}).json()
    contacts = body["result"]["payload"]["contacts"]
    assert {c["file_id"] for c in contacts} == {"E2"}
    # Another exhibit outside the scope is not reported as a same-name record.
    assert all(c["same_label_elsewhere"] == [] for c in contacts)


def test_thread_ref_checks_follow_the_fixed_order(cc: TestClient) -> None:
    case_id = _case(cc)
    other = _case(cc, "Other synthetic")
    ev = _events(cc, case_id)
    snap = ev["snapshot"]["snapshot_id"]
    ref = _ref(ev, "E1", 0)
    url = f"/v1/cases/{case_id}/context/thread"

    def post(r: dict[str, Any], s: str = snap) -> tuple[int, str]:
        res = cc.post(url, json={"ref": r, "snapshot_id": s})
        return res.status_code, res.json()["code"]

    other_ref = _ref(_events(cc, other), "E1", 0)
    assert post(other_ref) == (422, "ref_other_case")
    assert post({**ref, "file_id": "E7"}) == (409, "source_deleted")
    assert post({**ref, "parse_revision": "0" * 32}) == (409, "revision_incompatible")
    assert post({**ref, "row_index": 99}) == (404, "ref_not_found")
    assert post(ref, "f" * 32) == (409, "snapshot_changed")


def test_no_label_or_name_in_logs(cc: TestClient, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    case_id = _case(cc)
    _thread(cc, case_id, "E1", 0)
    cc.get(f"/v1/cases/{case_id}/context/contacts")
    logged = "\n".join(r.getMessage() for r in caplog.records)
    for secret in ("Dana Reyes", "gate-log.csv", "dana@harbour-context.example", "roster"):
        assert secret not in logged


def test_contracts_refuse_inconsistent_links() -> None:
    ref = MessageRef(
        case_id="c" * 32, file_id="E1", file_sha256="a" * 64, parse_revision="b" * 32, row_index=0
    )
    base: dict[str, Any] = {
        "attachment_id": "d" * 32,
        "file_id": "E1",
        "source_item": 0,
        "ordinal": 0,
        "basis": "mime_part",
        "parent_native_id": "<x@y>",
        "content": "in_source",
    }
    AttachmentEntry(**base, link="linked", parent=ref, n_candidates=1)
    with pytest.raises(ValueError):
        AttachmentEntry(**base, link="linked", parent=None, n_candidates=1)
    with pytest.raises(ValueError):
        AttachmentEntry(**base, link="parent_ambiguous", n_candidates=1)
    with pytest.raises(ValueError):
        AttachmentEntry(
            **{**base, "content": "referenced"},
            link="parent_not_imported",
            n_candidates=0,
            sha256="e" * 64,
        )
    with pytest.raises(ValueError):
        ThreadItem(
            ref=ref,
            account={
                "account_ref": "f" * 32,
                "namespace_kind": "exhibit",
                "namespace": "exhibit:E1",
            },
            account_label="x",
            timestamp={"utc": None, "status": "unknown", "reason": "absent"},
            native_message_id=None,
            native_id_status="unique",
            depth=0,
        )


def test_readers_on_the_fixture_without_text() -> None:
    mail = read_context("email", MAIL.read_bytes(), source_id="E1")
    chat = read_context("telegram", CHAT.read_bytes(), source_id="E2")
    assert mail is not None and chat is not None
    assert len(mail.records) == EXPECTED["exhibits"]["E1"]["n_source_records"]
    assert len(chat.records) == EXPECTED["exhibits"]["E2"]["n_source_records"]
    assert read_context("whatsapp", b"", source_id="E3") is None
    # The readers keep no body text in their output.
    dumped = repr(mail) + repr(chat)
    for phrase in ("Maintenance crew", "crew lead", "barrier looks bent", "Handover from"):
        assert phrase not in dumped
