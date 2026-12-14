"""Phase 01 foundation: the synthetic Harbour Dispatch case through the saved-case path.

Evidence events are metadata pages (no text) over a normalized scope of the case's snapshot;
the message view resolves a MessageRef against its own case and exact source revision, and
records the viewing before any text is returned. Every file and name here is synthetic
(tests/fixtures/synthetic_only/harbour_dispatch, made by scripts/make_harbour_dispatch.py).
"""

from __future__ import annotations

import importlib.util
import json
import logging
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from textstyle_api.audit import AuditLog
from textstyle_api.cases import CaseStore
from textstyle_api.settings import Settings

from .conftest import FakeClock

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic_only" / "harbour_dispatch"
EXP: dict[str, Any] = json.loads((FIXTURE / "expected.json").read_text(encoding="utf-8"))
HARBOUR = EXP["cases"]["harbour_dispatch"]
OTHER = EXP["cases"]["other_port"]


def _texts() -> list[str]:
    """Every message text in the fixture files (to prove none leaks into metadata or logs)."""
    e1 = json.loads((FIXTURE / "E1-dispatch-discord.json").read_text(encoding="utf-8"))
    other = json.loads((FIXTURE / "other-case-telegram.json").read_text(encoding="utf-8"))
    csv_rows = (FIXTURE / "E2-dispatch-log.csv").read_text(encoding="utf-8").splitlines()[1:]
    e2 = [row.rsplit(",", 1)[-1].strip('"') for row in csv_rows]
    texts = [m["content"] for m in e1["messages"]] + [m["text"] for m in other["messages"]] + e2
    return [t for t in texts if len(t) > 20]


TEXTS = _texts()


@pytest.fixture
def audit(clock: FakeClock) -> AuditLog:
    return AuditLog(clock)


@pytest.fixture
def store_dir(tmp_path: Path) -> Path:
    return tmp_path / "store"


@pytest.fixture
def open_client(
    make_client: Callable[..., TestClient], store_dir: Path, audit: AuditLog
) -> Callable[[], TestClient]:
    """A new app over the same case directory and audit trail: reopening the case."""
    return lambda: make_client(settings=Settings(cases_dir=store_dir), audit=audit)


@pytest.fixture
def cc(open_client: Callable[[], TestClient]) -> TestClient:
    return open_client()


def _add(c: TestClient, case_id: str, file_id: str, ex: dict[str, Any]) -> Any:
    data: dict[str, str] = {"file_id": file_id}
    if ex["mapping"] is not None:
        data |= {"mapping": json.dumps(ex["mapping"]), "mapping_source": "examiner"}
    raw = (FIXTURE / ex["filename"]).read_bytes()
    files = {"file": (ex["filename"], raw, ex["media_type"])}
    r = c.post(f"/v1/cases/{case_id}/files", files=files, data=data)
    assert r.status_code == 201, r.text
    return r.json()


def _case(c: TestClient, spec: dict[str, Any]) -> str:
    r = c.post("/v1/cases", json={"name": spec["name"]})
    assert r.status_code == 201, r.text
    case_id: str = r.json()["case_id"]
    for fid, ex in spec["exhibits"].items():
        _add(c, case_id, fid, ex)
    return case_id


def _events(c: TestClient, case_id: str, **params: Any) -> Any:
    return c.get(f"/v1/cases/{case_id}/evidence/events", params={"limit": 200, **params})


def _ok(c: TestClient, case_id: str, **params: Any) -> dict[str, Any]:
    r = _events(c, case_id, **params)
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    body: dict[str, Any] = r.json()
    return body


def _pairs(page: dict[str, Any]) -> list[list[Any]]:
    return [[e["ref"]["file_id"], e["ref"]["row_index"]] for e in page["events"]]


def _coverage(page: dict[str, Any]) -> dict[str, int]:
    return {c["name"]: c["count"] for c in page["coverage"]["coverage"]}


def _view(c: TestClient, case_id: str, ref: dict[str, Any]) -> Any:
    return c.post(f"/v1/cases/{case_id}/evidence/message-view", json={"ref": ref})


def _utc(value: str | None) -> datetime | None:
    return None if value is None else datetime.fromisoformat(value.replace("Z", "+00:00"))


# -- the fixture through the saved-case path ------------------------------------------------


