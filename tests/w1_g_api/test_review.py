"""RP05: review state and annotations (`/review/*` and the artifact table's review filter).

The case is the Harbour Dispatch demo (E1-E6) plus harbour_mixed (E7 PNG, E8 door log, E9
unsupported, E10 chat), seeded through the API. Synthetic only.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import logging
import sqlite3
import stat
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from fastapi.testclient import TestClient
from textstyle_api.audit import AuditLog
from textstyle_api.settings import Settings

from .conftest import FakeClock

ROOT = Path(__file__).resolve().parents[2]


def _script(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


SEED = _script("seed_demo_case")
NOTE = "Synthetic examiner note: the gate log line matches the dispatch."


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


@pytest.fixture
def case_id(cc: TestClient) -> str:
    cid: str = SEED.seed_case(cc)
    SEED.seed_mixed(cc, cid)
    return cid


def _page(cc: TestClient, case_id: str, query: str = "") -> dict[str, Any]:
    r = cc.get(f"/v1/cases/{case_id}/artifacts?{query}")
    assert r.status_code == 200, r.text
    body: dict[str, Any] = r.json()
    return body


def _rows(cc: TestClient, case_id: str, query: str = "limit=200") -> list[dict[str, Any]]:
    return list(_page(cc, case_id, query)["rows"])


def _bulk(cc: TestClient, case_id: str, body: dict[str, Any]) -> Any:
    return cc.post(f"/v1/cases/{case_id}/review/bulk", json=body)


def _items(rows: list[dict[str, Any]], rev: int = 0) -> list[dict[str, Any]]:
    return [{"ref": r["ref"], "expected_rev": rev} for r in rows]


def _hashes(store_dir: Path, case_id: str) -> dict[str, str]:
    d = store_dir / case_id
    out = {
        str(p.relative_to(d)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted((d / "files").iterdir())
    }
    out["case.json"] = hashlib.sha256((d / "case.json").read_bytes()).hexdigest()
    return out


def _review_events(cc: TestClient, case_id: str) -> list[dict[str, Any]]:
    events = cc.get(f"/v1/cases/{case_id}/history").json()["events"]
    return [e for e in events if str(e["event"]).startswith("review_")]


def test_bulk_items_apply_in_one_operation_and_are_listed(cc: TestClient, case_id: str) -> None:
    rows = _rows(cc, case_id)[2:40]
    r = _bulk(cc, case_id, {"action": "reviewed", "items": _items(rows)})
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["n_requested"], body["n_applied"], body["n_conflict"]) == (38, 38, 0)
    assert all(x["status"] == "applied" and x["rev"] == 1 for x in body["results"])
    page = _page(cc, case_id, "limit=200")
    review = page["review"]
    assert review["states"]["reviewed"] == 38
    assert review["states"]["unreviewed"] == review["n_rows"] - 38
    assert {i["artifact_id"] for i in review["items"]} == {x["artifact_id"] for x in rows}
    [event] = _review_events(cc, case_id)
    assert event["event"] == "review_bulk_applied"
    assert event["op_id"] == body["op_id"] and event["n_applied"] == 38
    assert event["selection_sha256"] == body["selection_sha256"]


def test_bulk_is_bounded(cc: TestClient, case_id: str) -> None:
    rows = _rows(cc, case_id)
    too_many = _items(rows[:1]) * 501
    assert _bulk(cc, case_id, {"action": "reviewed", "items": too_many}).status_code == 400
    assert _bulk(cc, case_id, {"action": "reviewed", "items": []}).status_code == 400
    both = {"action": "reviewed", "items": _items(rows[:1]), "range": None}
    assert _bulk(cc, case_id, both).status_code == 200
    assert _bulk(cc, case_id, {"action": "reviewed"}).status_code == 400
    assert _bulk(cc, case_id, {"action": "tag", "items": _items(rows[:1])}).status_code == 400


def test_range_is_resolved_on_the_server_across_unloaded_pages(
    cc: TestClient, case_id: str
) -> None:
    first = _page(cc, case_id, "limit=5")
    snapshot = first["snapshot"]["snapshot_id"]
    everything = _rows(cc, case_id, "limit=200")
    anchor, focus = first["rows"][2], everything[149]
    r = _bulk(
        cc,
        case_id,
        {
            "action": "needs_follow_up",
            "range": {
                "anchor_id": focus["artifact_id"],
                "focus_id": anchor["artifact_id"],
                "scope": {},
                "snapshot_id": snapshot,
            },
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert [x["artifact_id"] for x in body["results"]] == [
        x["artifact_id"] for x in everything[2:150]
    ]
    assert body["n_applied"] == 148
    # A range is pinned to its snapshot and its rows must be in the selection.
    stale = {
        "action": "reviewed",
        "range": {
            "anchor_id": anchor["artifact_id"],
            "focus_id": focus["artifact_id"],
            "scope": {},
            "snapshot_id": "0" * 32,
        },
    }
    assert _bulk(cc, case_id, stale).json()["code"] == "snapshot_changed"
    outside = {
        "action": "reviewed",
        "range": {
            "anchor_id": anchor["artifact_id"],
            "focus_id": focus["artifact_id"],
            "scope": {"kinds": ["record"]},
            "snapshot_id": snapshot,
        },
    }
    assert _bulk(cc, case_id, outside).json()["code"] == "range_not_found"


def test_range_follows_the_review_filter_in_force(cc: TestClient, case_id: str) -> None:
    rows = _rows(cc, case_id)
    snapshot = _page(cc, case_id, "limit=1")["snapshot"]["snapshot_id"]
    _bulk(cc, case_id, {"action": "reviewed", "items": _items(rows[1:3])})
    r = _bulk(
        cc,
        case_id,
        {
            "action": "not_relevant",
            "range": {
                "anchor_id": rows[0]["artifact_id"],
                "focus_id": rows[5]["artifact_id"],
                "scope": {"review_states": ["unreviewed"]},
                "snapshot_id": snapshot,
            },
        },
    )
    got = [x["artifact_id"] for x in r.json()["results"]]
    assert got == [rows[i]["artifact_id"] for i in (0, 3, 4, 5)]


def test_reopening_an_operation_gives_the_same_selection_and_its_history(
    app: Callable[[], TestClient], case_id: str
) -> None:
    cc = app()
    rows = _rows(cc, case_id)[2:40]
    op = _bulk(cc, case_id, {"action": "reviewed", "items": _items(rows)}).json()
    fresh = app()
    got = fresh.get(f"/v1/cases/{case_id}/review/ops/{op['op_id']}")
    assert got.status_code == 200
    reopened = got.json()
    assert [i["artifact_id"] for i in reopened["items"]] == [r["artifact_id"] for r in rows]
    assert [i["ref"] for i in reopened["items"]] == [r["ref"] for r in rows]
    assert all(i["status"] == "applied" and i["current"]["rev"] == 1 for i in reopened["items"])
    assert reopened["selection_sha256"] == op["selection_sha256"]
    hist = fresh.get(f"/v1/cases/{case_id}/review/history").json()["entries"]
    assert [(e["event"], e["op_id"]) for e in hist] == [("review_bulk_applied", op["op_id"])]
    one = rows[0]["artifact_id"]
    mine = fresh.get(f"/v1/cases/{case_id}/review/history?artifact_id={one}").json()["entries"]
    assert [e["op_id"] for e in mine] == [op["op_id"]]
    other = _rows(cc, case_id)[100]["artifact_id"]
    assert fresh.get(f"/v1/cases/{case_id}/review/history?artifact_id={other}").json() == {
        "entries": []
    }
    assert fresh.get(f"/v1/cases/{case_id}/review/ops/{'a' * 32}").status_code == 404


def test_a_stale_update_is_rejected(cc: TestClient, case_id: str) -> None:
    rows = _rows(cc, case_id)[:5]
    # Tab B changes item 2; tab A, which read every item at rev 0, then edits all five.
    single = _bulk(cc, case_id, {"action": "needs_follow_up", "items": _items(rows[2:3])})
    assert single.json()["results"][0]["rev"] == 1
    r = _bulk(cc, case_id, {"action": "reviewed", "items": _items(rows)})
    body = r.json()
    assert (body["n_applied"], body["n_conflict"]) == (4, 1)
    conflict = body["results"][2]
    assert conflict["status"] == "conflict" and conflict["rev"] == 1
    assert conflict["item"]["state"] == "needs_follow_up"
    # A stale single update is 409 and changes nothing.
    again = _bulk(cc, case_id, {"action": "not_relevant", "items": _items(rows[2:3])})
    assert again.status_code == 409 and again.json()["code"] == "review_conflict"
    detail = cc.get(f"/v1/cases/{case_id}/review/items/{rows[2]['artifact_id']}").json()
    assert detail["item"]["state"] == "needs_follow_up" and detail["item"]["rev"] == 1
    ok = _bulk(cc, case_id, {"action": "not_relevant", "items": _items(rows[2:3], rev=1)})
    assert ok.json()["results"][0]["item"]["state"] == "not_relevant"


def test_changed_and_unknown_items_are_listed_per_item(cc: TestClient, case_id: str) -> None:
    rows = _rows(cc, case_id)[:3]
    changed = json.loads(json.dumps(rows[1]["ref"]))
    changed["parse_revision"] = "f" * 32
    unknown = json.loads(json.dumps(rows[2]["ref"]))
    unknown["locator"]["row_index"] = 9_999_999
    items = [
        {"ref": rows[0]["ref"], "expected_rev": 0},
        {"ref": changed, "expected_rev": 0},
        {"ref": unknown, "expected_rev": 0},
    ]
    body = _bulk(cc, case_id, {"action": "reviewed", "items": items}).json()
    assert [x["status"] for x in body["results"]] == [
        "applied",
        "revision_incompatible",
        "not_found",
    ]
    assert (body["n_revision_incompatible"], body["n_not_found"]) == (1, 1)
    other = json.loads(json.dumps(rows[0]["ref"]))
    other["case_id"] = "0" * 32
    r = _bulk(cc, case_id, {"action": "reviewed", "items": [{"ref": other, "expected_rev": 0}]})
    assert r.status_code == 422 and r.json()["code"] == "ref_other_case"


def test_tags_bookmarks_and_the_review_filter(cc: TestClient, case_id: str) -> None:
    rows = _rows(cc, case_id)
    tagged = _bulk(cc, case_id, {"action": "tag", "tag": "  Gate  log ", "items": _items(rows[:4])})
    tag = tagged.json()["results"][0]["item"]["tags"][0]
    assert tag["tag"] == "Gate log"
    _bulk(cc, case_id, {"action": "tag", "tag": "gate LOG", "items": _items(rows[:1], rev=1)})
    _bulk(cc, case_id, {"action": "bookmark", "items": _items(rows[3:6], rev=0)[1:]})
    _bulk(cc, case_id, {"action": "bookmark", "items": _items(rows[3:4], rev=1)})
    facets = _page(cc, case_id, "limit=1")["review"]
    assert facets["tags"] == [{"tag_id": tag["tag_id"], "tag": "Gate log", "n_rows": 4}]
    assert facets["n_bookmarked"] == 3
    by_tag = _rows(cc, case_id, f"limit=200&tag_id={tag['tag_id']}")
    assert [r["artifact_id"] for r in by_tag] == [r["artifact_id"] for r in rows[:4]]
    marked = _rows(cc, case_id, "limit=200&bookmarked=true")
    assert [r["artifact_id"] for r in marked] == [r["artifact_id"] for r in rows[3:6]]
    _bulk(
        cc,
        case_id,
        {"action": "untag", "tag_id": tag["tag_id"], "items": _items(rows[1:2], rev=1)},
    )
    assert len(_rows(cc, case_id, f"limit=200&tag_id={tag['tag_id']}")) == 3
    # The review filter binds the cursor.
    page = _page(cc, case_id, "limit=2&review_state=unreviewed")
    assert page["next_cursor"]
    wrong = cc.get(f"/v1/cases/{case_id}/artifacts?limit=2&cursor={page['next_cursor']}")
    assert wrong.json()["code"] == "cursor_mismatch"
    bad = _bulk(cc, case_id, {"action": "tag", "tag": "a‮b", "items": _items(rows[:1])})
    assert bad.status_code == 422


def test_notes_anchor_to_an_image_region_with_their_own_revision(
    cc: TestClient, case_id: str, caplog: pytest.LogCaptureFixture, audit_path: Path
) -> None:
    caplog.set_level(logging.DEBUG)
    image = _rows(cc, case_id, "limit=200&kind=image")[0]
    w, h = image["dimensions"]["width"], image["dimensions"]["height"]
    region = {"points": [{"x": 10, "y": 10}, {"x": 60, "y": 10}, {"x": 60, "y": 40}]}
    ref = {**image["ref"], "locator": {"kind": "image", "region": region}}
    r = cc.post(f"/v1/cases/{case_id}/review/notes", json={"anchor": {"ref": ref}, "body": NOTE})
    assert r.status_code == 201, r.text
    note = r.json()
    assert note["artifact_id"] == image["artifact_id"] and note["rev"] == 1
    assert note["anchor"]["ref"]["locator"]["region"] == region and not note["stale"]
    outside = {
        **ref,
        "locator": {
            "kind": "image",
            "region": {"points": [{"x": 0, "y": 0}, {"x": w + 1, "y": 0}, {"x": 0, "y": h}]},
        },
    }
    bad = cc.post(
        f"/v1/cases/{case_id}/review/notes", json={"anchor": {"ref": outside}, "body": NOTE}
    )
    assert bad.status_code == 404
    detail = cc.get(f"/v1/cases/{case_id}/review/items/{image['artifact_id']}").json()
    assert [n["note_id"] for n in detail["notes"]] == [note["note_id"]]
    assert detail["item"]["n_notes"] == 1
    path = f"/v1/cases/{case_id}/review/notes/{note['note_id']}"
    upd = cc.put(path, json={"body": NOTE + " (2)", "expected_rev": 1})
    assert upd.status_code == 200 and upd.json()["rev"] == 2
    stale = cc.put(path, json={"body": "x", "expected_rev": 1})
    assert stale.status_code == 409 and stale.json()["code"] == "note_conflict"
    assert cc.delete(f"{path}?expected_rev=1").status_code == 409
    assert cc.delete(f"{path}?expected_rev=2").status_code == 204
    assert cc.get(f"/v1/cases/{case_id}/review/items/{image['artifact_id']}").json()["notes"] == []
    events = [e["event"] for e in _review_events(cc, case_id)]
    assert events == ["review_note_saved", "review_note_saved", "review_note_deleted"]
    trail = audit_path.read_text(encoding="utf-8")
    assert "Synthetic examiner note" not in trail and "Synthetic examiner note" not in caplog.text


def test_a_text_span_anchors_a_message_only(cc: TestClient, case_id: str) -> None:
    msg = _rows(cc, case_id, "limit=1&kind=message")[0]
    image = _rows(cc, case_id, "limit=1&kind=image")[0]
    span = {"view_sha256": "a" * 64, "start": 0, "end": 4}
    ok = cc.post(
        f"/v1/cases/{case_id}/review/notes",
        json={"anchor": {"ref": msg["ref"], "span": span}, "body": NOTE},
    )
    assert ok.status_code == 201 and ok.json()["anchor"]["span"] == span
    bad = cc.post(
        f"/v1/cases/{case_id}/review/notes",
        json={"anchor": {"ref": image["ref"], "span": span}, "body": NOTE},
    )
    assert bad.status_code == 400


def test_review_never_changes_bytes_or_manifest(
    cc: TestClient, case_id: str, store_dir: Path
) -> None:
    before = _hashes(store_dir, case_id)
    manifest = cc.get(f"/v1/cases/{case_id}/manifest").json()
    snapshot = _page(cc, case_id, "limit=1")["snapshot"]
    rows = _rows(cc, case_id)
    _bulk(cc, case_id, {"action": "reviewed", "items": _items(rows[:100])})
    _bulk(cc, case_id, {"action": "tag", "tag": "checked", "items": _items(rows[:10], rev=1)})
    image = _rows(cc, case_id, "limit=1&kind=image")[0]
    cc.post(
        f"/v1/cases/{case_id}/review/notes", json={"anchor": {"ref": image["ref"]}, "body": NOTE}
    )
    assert _hashes(store_dir, case_id) == before
    assert cc.get(f"/v1/cases/{case_id}/manifest").json() == manifest
    assert _page(cc, case_id, "limit=1")["snapshot"] == snapshot
    db = store_dir / case_id / "review" / "review.sqlite"
    assert stat.S_IMODE(db.stat().st_mode) == 0o600
    tables = {r[0] for r in sqlite3.connect(db).execute("SELECT name FROM sqlite_master")}
    assert {"items", "tags", "bookmarks", "notes", "ops"} <= tables


def test_failed_audit_rolls_back(
    cc: TestClient, case_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = _rows(cc, case_id)[:3]
    store = cc.app.state.cases  # type: ignore[attr-defined]

    def fail(*_a: Any, **_k: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(store, "record", fail)
    r = _bulk(cc, case_id, {"action": "reviewed", "items": _items(rows)})
    assert r.status_code == 500
    monkeypatch.undo()
    assert _page(cc, case_id, "limit=1")["review"]["states"]["reviewed"] == 0
    assert cc.get(f"/v1/cases/{case_id}/review/history").json()["entries"] == []


def test_file_tags_and_case_notes_keep_working(cc: TestClient, case_id: str) -> None:
    r = cc.put(f"/v1/cases/{case_id}/files/E1/tags", json={"tags": ["disputed"]})
    assert r.status_code == 200 and r.json()["tags"] == ["disputed"]
    _bulk(cc, case_id, {"action": "reviewed", "items": _items(_rows(cc, case_id)[:2])})
    assert cc.get(f"/v1/cases/{case_id}").json()["files"][0]["tags"] == ["disputed"]


def test_deleting_the_case_removes_the_review_database(
    cc: TestClient, case_id: str, store_dir: Path
) -> None:
    first = _rows(cc, case_id)[:2]
    ref0 = first[0]["ref"]
    _bulk(cc, case_id, {"action": "reviewed", "items": _items(first)})
    assert (store_dir / case_id / "review" / "review.sqlite").exists()
    assert cc.delete(f"/v1/cases/{case_id}").status_code == 204
    assert not (store_dir / case_id).exists()
    rows = [{"ref": {**ref0, "case_id": case_id}, "expected_rev": 0}]
    assert _bulk(cc, case_id, {"action": "reviewed", "items": rows}).status_code == 404
    assert not (store_dir / case_id).exists()


SEARCH_QUERY: str = json.loads(
    (ROOT / "tests/fixtures/synthetic_only/harbour_mixed/search_expected.json").read_text(
        encoding="utf-8"
    )
)["queries"]["S1-literal"]["query"]


def _search_id(cc: TestClient, case_id: str) -> str:
    r = cc.post(f"/v1/cases/{case_id}/search", json={"query": SEARCH_QUERY})
    assert r.status_code == 200
    sid: str = r.json()["search_id"]
    return sid


def test_a_bookmark_from_search_results_keeps_its_breadcrumb(
    cc: TestClient, case_id: str, audit_path: Path
) -> None:
    sid = _search_id(cc, case_id)
    hits = _rows(cc, case_id, f"limit=200&search_id={sid}")
    assert len(hits) >= 2
    hit_ids = {h["artifact_id"] for h in hits}
    other = next(r for r in _rows(cc, case_id) if r["artifact_id"] not in hit_ids)
    body = {"action": "bookmark", "search_id": sid, "items": _items([*hits[:2], other])}
    r = _bulk(cc, case_id, body)
    assert r.status_code == 200 and r.json()["n_applied"] == 3
    crumb = cc.get(f"/v1/cases/{case_id}/review/items/{hits[0]['artifact_id']}").json()[
        "breadcrumb"
    ]
    assert crumb["search_id"] == sid and crumb["artifact_id"] == hits[0]["artifact_id"]
    assert crumb["rank"] >= 1 and crumb["query"] == SEARCH_QUERY
    # Bookmarked from the run without being one of its hits: the run, no rank.
    plain = cc.get(f"/v1/cases/{case_id}/review/items/{other['artifact_id']}").json()
    assert plain["breadcrumb"]["search_id"] == sid and plain["breadcrumb"]["rank"] is None
    # A bookmark made without a search keeps no breadcrumb.
    loose = next(r for r in _rows(cc, case_id)[1:] if r["artifact_id"] not in hit_ids)
    _bulk(cc, case_id, {"action": "bookmark", "items": _items([loose])})
    got = cc.get(f"/v1/cases/{case_id}/review/items/{loose['artifact_id']}").json()
    assert got["breadcrumb"] is None and got["item"]["bookmarked"]
    # search_id goes with bookmarks only; a run of no case is refused.
    bad = {"action": "reviewed", "search_id": sid, "items": _items(hits[:1], rev=1)}
    assert _bulk(cc, case_id, bad).status_code == 400
    unknown = {"action": "bookmark", "search_id": "f" * 32, "items": _items(hits[2:3])}
    assert _bulk(cc, case_id, unknown).status_code == 404
    # The audit event names the run, never the query.
    [event] = [e for e in _review_events(cc, case_id) if e.get("op_id") == r.json()["op_id"]]
    assert event["action"] == "bookmark"
    review_lines = [
        x for x in audit_path.read_text(encoding="utf-8").splitlines() if "review_" in x
    ]
    assert review_lines and all(SEARCH_QUERY not in x for x in review_lines)
    assert any(sid in x for x in review_lines)


def test_a_range_inside_a_search_covers_its_hits_only(cc: TestClient, case_id: str) -> None:
    sid = _search_id(cc, case_id)
    page = _page(cc, case_id, f"limit=200&search_id={sid}")
    hits = page["rows"]
    r = _bulk(
        cc,
        case_id,
        {
            "action": "reviewed",
            "range": {
                "anchor_id": hits[0]["artifact_id"],
                "focus_id": hits[-1]["artifact_id"],
                "scope": {"search_id": sid},
                "snapshot_id": page["snapshot"]["snapshot_id"],
            },
        },
    )
    assert [x["artifact_id"] for x in r.json()["results"]] == [h["artifact_id"] for h in hits]
    assert page["review"]["n_rows"] == len(hits)
