"""RP03: the universal artifact table (`GET /artifacts`) and the audited artifact content.

The case is the Harbour Dispatch demo (E1-E6) plus harbour_mixed (E7 PNG, E8 door-controller
log, E9 unsupported, E10 Discord chat), seeded through the API by `scripts/seed_demo_case.py
--mixed`. Expected counts come from the fixtures' expected.json, never from the API.
Synthetic only.
"""

from __future__ import annotations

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
MIXED = ROOT / "tests" / "fixtures" / "synthetic_only" / "harbour_mixed"
MX: dict[str, Any] = json.loads((MIXED / "expected.json").read_text(encoding="utf-8"))
E7, E8, E9 = (MX["exhibits"][k] for k in ("E7", "E8", "E9"))
N_RECORDS: int = E8["n_records"]
FIELDS = (
    "time",
    "account",
    "conversation",
    "native_id",
    "reply",
    "text",
    "dimensions",
    "location",
    "pages",
    "streams",
)


def _script(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


SEED = _script("seed_demo_case")


@pytest.fixture
def audit_path(tmp_path: Path) -> Path:
    return tmp_path / "audit.jsonl"


@pytest.fixture
def app(
    make_client: Callable[..., TestClient], tmp_path: Path, audit_path: Path, clock: FakeClock
) -> Callable[[], TestClient]:
    """A fresh app over the same case directory and audit file (a reopen)."""

    def factory() -> TestClient:
        return make_client(
            settings=Settings(cases_dir=tmp_path / "store"), audit=AuditLog(clock, audit_path)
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


def _all(cc: TestClient, case_id: str, query: str = "", limit: int = 200) -> list[dict[str, Any]]:
    """Every row of a scope, page by page."""
    rows: list[dict[str, Any]] = []
    cursor = None
    while True:
        q = f"{query}&limit={limit}" + (f"&cursor={cursor}" if cursor else "")
        r = cc.get(f"/v1/cases/{case_id}/artifacts?{q}")
        assert r.status_code == 200, r.text
        body = r.json()
        rows += body["rows"]
        cursor = body["next_cursor"]
        if cursor is None:
            return rows


def _events(cc: TestClient, case_id: str, query: str = "") -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    cursor = None
    while True:
        q = f"{query}&limit=200" + (f"&cursor={cursor}" if cursor else "")
        body = cc.get(f"/v1/cases/{case_id}/evidence/events?{q}").json()
        out += body["events"]
        cursor = body["next_cursor"]
        if cursor is None:
            return out


def _page(cc: TestClient, case_id: str, query: str = "") -> dict[str, Any]:
    r = cc.get(f"/v1/cases/{case_id}/artifacts?{query}")
    assert r.status_code == 200, r.text
    body: dict[str, Any] = r.json()
    return body


def _row(cc: TestClient, case_id: str, file_id: str, index: int = 0) -> dict[str, Any]:
    """The exhibit's row at reader ordinal `index` (rows are listed in time order)."""
    rows = _all(cc, case_id, f"file_id={file_id}")
    if rows[0]["kind"] != "record":
        return rows[index]
    return next(r for r in rows if r["ref"]["locator"]["record_index"] == index)


# -- message rows are the events route ------------------------------------------------------


@pytest.mark.parametrize(
    "query",
    [
        "",
        "undated=only",
        "undated=exclude&start=2026-03-12T00:00:00Z&end=2026-03-13T00:00:00Z",
        "file_id=E1&file_id=E10",
    ],
)
def test_message_rows_equal_the_events_route(cc: TestClient, case_id: str, query: str) -> None:
    rows = [r for r in _all(cc, case_id, query) if r["kind"] == "message"]
    events = _events(cc, case_id, query)
    assert events, "the scope must hold messages"
    assert [r["event"] for r in rows] == events
    assert all(r["timestamp"] == r["event"]["timestamp"] for r in rows)


def test_message_rows_equal_the_events_route_for_one_account(cc: TestClient, case_id: str) -> None:
    ev = _events(cc, case_id)[0]
    q = f"account_ref={ev['account']['account_ref']}"
    rows = _all(cc, case_id, q)
    assert rows and all(r["kind"] == "message" for r in rows)  # no account: outside the filter
    assert [r["event"] for r in rows] == _events(cc, case_id, q)


def test_message_coverage_is_the_events_route_coverage(cc: TestClient, case_id: str) -> None:
    q = "undated=exclude&start=2026-03-12T00:00:00Z"
    a = _page(cc, case_id, q + "&kind=record")
    e = cc.get(f"/v1/cases/{case_id}/evidence/events?{q}").json()
    assert a["message_coverage"] == e["coverage"]


# -- order and the undated group -------------------------------------------------------------


UNTIMED = [i for i, t in enumerate(E8["timestamps"]) if t["status"] == "unknown"]


def test_undated_group_last_holds_untimed_records_and_unsupported(
    cc: TestClient, case_id: str
) -> None:
    """RP11: E7's explicit EXIF time and E8's device-local times (assumed, read as UTC) are
    dated; only the records with no usable time and the unsupported file are undated."""
    rows = _all(cc, case_id)
    undated = [r for r in rows if r["timestamp"] is None or r["timestamp"]["utc"] is None]
    first = rows.index(undated[0])
    assert rows[first:] == undated  # undated last, nothing dated after them
    non_message = [(r["ref"]["file_id"], r["kind"]) for r in undated if r["kind"] != "message"]
    assert non_message == [("E8", "record")] * len(UNTIMED) + [("E9", "unsupported")]
    # Inside one exhibit, records keep their file order.
    e8 = [r["ref"]["locator"]["record_index"] for r in undated if r["ref"]["file_id"] == "E8"]
    assert e8 == UNTIMED
    only = _all(cc, case_id, "undated=only")
    assert only == undated
    dated = [r for r in _all(cc, case_id, "undated=exclude") if r["kind"] != "message"]
    assert [(r["ref"]["file_id"], r["time_status"]) for r in dated if r["kind"] == "image"] == [
        ("E7", "explicit")
    ]
    assert sum(r["kind"] == "record" for r in dated) == N_RECORDS - len(UNTIMED)
    utcs = [r["timestamp"]["utc"] for r in dated]
    assert utcs == sorted(utcs)


def test_image_time_is_its_explicit_exif_time(cc: TestClient, case_id: str) -> None:
    (row,) = _all(cc, case_id, "kind=image")
    (want,) = E7["timestamps"]
    assert row["time_status"] == want["status"] == "explicit"
    utc = want["utc"].replace("+00:00", "Z")
    assert row["timestamp"] == {"utc": utc, "status": "explicit", "reason": None}
    assert row["native_time"] == want["raw"]
    assert "time" not in row["missing"] and "time" not in row["unsupported"]


def test_record_rows_keep_native_time_status_and_duplicate_ids(
    cc: TestClient, case_id: str
) -> None:
    rows = sorted(
        _all(cc, case_id, "kind=record"), key=lambda r: r["ref"]["locator"]["record_index"]
    )
    assert len(rows) == N_RECORDS
    want = {"": "absent"}
    for r, t in zip(rows, E8["timestamps"], strict=True):
        assert r["native_time"] == (t["raw"] or "")
        assert r["native_id"] == t["native_record_id"]
        status = want.get(t["raw"] or "", "unreadable" if t["reason"] == "unreadable" else "")
        if status:
            assert r["time_status"] == status
            assert r["timestamp"] == {"utc": None, "status": "unknown", "reason": status}
        else:
            # A device-local time is read as UTC and marked assumed (RP11), never explicit.
            assert t["status"] == "assumed"
            assert r["time_status"] == "assumed"
            assert r["timestamp"]["status"] == "assumed"
            assert r["timestamp"]["reason"] == "zoneless_read_as_utc"
            assert r["timestamp"]["utc"] == t["raw"].replace(" ", "T") + "Z"
    dup = {d["native_record_id"]: d["record_indexes"] for d in E8["duplicate_native_ids"]}
    for r in rows:
        idx = r["ref"]["locator"]["record_index"]
        is_dup = any(idx in v for v in dup.values())
        assert r["native_id_status"] == ("duplicate" if is_dup else "unique")


# -- facets ----------------------------------------------------------------------------------


def test_kind_facet_ignores_the_kind_filter(cc: TestClient, case_id: str) -> None:
    whole = _page(cc, case_id, "limit=1")
    picked = _page(cc, case_id, "limit=1&kind=image&kind=record")
    assert picked["n_in_scope"] == 1 + N_RECORDS
    assert picked["facets"]["n_rows"] == 1 + N_RECORDS
    assert picked["facets"]["n_exhibits"] == 2
    assert picked["facets"]["kinds"] == whole["facets"]["kinds"]
    kinds = {k["kind"]: k["n_rows"] for k in whole["facets"]["kinds"]}
    assert kinds["image"] == 1 and kinds["record"] == N_RECORDS and kinds["unsupported"] == 1
    n_messages = sum(
        s["n_rows"] for s in whole["sources"] if s["kind"] == "message" and s["n_rows"]
    )
    assert kinds["message"] == n_messages
    assert whole["facets"]["n_rows"] == whole["n_in_scope"] == sum(kinds.values())
    ex = {e["file_id"]: e["n_rows"] for e in picked["facets"]["exhibits"]}
    assert ex == {"E7": 1, "E8": N_RECORDS}


def test_field_counts_tile_and_name_missing_and_unsupported(cc: TestClient, case_id: str) -> None:
    for q in ("", "kind=record", "kind=image&kind=unsupported", "undated=only"):
        f = _page(cc, case_id, "limit=1&" + q)["facets"]
        for name in FIELDS:
            assert f["provided"][name] + f["missing"][name] + f["unsupported"][name] == f["n_rows"]
    rec = _page(cc, case_id, "limit=1&kind=record")["facets"]
    n_untimed = sum(1 for t in E8["timestamps"] if t["status"] == "unknown")
    assert rec["missing"]["time"] == n_untimed
    assert rec["provided"]["time"] == N_RECORDS - n_untimed
    assert rec["missing"]["native_id"] == 0
    assert rec["unsupported"]["dimensions"] == N_RECORDS
    times = {t["status"]: t["n_rows"] for t in rec["time"]}
    assert times == {"assumed": N_RECORDS - n_untimed, "absent": 1, "unreadable": 1}
    other = _page(cc, case_id, "limit=1&kind=unsupported")["facets"]
    assert other["unsupported"] == dict.fromkeys(FIELDS, 1)


def test_has_and_lacks_filter_rows_by_field(cc: TestClient, case_id: str) -> None:
    dims = _all(cc, case_id, "has=dimensions")
    assert [(r["ref"]["file_id"], r["dimensions"]) for r in dims] == [("E7", E7["image"])]
    untimed = _all(cc, case_id, "kind=record&lacks=time")
    assert [r["native_id"] for r in untimed] == [
        t["native_record_id"] for t in E8["timestamps"] if t["status"] == "unknown"
    ]
    assert all("time" in r["missing"] for r in untimed)


def test_sources_list_every_scoped_exhibit_with_its_kind(cc: TestClient, case_id: str) -> None:
    body = _page(cc, case_id, "limit=1&file_id=E7&file_id=E8&file_id=E9")
    got = [(s["file_id"], s["kind"], s["status"], s["n_rows"]) for s in body["sources"]]
    assert got == [
        ("E7", "image", "available", 1),
        ("E8", "record", "available", N_RECORDS),
        ("E9", "unsupported", "unsupported", 1),
    ]
    assert body["coverage"]["feature"] == "artifact_coverage"
    assert body["coverage"]["status"] == "ready"
    assert body["search"] is None
    assert body["review"]["n_rows"] == body["n_in_scope"]  # RP05 review facets


# -- paging ----------------------------------------------------------------------------------


def test_paging_is_stable_across_reload(app: Callable[[], TestClient], case_id: str) -> None:
    first = app()
    whole = _all(first, case_id, "", limit=200)
    small = _all(first, case_id, "", limit=7)
    assert small == whole
    # A page cursor from one app continues on a reopened app: same rows, same totals.
    p1 = _page(first, case_id, "limit=40")
    again = app()
    p2 = again.get(f"/v1/cases/{case_id}/artifacts?limit=40&cursor={p1['next_cursor']}").json()
    assert p1["rows"] + p2["rows"] == whole[:80]
    assert p2["n_in_scope"] == p1["n_in_scope"] == len(whole)
    assert p2["facets"] == p1["facets"]


def test_cursor_is_bound_to_the_artifact_scope(cc: TestClient, case_id: str) -> None:
    p = _page(cc, case_id, "limit=2&kind=record")
    r = cc.get(f"/v1/cases/{case_id}/artifacts?limit=2&kind=image&cursor={p['next_cursor']}")
    assert r.status_code == 400 and r.json()["code"] == "cursor_mismatch"


def test_new_exhibit_makes_the_cursor_stale(cc: TestClient, case_id: str) -> None:
    p = _page(cc, case_id, "limit=2")
    raw = (MIXED / E9["filename"]).read_bytes()
    cc.post(
        f"/v1/cases/{case_id}/exhibits",
        files={"file": ("again.bin", raw, "application/octet-stream")},
    ).raise_for_status()
    r = cc.get(f"/v1/cases/{case_id}/artifacts?limit=2&cursor={p['next_cursor']}")
    assert r.status_code == 409 and r.json()["code"] == "snapshot_changed"
    pinned = p["snapshot"]["snapshot_id"]
    r = cc.get(f"/v1/cases/{case_id}/artifacts?snapshot_id={pinned}")
    assert r.status_code == 409


def test_unreadable_artifact_is_listed_and_partial(
    cc: TestClient, case_id: str, tmp_path: Path
) -> None:
    (tmp_path / "store" / case_id / "files" / "E8.bin").write_bytes(b"changed")
    body = _page(cc, case_id, "limit=1")
    e8 = next(s for s in body["sources"] if s["file_id"] == "E8")
    assert e8["status"] == "unavailable" and e8["reason"] == "source_changed"
    assert body["coverage"]["status"] == "partial"
    assert not _all(cc, case_id, "kind=record")
    only = cc.get(f"/v1/cases/{case_id}/artifacts?file_id=E8")
    assert only.status_code == 409 and only.json()["code"] == "source_unavailable"


# -- audited content -------------------------------------------------------------------------


def _views(cc: TestClient, case_id: str, kind: str) -> list[dict[str, Any]]:
    events = cc.get(f"/v1/cases/{case_id}/history").json()["events"]
    return [e for e in events if e["event"] == "content_viewed" and e.get("kind") == kind]


def test_image_content_is_audited_and_sandboxed(cc: TestClient, case_id: str) -> None:
    row = _row(cc, case_id, "E7")
    assert row["kind"] == "image" and row["ref"]["locator"] == {"kind": "image", "region": None}
    assert not _views(cc, case_id, "artifact_image")
    r = cc.post(f"/v1/cases/{case_id}/artifacts/content", json={"ref": row["ref"]})
    assert r.status_code == 200
    assert r.content == (MIXED / E7["filename"]).read_bytes()
    assert r.headers["content-type"] == "image/png"
    assert r.headers["cache-control"] == "no-store"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["content-security-policy"] == "sandbox"
    views = _views(cc, case_id, "artifact_image")
    assert len(views) == 1
    assert views[0]["file_id"] == "E7" and views[0]["artifact_id"] == row["artifact_id"]
    assert views[0]["file_sha256"] == E7["sha256"]


def test_image_region_ref_is_checked(cc: TestClient, case_id: str) -> None:
    ref = _row(cc, case_id, "E7")["ref"]
    w, h = E7["image"]["width"], E7["image"]["height"]
    inside = {"points": [{"x": 10, "y": 10}, {"x": w, "y": 10}, {"x": w, "y": h}]}
    outside = {"points": [{"x": 10, "y": 10}, {"x": w + 1, "y": 10}, {"x": w, "y": h}]}
    ok = cc.post(
        f"/v1/cases/{case_id}/artifacts/content",
        json={"ref": {**ref, "locator": {"kind": "image", "region": inside}}},
    )
    assert ok.status_code == 200
    bad = cc.post(
        f"/v1/cases/{case_id}/artifacts/content",
        json={"ref": {**ref, "locator": {"kind": "image", "region": outside}}},
    )
    assert bad.status_code == 404 and bad.json()["code"] == "ref_not_found"
    other = cc.post(
        f"/v1/cases/{case_id}/artifacts/content", json={"ref": {**ref, "case_id": "0" * 32}}
    )
    assert other.status_code == 422 and other.json()["code"] == "ref_other_case"


def test_content_refuses_other_kinds(cc: TestClient, case_id: str) -> None:
    for file_id in ("E8", "E9", "E10"):
        ref = _row(cc, case_id, file_id)["ref"]
        r = cc.post(f"/v1/cases/{case_id}/artifacts/content", json={"ref": ref})
        assert r.status_code == 422, file_id
    assert not _views(cc, case_id, "artifact_image")


def test_content_is_not_returned_when_the_audit_fails(
    cc: TestClient, case_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    ref = _row(cc, case_id, "E7")["ref"]
    from ryuzaki_api.cases import CaseStore

    def fail(*_a: Any, **_k: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(CaseStore, "record", fail)
    r = cc.post(f"/v1/cases/{case_id}/artifacts/content", json={"ref": ref})
    assert r.status_code == 500
    assert b"PNG" not in r.content


def test_record_view_is_audited_and_returns_its_cells(
    cc: TestClient, case_id: str, caplog: pytest.LogCaptureFixture, audit_path: Path
) -> None:
    caplog.set_level(logging.DEBUG)
    lines = (MIXED / E8["filename"]).read_text(encoding="utf-8").splitlines()
    header = lines[0].split(",")
    row = _row(cc, case_id, "E8", 3)
    assert row["native_id"] == E8["timestamps"][3]["native_record_id"]
    r = cc.post(f"/v1/cases/{case_id}/artifacts/view", json={"ref": row["ref"]})
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    rec = r.json()["record"]
    cells = lines[4].split(",")
    assert [c["column"] for c in rec["cells"]] == header
    assert [c["value"] for c in rec["cells"]] == cells
    assert rec["label"] == cells[header.index(E8["declaration"]["label_column"])]
    assert rec["time_status"] == "absent" and rec["source_line"] == 5
    views = _views(cc, case_id, "artifact_record")
    assert len(views) == 1 and views[0]["artifact_id"] == row["artifact_id"]
    trail = audit_path.read_text(encoding="utf-8")
    for value in cells[2:]:
        assert value not in trail and value not in caplog.text


def test_view_delegates_messages_to_the_message_view(cc: TestClient, case_id: str) -> None:
    row = _row(cc, case_id, "E10")
    a = cc.post(f"/v1/cases/{case_id}/artifacts/view", json={"ref": row["ref"]})
    assert a.status_code == 200
    ref = row["event"]["ref"]
    m = cc.post(f"/v1/cases/{case_id}/evidence/message-view", json={"ref": ref})
    assert a.json()["message"] == m.json()
    assert len(_views(cc, case_id, "evidence_message")) == 2
    img = _row(cc, case_id, "E7")["ref"]
    r = cc.post(f"/v1/cases/{case_id}/artifacts/view", json={"ref": img})
    assert r.status_code == 422


def test_rows_hold_no_content(cc: TestClient, case_id: str) -> None:
    blob = json.dumps(_all(cc, case_id))
    lines = (MIXED / E8["filename"]).read_text(encoding="utf-8").splitlines()[1:]
    for ln in lines:
        for value in ln.split(",")[2:]:
            assert f'"{value}"' not in blob
    assert E8["filename"] not in blob


# -- the inspector's one-row read (item filter) ----------------------------------------------


def _key(row: dict[str, Any]) -> str:
    ref = row["ref"]
    loc = ref["locator"]
    keys: dict[str, Callable[[], str]] = {
        "message": lambda: f"m{loc['row_index']}",
        "record": lambda: f"r{loc['record_index']}",
        "image": lambda: "i",
        "whole": lambda: "w",
    }
    lk = keys[loc["kind"]]()
    return f"{ref['file_id']}.{ref['parse_revision']}.{lk}"


def test_item_filter_reads_exactly_the_named_rows(cc: TestClient, case_id: str) -> None:
    rows = _all(cc, case_id)
    picks = [r for r in rows if r["ref"]["locator"]["kind"] in {"message", "record", "image"}]
    wanted = [picks[0], picks[-1]]
    q = "&".join(f"item={_key(r)}" for r in wanted)
    page = _page(cc, case_id, q)
    assert {r["artifact_id"] for r in page["rows"]} == {r["artifact_id"] for r in wanted}
    assert page["n_in_scope"] == 2
    # Narrowed by the other filters as usual: a kind that leaves the row out lists nothing.
    other = "record" if wanted[0]["kind"] != "record" else "image"
    assert _page(cc, case_id, f"item={_key(wanted[0])}&kind={other}")["rows"] == []


def test_item_filter_refuses_a_bad_key(cc: TestClient, case_id: str) -> None:
    r = cc.get(f"/v1/cases/{case_id}/artifacts?item=E1.notarev.m1")
    assert r.status_code == 400
    assert r.json()["code"] == "invalid_item"
    many = "&".join(f"item=E1.{'0' * 32}.m{i}" for i in range(21))
    assert cc.get(f"/v1/cases/{case_id}/artifacts?{many}").status_code == 400