def test_committed_fixture_matches_its_generator() -> None:
    script = FIXTURE.parents[3] / "scripts" / "make_harbour_dispatch.py"
    spec = importlib.util.spec_from_file_location("make_harbour_dispatch", script)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    built = mod.build()
    assert sorted(built) == sorted(p.name for p in FIXTURE.iterdir())
    for name, data in built.items():
        assert (FIXTURE / name).read_bytes() == data, f"regenerate the fixture ({name})"
    assert EXP["synthetic_only"] is True


def test_fixture_projection_matches_expected_refs(cc: TestClient) -> None:
    case_id = _case(cc, HARBOUR)
    page = _ok(cc, case_id)
    assert page["next_cursor"] is None
    assert _pairs(page) == EXP["order"]
    assert [s["status"] for s in page["sources"]] == ["available", "available"]
    sources = {s["file_id"]: s for s in page["snapshot"]["sources"]}
    for fid, ex in HARBOUR["exhibits"].items():
        assert sources[fid]["file_sha256"] == ex["sha256"]
        assert sources[fid]["importer"] == ex["importer"]
        assert (sources[fid]["mapping_sha256"] is None) == (ex["mapping"] is None)
    by_ref = {(e["ref"]["file_id"], e["ref"]["row_index"]): e for e in page["events"]}
    for fid in ("E1", "E2"):
        for row in EXP["rows"][fid]:
            e = by_ref[(fid, row["row_index"])]
            assert e["ref"]["case_id"] == case_id
            assert e["ref"]["file_sha256"] == HARBOUR["exhibits"][fid]["sha256"]
            assert e["ref"]["parse_revision"] == sources[fid]["parse_revision"]
            assert e["account_label"] == row["account_label"]
            assert e["account"]["namespace"] == f"exhibit:{fid}"
            assert e["native_message_id"] == row["native_message_id"]
            assert e["timestamp"]["status"] == row["timestamp_status"]
            assert e["timestamp"]["reason"] == row["timestamp_reason"]
            assert _utc(e["timestamp"]["utc"]) == _utc(row["timestamp_utc"])
            assert e["text"]["eligible"] == row["eligible"]
            if row["reply"] is None:
                assert e["reply"] is None
            else:
                assert e["reply"]["status"] == row["reply"]["status"]
                assert e["reply"]["native_target_id"] == row["reply"]["native_target_id"]
                target = e["reply"]["target"]
                assert (target and target["row_index"]) == row["reply"]["target_row_index"]
                if target is not None:
                    assert target["file_id"] == fid and target["case_id"] == case_id

    # Repeated labels in two exhibits stay two accounts (no reviewed link in the fixture).
    for label, exhibits in EXP["repeated_labels"].items():
        refs = {
            e["account"]["account_ref"]
            for e in page["events"]
            if e["account_label"] == label and e["ref"]["file_id"] in exhibits
        }
        assert len(refs) == len(exhibits)
    # The exact repeat is two distinct events with distinct refs (reuse is Phase 03's call).
    (a, b) = EXP["exact_repeats"][0]
    assert by_ref[tuple(a)]["ref"] != by_ref[tuple(b)]["ref"]

    cov = _coverage(page)
    rows = EXP["rows"]["E1"] + EXP["rows"]["E2"]
    assert cov["events"] == len(rows)
    for status in ("explicit", "assumed", "unknown"):
        assert cov[f"timestamp_{status}"] == sum(r["timestamp_status"] == status for r in rows)
    assert cov["text_excluded"] == sum(not r["eligible"] for r in rows)
    assert cov["source_rows_not_imported"] == sum(
        ex["source_rows_not_imported"] for ex in HARBOUR["exhibits"].values()
    )
    assert cov["reply_resolved"] == 1 and cov["reply_target_missing"] == 1
    assert page["coverage"]["status"] == "ready"
    assert page["coverage"]["observation_class"] == "observed_fact"
    assert page["coverage"]["snapshot_id"] == page["snapshot"]["snapshot_id"]


