"""Optional 11: case-local entity mentions (extraction, review, links, filter, export).

The case holds the synthetic development chats of tests/fixtures/synthetic_only/entities: E1
(Discord shape) and E2 (Telegram shape), built by scripts/make_entities_fixture.py. Row `i` of
each chat is its `i`-th annotated message, so expected spans come from the annotations, never
from the API. Synthetic only.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from ryuzaki_api.audit import AuditLog
from ryuzaki_api.settings import Settings

from .conftest import FakeClock

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "tests" / "fixtures" / "synthetic_only" / "entities"
DEV = json.loads((FIX / "annotations-dev.json").read_text(encoding="utf-8"))["messages"]
CHATS = {
    "E1": ("E1-dispatch-room-discord.json", "discord"),
    "E2": ("E2-pilot-dm-telegram.json", "telegram"),
}
ROWS = {fid: [m for m in DEV if m["namespace"] == ns] for fid, (_name, ns) in CHATS.items()}
VALUES = sorted(
    {m["text"][g["start"] : g["end"]] for m in DEV for g in m["mentions"]}, key=len, reverse=True
)
"""Every annotated value: none may appear in an API answer, the trail or a log."""


@pytest.fixture
def store_dir(tmp_path: Path) -> Path:
    return tmp_path / "store"


@pytest.fixture
def audit_path(tmp_path: Path) -> Path:
    return tmp_path / "audit.jsonl"


@pytest.fixture
def app(
    make_client: Callable[..., TestClient], store_dir: Path, audit_path: Path, clock: FakeClock
) -> Callable[[], TestClient]:
    def factory() -> TestClient:
        return make_client(
            settings=Settings(cases_dir=store_dir), audit=AuditLog(clock, audit_path)
        )

    return factory


@pytest.fixture
def cc(app: Callable[[], TestClient]) -> TestClient:
    return app()


def _seed(cc: TestClient) -> str:
    r = cc.post("/v1/cases", json={"name": "Entity mentions (synthetic)"})
    assert r.status_code == 201, r.text
    cid: str = r.json()["case_id"]
    for fid, (name, _ns) in CHATS.items():
        files = {"file": (name, (FIX / name).read_bytes(), "application/json")}
        r = cc.post(f"/v1/cases/{cid}/files", files=files, data={"file_id": fid})
        assert r.status_code == 201, r.text
    return cid


@pytest.fixture
def case_id(cc: TestClient) -> str:
    return _seed(cc)


def _view(cc: TestClient, cid: str, fid: str, row: int) -> dict[str, Any]:
    r = cc.get(f"/v1/cases/{cid}/artifacts?file_id={fid}&limit=200")
    assert r.status_code == 200, r.text
    ref = next(x["ref"] for x in r.json()["rows"] if x["ref"]["locator"]["row_index"] == row)
    r = cc.post(f"/v1/cases/{cid}/artifacts/view", json={"ref": ref})
    assert r.status_code == 200, r.text
    view: dict[str, Any] = r.json()["message"]
    return view


def _mentions(cc: TestClient, cid: str, fid: str, row: int) -> tuple[dict[str, Any], list[Any]]:
    v = _view(cc, cid, fid, row)
    body = {"ref": v["event"]["ref"], "view_sha256": v["view_sha256"]}
    r = cc.post(f"/v1/cases/{cid}/entities/mentions", json=body)
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    assert not any(val in r.text for val in VALUES)
    return v, r.json()["mentions"]


def _review(cc: TestClient, cid: str, v: dict[str, Any], **body: Any) -> Any:
    return cc.post(
        f"/v1/cases/{cid}/entities/mentions/review", json={"ref": v["event"]["ref"], **body}
    )


def _ok(r: Any) -> dict[str, Any]:
    assert r.status_code in (200, 201), r.text
    out: dict[str, Any] = r.json()
    return out


def _utf16(text: str, cp: int) -> int:
    return cp + sum(1 for ch in text[:cp] if ord(ch) > 0xFFFF)


def _overview(cc: TestClient, cid: str) -> dict[str, Any]:
    return _ok(cc.get(f"/v1/cases/{cid}/entities"))


def _entity(cc: TestClient, cid: str, label: str, kind: str = "person") -> str:
    eid: str = _ok(cc.post(f"/v1/cases/{cid}/entities", json={"label": label, "kind": kind}))[
        "entity_id"
    ]
    return eid


# -- extraction ---------------------------------------------------------------------------------


def test_spans_match_the_annotations_with_utf16_bounds(cc: TestClient, case_id: str) -> None:
    for fid, msgs in ROWS.items():
        for row, ann in enumerate(msgs):
            v, got = _mentions(cc, case_id, fid, row)
            assert v["text"] == ann["text"]
            want = [g for g in ann["mentions"] if g["type"] in ("email", "handle")]
            assert [(m["span"]["start"], m["span"]["end"], m["type"]) for m in got] == [
                (g["start"], g["end"], g["type"]) for g in want
            ]
            for m, g in zip(got, want, strict=True):
                s = m["span"]
                assert (s["start_utf16"], s["end_utf16"]) == (
                    _utf16(ann["text"], g["start"]),
                    _utf16(ann["text"], g["end"]),
                )
                assert s["view"] == "parsed" and s["view_sha256"] == v["view_sha256"]
                assert m["mention"]["in_quote"] == g["quoted"]
                assert m["mention"]["provenance"] == {
                    "source": "extractor",
                    "extractor": "structured-mentions",
                    "extractor_version": "1",
                    "selection_scope": "message",
                }
                assert m["status"] == "candidate" and m["entity_id"] is None
                assert m["span_status"] == "resolved"
                ns = "email" if g["type"] == "email" else f"exhibit:{fid}"
                assert m["mention"]["namespace"] == ns


def test_a_changed_view_is_refused(cc: TestClient, case_id: str) -> None:
    v = _view(cc, case_id, "E1", 0)
    body = {"ref": v["event"]["ref"], "view_sha256": "0" * 64}
    r = cc.post(f"/v1/cases/{case_id}/entities/mentions", json=body)
    assert r.status_code == 409 and r.json()["code"] == "view_changed"


def test_extraction_links_nothing(cc: TestClient, case_id: str) -> None:
    ov = _overview(cc, case_id)
    assert ov["entities"] == []
    assert all(m["entity_id"] is None for m in ov["mentions"])
    # The two @sam mentions (one referent) and the two @tide_crew ones share a string group,
    # and that is all: neither is linked, and no group needs attention yet.
    assert ov["groups"] == []
    counts = {t["type"]: t["n_mentions"] for t in ov["types"]}
    gold = [g for m in DEV for g in m["mentions"]]
    assert counts["email"] == sum(1 for g in gold if g["type"] == "email")
    assert counts["handle"] == sum(1 for g in gold if g["type"] == "handle")
    assert counts["name"] == 0


# -- review ---------------------------------------------------------------------------------------


def test_confirm_retype_adjust_dismiss_and_undo(cc: TestClient, case_id: str) -> None:
    row = next(i for i, m in enumerate(ROWS["E1"]) if "@pilot_line" in m["text"])
    v, got = _mentions(cc, case_id, "E1", row)
    m = got[0]
    mid = m["mention"]["mention_id"]
    out = _ok(_review(cc, case_id, v, action="confirm", mention_id=mid, expected_rev=0))
    assert (out["status"], out["rev"]) == ("confirmed", 1)
    # A stale revision is refused.
    r = _review(cc, case_id, v, action="dismiss", mention_id=mid, expected_rev=0)
    assert r.status_code == 409 and r.json()["code"] == "mention_conflict"
    out = _ok(_review(cc, case_id, v, action="retype", mention_id=mid, type="name", expected_rev=1))
    assert out["type"] == "name" and out["mention"]["type"] == "handle"
    # Adjust: drop the "@" (UTF-16 offsets of the caller's view).
    s = m["span"]
    span = {"view_sha256": v["view_sha256"], "start_utf16": s["start_utf16"] + 1}
    span["end_utf16"] = s["end_utf16"]
    out = _ok(_review(cc, case_id, v, action="adjust", mention_id=mid, span=span, expected_rev=2))
    assert out["span"]["start"] == s["start"] + 1
    assert out["mention"]["span"] == s, "the extractor's record is never changed"
    out = _ok(_review(cc, case_id, v, action="dismiss", mention_id=mid, expected_rev=3))
    assert out["status"] == "dismissed"
    out = _ok(_review(cc, case_id, v, action="undo", mention_id=mid, expected_rev=4))
    assert out["status"] == "confirmed" and out["span"]["start"] == s["start"] + 1
    out = _ok(_review(cc, case_id, v, action="undo", mention_id=mid, expected_rev=5))
    assert out["span"] == s and out["type"] == "name"
    assert [h["action"] for h in out["history"]] == [
        "confirm",
        "retype",
        "adjust",
        "dismiss",
        "undo",
        "undo",
    ]
    assert out["history"][4]["undoes"] == out["history"][3]["op_id"]
    assert out["history"][5]["undoes"] == out["history"][2]["op_id"]


def test_spans_that_split_a_character_are_refused(cc: TestClient, case_id: str) -> None:
    row = next(i for i, m in enumerate(ROWS["E1"]) if "̈" in m["text"])
    v, got = _mentions(cc, case_id, "E1", row)
    text = v["text"]
    mark = text.index("̈")
    # The combining mark is inside the extracted handle (never split from its letter).
    assert got[0]["span"]["start"] < mark < got[0]["span"]["end"]
    for a, b, code in (
        (mark, mark + 3, "span_splits_character"),
        (got[0]["span"]["start"], mark, "span_splits_character"),
        (0, len(text) + 5, "span_out_of_range"),
        (4, 5, "span_empty"),
    ):
        span = {"view_sha256": v["view_sha256"], "start_utf16": a, "end_utf16": b}
        r = _review(cc, case_id, v, action="add", type="name", span=span)
        assert r.status_code == 422 and r.json()["code"] == code, (a, b)
    # Inside a surrogate pair (the emoji of another message).
    erow = next(i for i, m in enumerate(ROWS["E1"]) if "\U0001f4e7" in m["text"])
    ev = _view(cc, case_id, "E1", erow)
    span = {"view_sha256": ev["view_sha256"], "start_utf16": 1, "end_utf16": 6}
    r = _review(cc, case_id, ev, action="add", type="other", span=span)
    assert r.status_code == 422 and r.json()["code"] == "span_out_of_range"


def test_examiner_marks_a_name(cc: TestClient, case_id: str) -> None:
    row = next(i for i, m in enumerate(ROWS["E1"]) if m["text"].startswith("Sam from"))
    v = _view(cc, case_id, "E1", row)
    span = {"view_sha256": v["view_sha256"], "start_utf16": 0, "end_utf16": 3}
    out = _ok(_review(cc, case_id, v, action="add", type="name", span=span))
    assert out["status"] == "confirmed" and out["type"] == "name"
    assert out["mention"]["provenance"] == {
        "source": "examiner",
        "selection_scope": "message",
        "extractor": None,
        "extractor_version": None,
    }
    r = _review(cc, case_id, v, action="add", type="name", span=span)
    assert r.status_code == 409 and r.json()["code"] == "mention_exists"
    _, got = _mentions(cc, case_id, "E1", row)
    assert [m["mention"]["mention_id"] for m in got] == [out["mention"]["mention_id"]]
    # An examiner's first mark can't be undone (dismiss it instead).
    mid = out["mention"]["mention_id"]
    r = _review(cc, case_id, v, action="undo", mention_id=mid, expected_rev=1)
    assert r.status_code == 409 and r.json()["code"] == "nothing_to_undo"


# -- entities, links, collisions -----------------------------------------------------------------


def _handle_rows(fid: str, handle: str) -> list[int]:
    return [i for i, m in enumerate(ROWS[fid]) if handle in m["text"]]


def test_links_are_explicit_and_collisions_are_shown(cc: TestClient, case_id: str) -> None:
    a = _entity(cc, case_id, "Tide crew lead")
    b = _entity(cc, case_id, "Tide crew radio")
    r1, r2 = _handle_rows("E1", "@tide_crew")
    v1, m1 = _mentions(cc, case_id, "E1", r1)
    tide1 = next(m for m in m1 if m["type"] == "handle")
    out = _ok(
        _review(
            cc,
            case_id,
            v1,
            action="link",
            mention_id=tide1["mention"]["mention_id"],
            entity_id=a,
            expected_rev=0,
        )
    )
    assert out["entity_id"] == a and out["status"] == "confirmed"
    # The other @tide_crew is NOT linked by the shared string: the group shows it.
    assert out["group"]["n_mentions"] == 2 and out["group"]["n_unlinked"] == 1
    ov = _overview(cc, case_id)
    [g] = ov["groups"]
    assert g["entity_ids"] == [a] and g["n_unlinked"] == 1
    # Linking the second one to ANOTHER entity is allowed and shown as a collision.
    v2, m2 = _mentions(cc, case_id, "E1", r2)
    tide2 = next(m for m in m2 if m["type"] == "handle")
    _ok(
        _review(
            cc,
            case_id,
            v2,
            action="link",
            mention_id=tide2["mention"]["mention_id"],
            entity_id=b,
            expected_rev=0,
        )
    )
    ov = _overview(cc, case_id)
    [g] = ov["groups"]
    assert g["entity_ids"] == sorted([a, b]) and g["n_unlinked"] == 0
    ents = {e["entity_id"]: e for e in ov["entities"]}
    assert [x["mention_id"] for x in ents[a]["links"]] == [tide1["mention"]["mention_id"]]
    assert ents[a]["links"][0]["assertion"] == "refers_to"
    assert ents[a]["links"][0]["artifact_id"] == tide1["artifact_id"]
    # Unlink, then undo the unlink.
    mid = tide1["mention"]["mention_id"]
    out = _ok(_review(cc, case_id, v1, action="unlink", mention_id=mid, expected_rev=1))
    assert out["entity_id"] is None
    out = _ok(_review(cc, case_id, v1, action="undo", mention_id=mid, expected_rev=2))
    assert out["entity_id"] == a
    r = _review(cc, case_id, v1, action="link", mention_id=mid, entity_id="f" * 32, expected_rev=3)
    assert r.status_code == 404 and r.json()["code"] == "entity_not_found"


def test_one_string_in_two_exhibits_is_two_namespaces(cc: TestClient, case_id: str) -> None:
    # "Sam" marked as a name in E1 (one person) and in E2 (another): one string group over two
    # exhibit namespaces, shown as needing attention, and nothing is linked.
    row = next(i for i, m in enumerate(ROWS["E1"]) if m["text"].startswith("Sam from"))
    v = _view(cc, case_id, "E1", row)
    span = {"view_sha256": v["view_sha256"], "start_utf16": 0, "end_utf16": 3}
    first = _ok(_review(cc, case_id, v, action="add", type="name", span=span))
    assert first["group"]["n_namespaces"] == 1
    erow = _handle_rows("E2", "Sam here")[0]
    ev = _view(cc, case_id, "E2", erow)
    span = {"view_sha256": ev["view_sha256"], "start_utf16": 0, "end_utf16": 3}
    second = _ok(_review(cc, case_id, ev, action="add", type="name", span=span))
    assert second["group"]["group_id"] == first["group"]["group_id"]
    assert second["group"]["n_namespaces"] == 2 and second["group"]["entity_ids"] == []
    [g] = _overview(cc, case_id)["groups"]
    assert g["group_id"] == first["group"]["group_id"] and g["n_unlinked"] == 2


def test_the_table_filters_by_type_entity_and_group(cc: TestClient, case_id: str) -> None:
    def ids(q: str) -> set[int]:
        r = cc.get(f"/v1/cases/{case_id}/artifacts?file_id=E1&limit=200&mention={q}")
        assert r.status_code == 200, r.text
        return {x["ref"]["locator"]["row_index"] for x in r.json()["rows"]}

    want = {i for i, m in enumerate(ROWS["E1"]) if any(g["type"] == "email" for g in m["mentions"])}
    assert ids("email") == want
    eid = _entity(cc, case_id, "Desk")
    v, got = _mentions(cc, case_id, "E1", 0)
    _ok(
        _review(
            cc,
            case_id,
            v,
            action="link",
            mention_id=got[0]["mention"]["mention_id"],
            entity_id=eid,
            expected_rev=0,
        )
    )
    assert ids(f"e.{eid}") == {0}
    r1, r2 = _handle_rows("E1", "@tide_crew")
    _, m1 = _mentions(cc, case_id, "E1", r1)
    gid = next(m for m in m1 if m["type"] == "handle")["group"]["group_id"]
    assert ids(f"g.{gid}") == {r1, r2}
    bad = cc.get(f"/v1/cases/{case_id}/artifacts?mention=phone")
    assert bad.status_code == 400
    # A dismissed mention no longer counts.
    _ok(
        _review(
            cc,
            case_id,
            v,
            action="dismiss",
            mention_id=got[0]["mention"]["mention_id"],
            expected_rev=1,
        )
    )
    assert 0 not in ids("email") and ids(f"e.{eid}") == set()


def test_a_range_inside_a_mention_filter_covers_its_rows_only(cc: TestClient, case_id: str) -> None:
    page = _ok(cc.get(f"/v1/cases/{case_id}/artifacts?limit=200&mention=email"))
    rows = page["rows"]
    body = {
        "action": "reviewed",
        "range": {
            "anchor_id": rows[0]["artifact_id"],
            "focus_id": rows[-1]["artifact_id"],
            "scope": {"mention": "email"},
            "snapshot_id": page["snapshot"]["snapshot_id"],
        },
    }
    out = _ok(cc.post(f"/v1/cases/{case_id}/review/bulk", json=body))
    applied = {x["artifact_id"] for x in out["results"] if x["status"] == "applied"}
    assert applied == {r["artifact_id"] for r in rows}


# -- case isolation, reopening, deletion ---------------------------------------------------------


def test_cases_are_isolated(cc: TestClient, case_id: str) -> None:
    other = _seed(cc)
    v, got = _mentions(cc, case_id, "E1", 0)
    _, got_other = _mentions(cc, other, "E1", 0)
    assert got[0]["mention"]["mention_id"] != got_other[0]["mention"]["mention_id"]
    mid = got[0]["mention"]["mention_id"]
    _ok(_review(cc, case_id, v, action="confirm", mention_id=mid, expected_rev=0))
    assert _mentions(cc, other, "E1", 0)[1][0]["status"] == "candidate"
    # A ref of one case is refused in the other, without looking it up.
    r = cc.post(
        f"/v1/cases/{other}/entities/mentions/review",
        json={"ref": v["event"]["ref"], "action": "confirm", "mention_id": mid},
    )
    assert r.status_code == 422 and r.json()["code"] == "ref_other_case"
    eid = _entity(cc, case_id, "Desk")
    ov = cc.post(
        f"/v1/cases/{other}/entities/mentions/review",
        json={
            "ref": _view(cc, other, "E1", 0)["event"]["ref"],
            "action": "link",
            "mention_id": got_other[0]["mention"]["mention_id"],
            "entity_id": eid,
        },
    )
    assert ov.status_code == 404 and ov.json()["code"] == "entity_not_found"


def test_reviews_survive_a_reopened_app(app: Callable[[], TestClient], case_id: str) -> None:
    cc = app()
    v, got = _mentions(cc, case_id, "E1", 0)
    mid = got[0]["mention"]["mention_id"]
    eid = _entity(cc, case_id, "Desk")
    _ok(_review(cc, case_id, v, action="link", mention_id=mid, entity_id=eid, expected_rev=0))
    again = app()
    _, got2 = _mentions(again, case_id, "E1", 0)
    assert got2[0]["mention"]["mention_id"] == mid and got2[0]["entity_id"] == eid
    assert _overview(again, case_id)["entities"][0]["links"][0]["mention_id"] == mid


def test_deleting_an_exhibit_deletes_its_mentions_and_links(
    cc: TestClient, case_id: str, store_dir: Path
) -> None:
    eid = _entity(cc, case_id, "Desk")
    v, got = _mentions(cc, case_id, "E1", 0)
    _ok(
        _review(
            cc,
            case_id,
            v,
            action="link",
            mention_id=got[0]["mention"]["mention_id"],
            entity_id=eid,
            expected_rev=0,
        )
    )
    kept = store_dir / case_id / "derivatives" / "entities" / "E1" / "mentions.json"
    assert kept.exists()
    assert cc.delete(f"/v1/cases/{case_id}/files/E1").status_code == 204
    assert not kept.parent.exists()
    ov = _overview(cc, case_id)
    assert all(m["mention"]["ref"]["file_id"] == "E2" for m in ov["mentions"])
    assert ov["entities"][0]["links"] == []
    assert cc.delete(f"/v1/cases/{case_id}").status_code == 204
    assert not (store_dir / case_id).exists()


def test_an_unresolved_span_is_not_grouped(cc: TestClient, case_id: str, store_dir: Path) -> None:
    row = next(i for i, m in enumerate(ROWS["E1"]) if m["text"].startswith("Sam from"))
    v = _view(cc, case_id, "E1", row)
    span = {"view_sha256": v["view_sha256"], "start_utf16": 0, "end_utf16": 3}
    mid = _ok(_review(cc, case_id, v, action="add", type="name", span=span))["mention"][
        "mention_id"
    ]
    path = store_dir / case_id / "derivatives" / "entities" / "E1" / "mentions.json"
    recs = json.loads(path.read_text(encoding="utf-8"))
    # A record bound to another view of the row (as after a reader change): never drawn.
    recs[mid]["mention"]["span"]["view_sha256"] = "1" * 64
    recs[mid]["ops"][0]["span"]["view_sha256"] = "1" * 64
    path.write_text(json.dumps(recs), encoding="utf-8")
    ov = _overview(cc, case_id)
    m = next(x for x in ov["mentions"] if x["mention"]["mention_id"] == mid)
    assert m["span_status"] == "unresolved" and m["group"] is None


# -- export and leakage --------------------------------------------------------------------------


def test_export_holds_refs_and_provenance_and_values_only_when_selected(
    cc: TestClient, case_id: str, audit_path: Path
) -> None:
    eid = _entity(cc, case_id, "Desk supervisor")
    v, got = _mentions(cc, case_id, "E1", 0)
    mid = got[0]["mention"]["mention_id"]
    _ok(_review(cc, case_id, v, action="link", mention_id=mid, entity_id=eid, expected_rev=0))
    r = cc.post(f"/v1/cases/{case_id}/entities/export", json={})
    doc = _ok(r)
    assert not any(val in r.text for val in VALUES) and "Desk supervisor" not in r.text
    assert doc["method"]["extractor"] == "structured-mentions" and doc["includes"] == []
    assert all("value" not in m for m in doc["mentions"])
    assert doc["entities"][0]["links"][0]["mention_id"] == mid
    r = cc.post(f"/v1/cases/{case_id}/entities/export", json={"include_values": True})
    assert r.status_code == 400
    r = cc.post(
        f"/v1/cases/{case_id}/entities/export",
        json={"include_values": True, "include_labels": True, "mention_ids": [mid]},
    )
    doc = _ok(r)
    value = v["text"][got[0]["span"]["start"] : got[0]["span"]["end"]]
    assert [m["value"] for m in doc["mentions"]] == [value]
    assert doc["entities"][0]["label"] == "Desk supervisor"
    assert doc["includes"] == ["mention_values", "entity_labels"]
    trail = [json.loads(x) for x in audit_path.read_text(encoding="utf-8").splitlines()]
    exports = [e for e in trail if e["event"] == "case_exported"]
    assert [e["contains_message_text"] for e in exports] == [False, True]
    assert exports[1]["n_items"] == 1


def test_no_value_or_label_reaches_the_trail_or_logs(
    cc: TestClient, case_id: str, audit_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    eid = _entity(cc, case_id, "Harbour desk supervisor")
    for fid, msgs in ROWS.items():
        for row in range(len(msgs)):
            v, got = _mentions(cc, case_id, fid, row)
            for m in got:
                _ok(
                    _review(
                        cc,
                        case_id,
                        v,
                        action="link",
                        mention_id=m["mention"]["mention_id"],
                        entity_id=eid,
                        expected_rev=0,
                    )
                )
    _ok(cc.post(f"/v1/cases/{case_id}/entities/export", json={}))
    trail = audit_path.read_text(encoding="utf-8")
    events = [json.loads(x)["event"] for x in trail.splitlines()]
    assert "entity_saved" in events and "entity_mention_reviewed" in events
    hist = _ok(cc.get(f"/v1/cases/{case_id}/history"))
    assert any(e.get("mention_id") for e in hist["events"])
    for blob in (trail, caplog.text, json.dumps(hist)):
        assert "Harbour desk supervisor" not in blob
        assert not any(val in blob for val in VALUES)
