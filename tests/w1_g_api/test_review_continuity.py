# ruff: noqa: F811  (pytest fixtures imported from test_review)
"""FF10: reversing review operations and named workspace views (`/review/ops/*/reverse`,
`/review/views`). The case is the Harbour Dispatch demo plus harbour_mixed, seeded through the
API (synthetic only); the fixtures come from test_review.py."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from .test_review import (  # noqa: F401  (fixtures)
    _bulk,
    _hashes,
    _items,
    _page,
    _rows,
    app,
    audit_path,
    case_id,
    cc,
    store_dir,
)

VIEW_NAME = "Synthetic view: gate log follow-ups"


def _state(cc: TestClient, case_id: str, artifact_id: str) -> dict[str, Any]:
    item: dict[str, Any] = cc.get(f"/v1/cases/{case_id}/review/items/{artifact_id}").json()["item"]
    return item


def _reverse(cc: TestClient, case_id: str, op_id: str) -> Any:
    return cc.post(f"/v1/cases/{case_id}/review/ops/{op_id}/reverse")


def test_reversing_a_mixed_state_operation_restores_each_item(
    cc: TestClient, case_id: str, store_dir: Path
) -> None:
    rows = _rows(cc, case_id)[:6]
    before_bytes = _hashes(store_dir, case_id)
    # Mixed earlier states: two follow-up, one not relevant, three unreviewed.
    _bulk(cc, case_id, {"action": "needs_follow_up", "items": _items(rows[:2])})
    _bulk(cc, case_id, {"action": "not_relevant", "items": _items(rows[2:3])})
    revs = [1, 1, 1, 0, 0, 0]
    items = [{"ref": r["ref"], "expected_rev": v} for r, v in zip(rows, revs, strict=True)]
    op = _bulk(cc, case_id, {"action": "reviewed", "items": items}).json()
    assert op["n_applied"] == 6
    assert all(_state(cc, case_id, r["artifact_id"])["state"] == "reviewed" for r in rows)

    listed = cc.get(f"/v1/cases/{case_id}/review/ops").json()["ops"]
    assert listed[0]["op_id"] == op["op_id"] and listed[0]["reversible"] is True
    assert listed[0]["file_ids"] == sorted({r["ref"]["file_id"] for r in rows})

    rev = _reverse(cc, case_id, op["op_id"])
    assert rev.status_code == 200, rev.text
    body = rev.json()
    assert body["action"] == "reverse" and body["reverses_op_id"] == op["op_id"]
    assert (body["n_applied"], body["n_conflict"], body["n_skipped"]) == (6, 0, 0)
    states = [_state(cc, case_id, r["artifact_id"])["state"] for r in rows]
    assert states == ["needs_follow_up", "needs_follow_up", "not_relevant", None, None, None]
    # Reversed once; the reversal itself can be reversed (redo).
    again = _reverse(cc, case_id, op["op_id"])
    assert again.status_code == 409 and again.json()["code"] == "op_already_reversed"
    ops = {o["op_id"]: o for o in cc.get(f"/v1/cases/{case_id}/review/ops").json()["ops"]}
    assert ops[op["op_id"]]["reversed_by"] == body["op_id"]
    redo = _reverse(cc, case_id, body["op_id"]).json()
    assert redo["n_applied"] == 6
    assert all(_state(cc, case_id, r["artifact_id"])["state"] == "reviewed" for r in rows)
    # The trail has the reversal with what it reversed (ids and counts only).
    hist = cc.get(f"/v1/cases/{case_id}/review/history").json()["entries"]
    assert hist[1]["action"] == "reverse" and hist[1]["reverses_op_id"] == op["op_id"]
    assert _hashes(store_dir, case_id) == before_bytes


def test_reversing_tag_and_bookmark_operations(cc: TestClient, case_id: str) -> None:
    rows = _rows(cc, case_id)[:4]
    first = _bulk(cc, case_id, {"action": "tag", "tag": "Gate", "items": _items(rows[:1])})
    tag_id = first.json()["results"][0]["item"]["tags"][0]["tag_id"]
    # Rows 0..3 tagged: row 0 already had it (a no-op, skipped on reversal).
    items = [{"ref": r["ref"], "expected_rev": 1 if i == 0 else 0} for i, r in enumerate(rows)]
    op = _bulk(cc, case_id, {"action": "tag", "tag": "gate", "items": items}).json()
    body = _reverse(cc, case_id, op["op_id"]).json()
    assert (body["n_applied"], body["n_skipped"]) == (3, 1)
    assert [x["status"] for x in body["results"]] == ["skipped", "applied", "applied", "applied"]
    tagged = _rows(cc, case_id, f"limit=200&tag_id={tag_id}")
    assert [r["artifact_id"] for r in tagged] == [rows[0]["artifact_id"]]
    ops = cc.get(f"/v1/cases/{case_id}/review/ops").json()["ops"]
    assert ops[1]["tag"] == "gate"  # a tag operation names its label (in the case only)

    # Untag, then reverse: the label comes back with its original spelling.
    un = _bulk(
        cc,
        case_id,
        {
            "action": "untag",
            "tag_id": tag_id,
            "items": [{"ref": rows[0]["ref"], "expected_rev": 1}],
        },
    ).json()
    assert _state(cc, case_id, rows[0]["artifact_id"])["tags"] == []
    _reverse(cc, case_id, un["op_id"])
    assert [t["tag"] for t in _state(cc, case_id, rows[0]["artifact_id"])["tags"]] == ["Gate"]

    marks = _bulk(cc, case_id, {"action": "bookmark", "items": _items(rows[2:4], rev=2)}).json()
    assert marks["n_applied"] == 2
    _reverse(cc, case_id, marks["op_id"])
    assert _page(cc, case_id, "limit=1")["review"]["n_bookmarked"] == 0


def test_concurrent_change_makes_a_partial_reversal(cc: TestClient, case_id: str) -> None:
    rows = _rows(cc, case_id)[:5]
    op = _bulk(cc, case_id, {"action": "reviewed", "items": _items(rows)}).json()
    # Another tab changes row 1 after the operation: its newer value is kept.
    _bulk(cc, case_id, {"action": "needs_follow_up", "items": _items(rows[1:2], rev=1)})
    body = _reverse(cc, case_id, op["op_id"]).json()
    assert (body["n_applied"], body["n_conflict"]) == (4, 1)
    res = body["results"][1]
    assert res["status"] == "conflict" and res["item"]["state"] == "needs_follow_up"
    assert _state(cc, case_id, rows[1]["artifact_id"])["state"] == "needs_follow_up"
    assert _state(cc, case_id, rows[0]["artifact_id"])["state"] is None


def test_a_reversal_reports_removed_exhibits_per_item(cc: TestClient, case_id: str) -> None:
    rows = _rows(cc, case_id)
    e10 = _rows(cc, case_id, "limit=10&file_id=E10")[:2]
    e1 = [r for r in rows if r["ref"]["file_id"] == "E1"][:2]
    op = _bulk(cc, case_id, {"action": "reviewed", "items": _items(e1 + e10)}).json()
    assert cc.delete(f"/v1/cases/{case_id}/files/E10").status_code == 204
    body = _reverse(cc, case_id, op["op_id"]).json()
    assert [x["status"] for x in body["results"]] == [
        "applied",
        "applied",
        "not_found",
        "not_found",
    ]
    assert body["n_not_found"] == 2


def test_an_operation_from_before_reversal_is_refused(
    cc: TestClient, case_id: str, store_dir: Path
) -> None:
    rows = _rows(cc, case_id)[:2]
    op = _bulk(cc, case_id, {"action": "reviewed", "items": _items(rows)}).json()
    db = sqlite3.connect(store_dir / case_id / "review" / "review.sqlite")
    db.execute("UPDATE ops SET undo_json = NULL")
    db.commit()
    db.close()
    r = _reverse(cc, case_id, op["op_id"])
    assert r.status_code == 409 and r.json()["code"] == "op_not_reversible"
    assert cc.get(f"/v1/cases/{case_id}/review/ops").json()["ops"][0]["reversible"] is False
    assert _reverse(cc, case_id, "0" * 32).status_code == 404


def _view_body(rows: list[dict[str, Any]], **extra: Any) -> dict[str, Any]:
    return {
        "name": VIEW_NAME,
        "location": "evidence?vw=files&f=E1,E10&rv=needs_follow_up",
        "refs": [r["ref"] for r in rows],
        "position": rows[-1]["ref"],
        **extra,
    }


def test_a_named_view_survives_a_restart_and_names_unavailable_refs(
    app: Callable[[], TestClient],
    cc: TestClient,
    case_id: str,
    audit_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    rows = _rows(cc, case_id)
    e1 = [r for r in rows if r["ref"]["file_id"] == "E1"][:2]
    e10 = _rows(cc, case_id, "limit=10&file_id=E10")[:1]
    made = cc.post(f"/v1/cases/{case_id}/review/views", json=_view_body(e1 + e10))
    assert made.status_code == 201, made.text
    view = made.json()
    assert [x["status"] for x in view["refs"]] == ["available"] * 3
    assert view["position"]["status"] == "available"
    # A fresh app over the same store (a restart) lists and reopens it.
    fresh = app()
    listed = fresh.get(f"/v1/cases/{case_id}/review/views").json()["views"]
    assert [(v["view_id"], v["name"], v["n_refs"]) for v in listed] == [
        (view["view_id"], VIEW_NAME, 3)
    ]
    # The last reviewed position moves without a revision change.
    moved = fresh.put(
        f"/v1/cases/{case_id}/review/views/{view['view_id']}/position", json={"ref": e1[0]["ref"]}
    ).json()
    assert moved["rev"] == 1 and moved["position"]["artifact_id"] == e1[0]["artifact_id"]
    # A removed exhibit: its refs stay listed, named as not in the case.
    assert fresh.delete(f"/v1/cases/{case_id}/files/E10").status_code == 204
    got = fresh.get(f"/v1/cases/{case_id}/review/views/{view['view_id']}").json()
    assert [x["status"] for x in got["refs"]] == ["available", "available", "not_in_case"]
    # A changed revision is named as such.
    stale = json.loads(json.dumps(e1[0]["ref"]))
    stale["parse_revision"] = "f" * 32
    upd = fresh.put(
        f"/v1/cases/{case_id}/review/views/{view['view_id']}",
        json=_view_body(e1[:1], refs=[stale], position=stale, expected_rev=1),
    ).json()
    assert upd["rev"] == 2
    assert upd["refs"][0]["status"] == "revision_changed"
    assert upd["position"]["status"] == "revision_changed"
    # The name never reaches the trail or a log.
    assert VIEW_NAME not in audit_path.read_text(encoding="utf-8")
    assert VIEW_NAME not in caplog.text
    events = [e["event"] for e in fresh.get(f"/v1/cases/{case_id}/history").json()["events"]]
    assert events.count("workspace_view_saved") == 2


def test_concurrent_view_edits_conflict(cc: TestClient, case_id: str) -> None:
    rows = _rows(cc, case_id)[:2]
    view = cc.post(f"/v1/cases/{case_id}/review/views", json=_view_body(rows)).json()
    url = f"/v1/cases/{case_id}/review/views/{view['view_id']}"
    a = cc.put(url, json=_view_body(rows[:1], expected_rev=1))
    assert a.status_code == 200
    b = cc.put(url, json=_view_body(rows, name="Other tab", expected_rev=1))
    assert b.status_code == 409 and b.json()["code"] == "view_conflict"
    gone = cc.delete(f"{url}?expected_rev=1")
    assert gone.status_code == 409
    assert cc.delete(f"{url}?expected_rev=2").status_code == 204
    after = cc.get(url)
    assert after.status_code == 404 and after.json()["code"] == "view_not_found"
    assert cc.get(f"/v1/cases/{case_id}/review/views").json()["views"] == []


def test_view_input_is_checked(cc: TestClient, case_id: str) -> None:
    rows = _rows(cc, case_id)[:1]
    url = f"/v1/cases/{case_id}/review/views"
    assert cc.post(url, json=_view_body(rows, name="a‮b")).status_code == 422
    assert cc.post(url, json=_view_body(rows, name="   ")).status_code == 422
    assert cc.post(url, json=_view_body(rows, location="evidence?q=some text")).status_code == 400
    other = json.loads(json.dumps(rows[0]["ref"]))
    other["case_id"] = "0" * 32
    r = cc.post(url, json=_view_body(rows, refs=[other]))
    assert r.status_code == 422 and r.json()["code"] == "ref_other_case"