def test_refs_and_missing_date_coverage_survive_reopening(
    cc: TestClient, open_client: Callable[[], TestClient]
) -> None:
    case_id = _case(cc, HARBOUR)
    before = _ok(cc, case_id)
    reopened = open_client()
    after = _ok(reopened, case_id)
    assert after["snapshot"] == before["snapshot"]
    assert after["events"] == before["events"]
    assert after["coverage"]["result_id"] == before["coverage"]["result_id"]
    rows = EXP["rows"]["E1"] + EXP["rows"]["E2"]
    n_undated = sum(r["timestamp_utc"] is None for r in rows)
    assert _coverage(after)["timestamp_unknown"] == n_undated == 2
    undated = _ok(reopened, case_id, undated="only")
    assert _pairs(undated) == EXP["scopes"]["undated_only"]["events"]
    # A ref kept from before reopening still resolves to the same message.
    r = _view(reopened, case_id, before["events"][0]["ref"])
    assert r.status_code == 200, r.text
    assert r.json()["event"] == before["events"][0]


def test_pinned_scopes(cc: TestClient) -> None:
    case_id = _case(cc, HARBOUR)
    for name in ("day_one", "morning_window"):
        pinned = EXP["scopes"][name]
        window = {"start": pinned["start"], "end": pinned["end"]}
        assert _pairs(_ok(cc, case_id, undated="exclude", **window)) == pinned["events"]
        # Undated events are not in any dated range; "include" puts them after the dated ones.
        undated = EXP["scopes"]["undated_only"]["events"]
        assert _pairs(_ok(cc, case_id, **window)) == pinned["events"] + undated
    e2 = _ok(cc, case_id, file_id="E2")
    assert {p[0] for p in _pairs(e2)} == {"E2"}
    full = _ok(cc, case_id)
    desk_e1 = next(
        e["account"]["account_ref"]
        for e in full["events"]
        if e["account_label"] == "harbour-desk" and e["ref"]["file_id"] == "E1"
    )
    only = _ok(cc, case_id, account_ref=desk_e1)
    assert only["events"] and all(e["account"]["account_ref"] == desk_e1 for e in only["events"])
    assert {e["ref"]["file_id"] for e in only["events"]} == {"E1"}
    # The scope is normalized: order and repeats of selectors don't change it.
    a = _ok(cc, case_id, file_id=["E2", "E1", "E2"])
    b = _ok(cc, case_id, file_id=["E1", "E2"])
    assert a["scope"] == b["scope"] and a["coverage"]["result_id"] == b["coverage"]["result_id"]


def test_invalid_scopes_use_the_error_envelope(cc: TestClient) -> None:
    case_id = _case(cc, HARBOUR)
    for params, status, code in (
        ({"start": "2026-03-01T00:00:00"}, 400, "invalid_scope"),  # no offset
        ({"start": "2026-03-02T00:00:00Z", "end": "2026-03-01T00:00:00Z"}, 400, "invalid_scope"),
        ({"file_id": "E9"}, 422, "unknown_file"),
        ({"file_id": "X1"}, 400, "invalid_scope"),
        ({"account_ref": "0" * 32}, 422, "unknown_account_ref"),
        ({"limit": 0}, 400, "malformed_request"),
        ({"limit": 201}, 400, "malformed_request"),
    ):
        r = _events(cc, case_id, **params)
        assert r.status_code == status, (params, r.text)
        assert r.json()["code"] == code and "request_id" in r.json()
    assert _events(cc, "f" * 32).status_code == 404


def test_pagination_is_deterministic_and_bound_to_snapshot_and_query(cc: TestClient) -> None:
    case_id = _case(cc, HARBOUR)
    full = _ok(cc, case_id)

    def walk() -> tuple[list[dict[str, Any]], list[str]]:
        events: list[dict[str, Any]] = []
        cursors: list[str] = []
        cursor = None
        while True:
            params: dict[str, Any] = {"limit": 2}
            if cursor:
                params["cursor"] = cursor
            page = _ok(cc, case_id, **params)
            assert page["n_events_in_scope"] == len(full["events"])
            events += page["events"]
            cursor = page["next_cursor"]
            if cursor is None:
                return events, cursors
            cursors.append(cursor)

    first, cursors = walk()
    again, cursors_again = walk()
    assert first == again == full["events"] and cursors == cursors_again
    # Two E2 rows share one UTC instant: the source ordinal breaks the tie.
    ties = [e for e in full["events"] if e["timestamp"]["utc"] == "2026-03-02T09:40:00Z"]
    assert [e["ref"]["row_index"] for e in ties] == [1, 2]

    r = _events(cc, case_id, cursor=cursors[0], file_id="E1")
    assert r.status_code == 400 and r.json()["code"] == "cursor_mismatch"
    r = _events(cc, case_id, cursor="not-a-cursor")
    assert r.status_code == 400 and r.json()["code"] == "invalid_cursor"

    # Notes, tags and names are not sources: the snapshot and the cursor stay valid.
    snapshot_id = full["snapshot"]["snapshot_id"]
    assert cc.patch(f"/v1/cases/{case_id}", json={"notes": "n", "name": "x"}).status_code == 200
    assert cc.put(f"/v1/cases/{case_id}/files/E1/tags", json={"tags": ["t"]}).status_code == 200
    page = _ok(cc, case_id, limit=2, cursor=cursors[0], snapshot_id=snapshot_id)
    assert page["snapshot"]["snapshot_id"] == snapshot_id

    # A new exhibit is a new snapshot: old cursors and pinned snapshots are refused.
    _add(cc, case_id, "E3", OTHER["exhibits"]["E1"])
    for params in ({"cursor": cursors[0]}, {"snapshot_id": snapshot_id}):
        r = _events(cc, case_id, **params)
        assert r.status_code == 409 and r.json()["code"] == "snapshot_changed"
    assert _ok(cc, case_id)["snapshot"]["snapshot_id"] != snapshot_id


# -- the message view -----------------------------------------------------------------------


def test_message_view_records_the_viewing_before_returning_text(
    cc: TestClient, audit: AuditLog
) -> None:
    case_id = _case(cc, HARBOUR)
    event = _ok(cc, case_id)["events"][1]
    r = _view(cc, case_id, event["ref"])
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    body = r.json()
    assert body["event"] == event and body["view"] == "parsed" and not body["truncated"]
    assert body["text"] == "Copy that, gauge at the outer mark reads 2.1 m and rising."
    views = [e for e in audit.entries() if e["event"] == "content_viewed"]
    assert len(views) == 1
    v = views[0]
    assert v["kind"] == "evidence_message" and v["n_shown"] == 1
    assert v["file_id"] == "E1" and v["row_index"] == event["ref"]["row_index"]
    assert v["parse_revision"] == event["ref"]["parse_revision"]
    assert v["file_sha256"] == HARBOUR["exhibits"]["E1"]["sha256"]
    trail = json.dumps(audit.entries())
    assert body["text"] not in trail and "tide-replies" not in trail
    history = cc.get(f"/v1/cases/{case_id}/history").json()["events"]
    assert any(h["event"] == "content_viewed" and h["kind"] == "evidence_message" for h in history)


def test_audit_failure_returns_no_text(
    cc: TestClient, audit: AuditLog, monkeypatch: pytest.MonkeyPatch
) -> None:
    case_id = _case(cc, HARBOUR)
    ref = _ok(cc, case_id)["events"][1]["ref"]

    def broken(*_: Any, **__: Any) -> dict[str, Any]:
        raise OSError("disk full")

    monkeypatch.setattr(audit, "append", broken)
    r = _view(cc, case_id, ref)
    assert r.status_code == 500 and r.json()["code"] == "internal_error"
    assert not any(t in r.text for t in TEXTS)


def test_ref_from_another_case_is_rejected(cc: TestClient) -> None:
    harbour = _case(cc, HARBOUR)
    other = _case(cc, OTHER)
    other_ref = _ok(cc, other)["events"][0]["ref"]
    harbour_ref = _ok(cc, harbour)["events"][0]["ref"]
    # Same exhibit label, same native ids, other case: refused before anything is read.
    r = _view(cc, harbour, other_ref)
    assert r.status_code == 422 and r.json()["code"] == "ref_other_case"
    # A harbour ref relabelled with the other case's id names bytes that case doesn't have.
    forged = {**harbour_ref, "case_id": other}
    r = _view(cc, other, forged)
    assert r.status_code == 409 and r.json()["code"] == "revision_incompatible"
    assert not any(t in r.text for t in TEXTS)
    # Accounts are case-local too: the same label in the other case is another ref.
    labels = {
        (e["account_label"], e["account"]["account_ref"])
        for cid in (harbour, other)
        for e in _ok(cc, cid)["events"]
        if e["account_label"] == "harbour-desk" and e["ref"]["file_id"] == "E1"
    }
    assert len(labels) == 2
    # An account ref from the other case is not a selector here.
    other_desk = next(
        e["account"]["account_ref"]
        for e in _ok(cc, other)["events"]
        if e["account_label"] == "harbour-desk"
    )
    r = _events(cc, harbour, account_ref=other_desk)
    assert r.status_code == 422 and r.json()["code"] == "unknown_account_ref"


def test_ref_from_another_revision_is_rejected(cc: TestClient) -> None:
    case_id = _case(cc, HARBOUR)
    ref = _ok(cc, case_id)["events"][0]["ref"]
    for change in ({"parse_revision": "0" * 32}, {"file_sha256": "0" * 64}):
        r = _view(cc, case_id, {**ref, **change})
        assert r.status_code == 409 and r.json()["code"] == "revision_incompatible"
    r = _view(cc, case_id, {**ref, "row_index": 999})
    assert r.status_code == 404 and r.json()["code"] == "ref_not_found"
    r = _view(cc, case_id, {**ref, "row_index": -1})
    assert r.status_code == 400
    # Same exhibit label, other bytes: the old ref no longer resolves.
    assert cc.delete(f"/v1/cases/{case_id}/files/E1").status_code == 204
    r = _view(cc, case_id, ref)
    assert r.status_code == 409 and r.json()["code"] == "source_unavailable"
    _add(cc, case_id, "E1", OTHER["exhibits"]["E1"])
    r = _view(cc, case_id, ref)
    assert r.status_code == 409 and r.json()["code"] == "revision_incompatible"
    assert not any(t in r.text for t in TEXTS)


def test_duplicated_native_ids_stay_unresolved(cc: TestClient) -> None:
    doc = {
        "guild": {"id": "g"},
        "channel": {"id": "c"},
        "messages": [
            {
                "id": "900",
                "timestamp": "2026-03-01T07:00:00+00:00",
                "content": "first synthetic dispatch line",
                "author": {"name": "desk-a"},
            },
            {
                "id": "900",
                "timestamp": "2026-03-01T07:01:00+00:00",
                "content": "second synthetic dispatch line",
                "author": {"name": "desk-b"},
            },
            {
                "id": "901",
                "timestamp": "2026-03-01T07:02:00+00:00",
                "content": "reply to a repeated id",
                "author": {"name": "desk-a"},
                "reference": {"messageId": "900"},
            },
            {
                "id": "902",
                "timestamp": "2026-03-01T07:03:00+00:00",
                "content": "reply to a unique id",
                "author": {"name": "desk-b"},
                "reference": {"messageId": "901"},
            },
        ],
    }
    r = cc.post("/v1/cases", json={"name": "dupes"})
    case_id = r.json()["case_id"]
    files = {"file": ("dupes.json", json.dumps(doc).encode(), "application/json")}
    assert cc.post(f"/v1/cases/{case_id}/files", files=files).status_code == 201
    events = _ok(cc, case_id)["events"]
    assert [e["native_message_id"] for e in events] == ["900", "900", "901", "902"]
    assert len({json.dumps(e["ref"], sort_keys=True) for e in events}) == 4
    assert events[2]["reply"]["status"] == "ambiguous"
    assert events[2]["reply"]["n_candidates"] == 2 and events[2]["reply"]["target"] is None
    assert events[3]["reply"]["status"] == "resolved"
    assert events[3]["reply"]["target"] == events[2]["ref"]


# -- file lifecycle and permissions ----------------------------------------------------------


def test_unavailable_sources_are_not_empty_results(
    cc: TestClient, store_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case_id = _case(cc, HARBOUR)
    real = CaseStore.file_bytes

    def locked(self: CaseStore, cid: str, fid: str) -> bytes | None:
        if fid == "E1":
            raise PermissionError("synthetic")
        return real(self, cid, fid)

    with monkeypatch.context() as m:
        m.setattr(CaseStore, "file_bytes", locked)
        page = _ok(cc, case_id)
        assert {s["file_id"]: s["reason"] for s in page["sources"]} == {
            "E1": "source_inaccessible",
            "E2": None,
        }
        assert page["coverage"]["status"] == "partial"
        assert page["coverage"]["reasons"] == ["source_unavailable"]
        assert {e["ref"]["file_id"] for e in page["events"]} == {"E2"}
        r = _events(cc, case_id, file_id="E1")
        assert r.status_code == 409 and r.json()["code"] == "source_unavailable"

    # Bytes changed on disk behind the case's back: unavailable, never silently re-read.
    path = store_dir / case_id / "files" / "E2.bin"
    path.write_bytes(path.read_bytes() + b"\n")
    page = _ok(cc, case_id)
    assert {s["file_id"]: s["reason"] for s in page["sources"]}["E2"] == "source_changed"
    # Empty but available is a real empty result.
    empty = _ok(cc, case_id, file_id="E1", start="2030-01-01T00:00:00Z")
    assert empty["events"] == [] and empty["coverage"]["status"] == "ready"
    assert _coverage(empty)["events"] == 0


def test_metadata_the_event_contract_refuses_makes_only_that_source_unreadable(
    cc: TestClient,
) -> None:
    """An upload the importer accepts (a conversation id longer than the event contract allows)
    is one unreadable source, not a failed listing: the other exhibits are still listed."""
    case_id = _case(cc, HARBOUR)
    rows = [{"speaker": "Synth Long", "content": "synthetic row", "conversation_id": "c" * 301}]
    r = cc.post(
        f"/v1/cases/{case_id}/files",
        files={"file": ("long.json", json.dumps(rows).encode(), "application/json")},
        data={"file_id": "E3"},
    )
    assert r.status_code == 201, r.text
    page = _ok(cc, case_id)
    assert {s["file_id"]: s["reason"] for s in page["sources"]} == {
        "E1": None,
        "E2": None,
        "E3": "source_unreadable",
    }
    assert page["coverage"]["status"] == "partial"
    assert {e["ref"]["file_id"] for e in page["events"]} == {"E1", "E2"}
    r = _events(cc, case_id, file_id="E3")
    assert r.status_code == 409 and r.json()["code"] == "source_unavailable"


def test_cursor_is_refused_when_source_availability_changes(
    cc: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Offsets count only the events of readable sources: a cursor made before a source became
    unreadable (or readable again) gives 409 instead of skipping or repeating events."""
    case_id = _case(cc, HARBOUR)
    real = CaseStore.file_bytes

    def locked(self: CaseStore, cid: str, fid: str) -> bytes | None:
        if fid == "E1":
            raise PermissionError("synthetic")
        return real(self, cid, fid)

    # Loss: a cursor from the full case, continued after E1 became inaccessible.
    cursor = _ok(cc, case_id, limit=5)["next_cursor"]
    assert cursor is not None
    with monkeypatch.context() as m:
        m.setattr(CaseStore, "file_bytes", locked)
        r = _events(cc, case_id, limit=5, cursor=cursor)
        assert r.status_code == 409 and r.json()["code"] == "snapshot_changed"
        # Recovery: a cursor made while E1 was inaccessible, continued after it is back.
        partial_cursor = _ok(cc, case_id, limit=5)["next_cursor"]
        assert partial_cursor is not None
        assert _events(cc, case_id, limit=5, cursor=partial_cursor).status_code == 200
    r = _events(cc, case_id, limit=5, cursor=partial_cursor)
    assert r.status_code == 409 and r.json()["code"] == "snapshot_changed"
    # Unchanged availability still continues.
    assert _events(cc, case_id, limit=5, cursor=cursor).status_code == 200


def test_deleted_and_expired_cases(cc: TestClient, clock: FakeClock) -> None:
    case_id = _case(cc, HARBOUR)
    ref = _ok(cc, case_id)["events"][0]["ref"]
    other = _case(cc, OTHER)
    assert cc.delete(f"/v1/cases/{case_id}").status_code == 204
    assert _events(cc, case_id).status_code == 404
    assert _view(cc, case_id, ref).status_code == 404
    clock.advance(timedelta(days=31))
    assert _events(cc, other).status_code == 404


def test_no_text_in_metadata_or_logs(cc: TestClient, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG):
        case_id = _case(cc, HARBOUR)
        page = _events(cc, case_id)
        ref = page.json()["events"][0]["ref"]
        _view(cc, case_id, ref)
        _view(cc, case_id, {**ref, "row_index": 999})
    assert not any(t in page.text for t in TEXTS)
    assert not any(t in caplog.text for t in TEXTS)
    assert "harbour-desk" not in caplog.text
