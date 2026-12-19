"""RP11: the combined timeline (`/timeline/mixed`, its records and locate routes).

Case: the Harbour Dispatch demo (E1-E6) plus harbour_mixed (E7 PNG with an explicit EXIF time,
E8 door-controller log with device-local times, E9 unsupported, E10 chat), seeded through the
API. Expected non-message times come from harbour_mixed/expected.json; message counts are
checked against the Phase 02 `/timeline` route, never against this one. Synthetic only.
"""

from __future__ import annotations

import importlib.util
import itertools
import json
import logging
import sys
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from textstyle_api.settings import Settings
from textstyle_core.artifact_times import image_time, record_time
from textstyle_core.ingest.image_metadata import read_image_metadata
from textstyle_core.schemas import Timestamp

from .test_artifacts_routes import E7, E8, MIXED, N_RECORDS, ROOT, SEED

NY = "America/New_York"
CLOCKS = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic_only" / "clocks_harbour"
N_ASSUMED = sum(t["status"] == "assumed" for t in E8["timestamps"])
N_UNTIMED = sum(t["status"] == "unknown" for t in E8["timestamps"])


@pytest.fixture
def cc(make_client: Callable[..., TestClient], tmp_path: Path) -> TestClient:
    return make_client(settings=Settings(cases_dir=tmp_path / "store"))


@pytest.fixture
def case_id(cc: TestClient) -> str:
    cid: str = SEED.seed_case(cc)
    SEED.seed_mixed(cc, cid)
    return cid


def _get(cc: TestClient, path: str, **params: Any) -> dict[str, Any]:
    r = cc.get(path, params=params)
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    body: dict[str, Any] = r.json()
    return body


def _mixed(cc: TestClient, case_id: str, **params: Any) -> dict[str, Any]:
    return _get(cc, f"/v1/cases/{case_id}/timeline/mixed", **params)


def _rows(cc: TestClient, case_id: str, snapshot_id: str, **params: Any) -> dict[str, Any]:
    """Every row of a selection, page by page (checks the totals agree on every page)."""
    rows: list[dict[str, Any]] = []
    cursor = None
    first: dict[str, Any] | None = None
    while True:
        q = {"snapshot_id": snapshot_id, "limit": 7, **params}
        if cursor:
            q["cursor"] = cursor
        body = _get(cc, f"/v1/cases/{case_id}/timeline/mixed/records", **q)
        first = first or body
        assert body["n_records"] == first["n_records"]
        rows += body["rows"]
        cursor = body["next_cursor"]
        if cursor is None:
            assert len(rows) == first["n_records"]
            return {**first, "rows": rows}


def _locate(cc: TestClient, case_id: str, snapshot_id: str, item: str, **params: Any) -> Any:
    return _get(
        cc,
        f"/v1/cases/{case_id}/timeline/mixed/locate",
        snapshot_id=snapshot_id,
        item=item,
        **params,
    )


def _item(row: dict[str, Any]) -> str:
    ref = row["ref"]
    loc = ref["locator"]
    key = {"message": f"m{loc.get('row_index')}", "record": f"r{loc.get('record_index')}"}.get(
        loc["kind"], "i" if loc["kind"] == "image" else "w"
    )
    return f"{ref['file_id']}.{ref['parse_revision']}.{key}"


def _assert_drilldowns(cc: TestClient, case_id: str, body: dict[str, Any], **scope: Any) -> None:
    """Every bucket's rows (and their split by type) equal its count and its lane cells; the
    undated list equals the undated count."""
    p = body["result"]["payload"]
    snap = body["snapshot"]["snapshot_id"]
    policy = p["timeline"]["time_policy"]["include_assumed"]
    for i, b in enumerate(p["timeline"]["buckets"]):
        got = _rows(
            cc,
            case_id,
            snap,
            start=b["start_utc"],
            end=b["end_utc"],
            include_assumed=policy,
            **scope,
        )
        assert got["n_records"] == b["count"]
        lanes = {lane["kind"]: lane["counts"][i] for lane in p["lanes"] if lane["counts"][i]}
        assert got["n_by_kind"] == lanes
        assert Counter(r["kind"] for r in got["rows"]) == Counter(lanes)
    undated = _rows(cc, case_id, snap, selection="undated", **scope)
    sc = p["status_counts"]
    assert undated["n_records"] == (
        sc["n_undated_missing"] + sc["n_undated_invalid"] + sc["n_native_only"] + sc["n_not_read"]
    )
    assert all(r["timestamp"] is None or r["timestamp"]["utc"] is None for r in undated["rows"])


# -- the same buckets as Phase 02 for messages -------------------------------------------------


@pytest.mark.parametrize("granularity", ["hour", "day", "week"])
def test_messages_only_equals_the_phase_02_timeline(
    cc: TestClient, case_id: str, granularity: str
) -> None:
    q = {"tz": NY, "granularity": granularity, "include_assumed": True}
    if granularity == "hour":
        q |= {"start": "2026-03-12T20:00:00-04:00", "end": "2026-03-13T02:00:00-04:00"}
    old = _get(cc, f"/v1/cases/{case_id}/timeline", **q)["result"]["payload"]
    new = _mixed(cc, case_id, kind="message", **q)["result"]["payload"]
    assert new["timeline"]["buckets"] == old["buckets"]
    assert new["timeline"]["status_counts"] == old["status_counts"]
    assert new["kinds"] == ["message"]
    assert [lane["kind"] for lane in new["lanes"]] == ["message"]
    assert new["status_counts"]["n_native_only"] == new["status_counts"]["n_not_read"] == 0


# -- non-message artifacts by evidence kind ---------------------------------------------------


def test_explicit_image_assumed_records_and_undated_by_kind(cc: TestClient, case_id: str) -> None:
    only = {"kind": ["image", "record", "unsupported"], "tz": NY}
    body = _mixed(cc, case_id, **only)
    p = body["result"]["payload"]
    assert body["result"]["feature"] == "timeline_counts_mixed"
    assert body["result"]["observation_class"] == "derived_measurement"
    lanes = {lane["kind"]: lane for lane in p["lanes"]}
    assert set(lanes) == {"image", "record", "unsupported"}
    # E7: explicit EXIF time with its offset, counted by default, in its New York day.
    img = lanes["image"]["status_counts"]
    assert img["n_explicit_in_range"] == img["n_counted"] == 1
    (b,) = [p["timeline"]["buckets"][i] for i, n in enumerate(lanes["image"]["counts"]) if n]
    assert b["local_label"] == E7["timestamps"][0]["raw"][:10].replace(":", "-")
    # E8: device-local times are assumed (read as UTC): reported, not counted by default.
    rec = lanes["record"]["status_counts"]
    assert rec["n_assumed_in_range"] == N_ASSUMED and rec["n_counted"] == 0
    assert rec["n_undated_missing"] + rec["n_undated_invalid"] == N_UNTIMED
    assert sum(lanes["record"]["n_assumed"]) == N_ASSUMED
    # E9: its reader reads no time.
    assert lanes["unsupported"]["status_counts"]["n_not_read"] == 1
    assert p["status_counts"]["n_records"] == 1 + N_RECORDS + 1
    _assert_drilldowns(cc, case_id, body, kind=only["kind"])

    counted = _mixed(cc, case_id, include_assumed=True, **only)
    rec = {lane["kind"]: lane for lane in counted["result"]["payload"]["lanes"]}["record"]
    assert rec["status_counts"]["n_counted"] == N_ASSUMED
    assert counted["result"]["payload"]["timeline"]["time_policy"]["label"] == (
        "explicit_and_assumed"
    )
    assert counted["result"]["result_id"] != body["result"]["result_id"]
    _assert_drilldowns(cc, case_id, counted, kind=only["kind"])


@pytest.mark.parametrize("granularity", ["hour", "day", "month"])
def test_every_kind_drills_to_its_counts(cc: TestClient, case_id: str, granularity: str) -> None:
    q: dict[str, Any] = {"tz": NY, "granularity": granularity, "include_assumed": True}
    if granularity == "hour":
        q |= {"start": "2026-03-12T21:00:00-04:00", "end": "2026-03-12T23:00:00-04:00"}
    body = _mixed(cc, case_id, **q)
    p = body["result"]["payload"]
    assert {lane["kind"] for lane in p["lanes"]} == {"message", "record", "image", "unsupported"}
    for i, b in enumerate(p["timeline"]["buckets"]):
        assert sum(lane["counts"][i] for lane in p["lanes"]) == b["count"]
    _assert_drilldowns(cc, case_id, body)


def test_kind_filter_and_account_filter(cc: TestClient, case_id: str) -> None:
    whole = _mixed(cc, case_id)["result"]["payload"]["status_counts"]["n_records"]
    images = _mixed(cc, case_id, kind="image")["result"]["payload"]
    assert [lane["kind"] for lane in images["lanes"]] == ["image"]
    assert images["kinds"] == ["image"]
    assert images["status_counts"]["n_records"] == 1
    # The artifact table and the timeline count the same rows.
    table = _get(cc, f"/v1/cases/{case_id}/artifacts", limit=1)
    assert table["n_in_scope"] == whole
    # An account filter keeps that account's messages only (records have no account).
    events = _get(cc, f"/v1/cases/{case_id}/evidence/events", limit=1, file_id="E10")
    acct = events["events"][0]["account"]["account_ref"]
    p = _mixed(cc, case_id, account_ref=acct)["result"]["payload"]
    assert [lane["kind"] for lane in p["lanes"]] == ["message"]


def test_device_counter_times_are_native_only(cc: TestClient) -> None:
    decl = json.loads((CLOCKS / "declarations.json").read_text())
    case_id = cc.post("/v1/cases", json={"name": "clocks (synthetic)"}).json()["case_id"]
    for fid, x in decl["logs"].items():
        raw = (CLOCKS / x["filename"]).read_bytes()
        r = cc.post(
            f"/v1/cases/{case_id}/device-logs",
            files={"file": (x["filename"], raw, "text/csv")},
            data={"file_id": fid, "declaration": json.dumps(x["declaration"])},
        )
        assert r.status_code == 201, r.text
    counters = [f for f, x in decl["logs"].items() if x["declaration"]["time_format"] == "seconds"]
    assert counters
    body = _mixed(cc, case_id)
    sc = body["result"]["payload"]["status_counts"]
    recs = _get(cc, f"/v1/cases/{case_id}/device-records", limit=500)["records"]
    want = sum(
        1 for r in recs if r["ref"]["file_id"] in counters and r["native_time_status"] == "read"
    )
    assert sc["n_native_only"] == want > 0
    _assert_drilldowns(cc, case_id, body)
    undated = _rows(cc, case_id, body["snapshot"]["snapshot_id"], selection="undated")
    native = [r for r in undated["rows"] if r["time_status"] == "native_only"]
    assert len(native) == want and {r["ref"]["file_id"] for r in native} == set(counters)


# -- DST and half-open bounds -----------------------------------------------------------------


def test_new_york_spring_forward_day_is_23_hours_for_every_kind(
    cc: TestClient, case_id: str
) -> None:
    body = _mixed(
        cc, case_id, tz=NY, start="2026-03-08T00:00:00-05:00", end="2026-03-14T00:00:00-04:00"
    )
    buckets = body["result"]["payload"]["timeline"]["buckets"]
    assert buckets[0]["local_label"] == "2026-03-08"
    assert buckets[0]["duration_seconds"] == 23 * 3600
    for a, b in itertools.pairwise(buckets):
        assert a["end_utc"] == b["start_utc"]
    _assert_drilldowns(cc, case_id, body)


# -- linked selection -------------------------------------------------------------------------


def test_locate_places_each_item_under_the_scope(cc: TestClient, case_id: str) -> None:
    body = _mixed(cc, case_id, tz=NY)
    snap = body["snapshot"]["snapshot_id"]
    table = _get(cc, f"/v1/cases/{case_id}/artifacts", limit=200, file_id=["E7", "E8", "E9"])
    by = {(_item(r)): r for r in table["rows"]}
    e7 = next(i for i, r in by.items() if r["kind"] == "image")
    e9 = next(i for i, r in by.items() if r["kind"] == "unsupported")
    timed = next(i for i, r in by.items() if r["time_status"] == "assumed")
    untimed = next(i for i, r in by.items() if r["time_status"] == "absent")

    def where(item: str, **q: Any) -> str:
        got = _locate(cc, case_id, snap, item, **q)
        assert got["item"] == item
        placement: str = got["placement"]
        if placement != "not_found":
            assert _item(got["row"]) == item
        return placement

    assert where(e7) == "counted"
    assert where(timed) == "assumed_not_counted"
    assert where(timed, include_assumed=True) == "counted"
    assert where(untimed) == "undated"
    assert where(e9) == "undated"
    assert where(e7, kind="message") == "outside_scope"
    assert where(e7, file_id="E8") == "outside_scope"
    assert where(e7, start="2026-03-14T00:00:00Z") == "outside_range"
    assert where(e7.rsplit(".", 1)[0] + ".r99") == "not_found"
    msg = _get(cc, f"/v1/cases/{case_id}/evidence/events", limit=1)["events"][0]["ref"]
    m_item = f"{msg['file_id']}.{msg['parse_revision']}.m{msg['row_index']}"
    assert where(m_item) in ("counted", "assumed_not_counted", "undated")
    bad = cc.get(
        f"/v1/cases/{case_id}/timeline/mixed/locate", params={"snapshot_id": snap, "item": "E7.x"}
    )
    assert bad.status_code == 400 and bad.json()["code"] == "malformed_request"


def test_snapshot_change_stops_drilldown_and_locate(cc: TestClient, case_id: str) -> None:
    body = _mixed(cc, case_id)
    snap = body["snapshot"]["snapshot_id"]
    first = cc.get(
        f"/v1/cases/{case_id}/timeline/mixed/records",
        params={"snapshot_id": snap, "selection": "undated", "limit": 1},
    ).json()
    raw = (MIXED / "E9-unknown.bin").read_bytes()
    r = cc.post(
        f"/v1/cases/{case_id}/exhibits",
        files={"file": ("other.bin", raw + b"x", "application/octet-stream")},
        data={"file_id": "E11", "reader": "unsupported"},
    )
    assert r.status_code == 201, r.text
    for path, params in (
        ("records", {"selection": "undated", "cursor": first["next_cursor"]}),
        ("records", {}),
        ("locate", {"item": f"E7.{'0' * 32}.i"}),
    ):
        got = cc.get(
            f"/v1/cases/{case_id}/timeline/mixed/{path}", params={"snapshot_id": snap, **params}
        )
        assert got.status_code == 409, (path, got.text)
        assert got.json()["code"] == "snapshot_changed"
    stale = cc.get(f"/v1/cases/{case_id}/timeline/mixed", params={"snapshot_id": snap})
    assert stale.status_code == 409


def test_errors_use_the_envelope_and_nothing_is_echoed(
    cc: TestClient, case_id: str, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    bad = cc.get(f"/v1/cases/{case_id}/timeline/mixed", params={"tz": "Mars/Olympus"})
    assert bad.status_code == 400 and bad.json()["code"] == "invalid_timezone"
    assert "Mars" not in bad.text
    many = cc.get(
        f"/v1/cases/{case_id}/timeline/mixed",
        params={"granularity": "hour", "start": "2020-01-01T00:00:00Z", "end": "2026-01-01T00:00Z"},
    )
    assert many.status_code == 400 and many.json()["code"] == "too_many_buckets"
    snap = _mixed(cc, case_id)["snapshot"]["snapshot_id"]
    sel = cc.get(
        f"/v1/cases/{case_id}/timeline/mixed/records",
        params={"snapshot_id": snap, "selection": "undated", "include_assumed": True},
    )
    assert sel.status_code == 400 and sel.json()["code"] == "invalid_selection"
    # No cell value, label or message text reaches a response or a log.
    body = json.dumps(_mixed(cc, case_id)) + json.dumps(
        _rows(cc, case_id, snap, selection="undated")
    )
    lines = (MIXED / E8["filename"]).read_text().splitlines()[1:]
    cells = [c for line in lines for c in (line.split(",")[3], line.split(",")[5])]
    for cell in cells:
        assert cell not in body
        assert cell not in caplog.text


# -- the time probe ---------------------------------------------------------------------------


def _generator() -> Any:
    """The harbour_mixed generator (its PNG and EXIF builders), registered so its dataclasses
    load."""
    spec = importlib.util.spec_from_file_location(
        "make_harbour_mixed", ROOT / "scripts" / "make_harbour_mixed.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("make_harbour_mixed", mod)
    spec.loader.exec_module(mod)
    return mod


MAKE = _generator()


def test_image_time_by_evidence_kind() -> None:
    png = MAKE._png

    def at(exif: bytes | None) -> tuple[Any, Any, Any]:
        t = image_time(read_image_metadata(png("probe", exif, [])).time)
        ts = t.timestamp
        assert ts is not None
        return ts.status, ts.utc, ts.reason or t.written

    assert at(MAKE._exif("2026:03:12 21:40:12", "-04:00")) == (
        "explicit",
        datetime(2026, 3, 13, 1, 40, 12, tzinfo=UTC),
        "2026:03:12 21:40:12 -04:00",
    )
    assert at(MAKE._exif("2026:03:12 21:40:12", "+05:45"))[1] == datetime(
        2026, 3, 12, 15, 55, 12, tzinfo=UTC
    )
    # No offset: a zoneless wall time, read as UTC and marked assumed.
    assert at(MAKE._exif("2026:03:12 21:40:12", None)) == (
        "assumed",
        datetime(2026, 3, 12, 21, 40, 12, tzinfo=UTC),
        "zoneless_read_as_utc",
    )
    assert at(None)[0::2] == ("unknown", "absent")
    assert at(MAKE._exif("2026:02:30 25:00:00", "-04:00"))[0::2] == ("unknown", "unreadable")
    assert at(MAKE._exif("2026:03:12 21:40:12", "-4h"))[0::2] == ("unknown", "unreadable")
    assert at(b"XX*\x00junk")[0::2] == ("unknown", "unreadable")
    # A damaged chunk (bad CRC) is unreadable, never guessed.
    good = png("probe", MAKE._exif("2026:03:12 21:40:12", "-04:00"), [])
    i = good.index(b"eXIf") + 6
    damaged = good[:i] + bytes([good[i] ^ 1]) + good[i + 1 :]
    assert image_time(read_image_metadata(damaged).time).timestamp == Timestamp(
        utc=None, status="unknown", reason="unreadable"
    )


def test_record_time_by_format() -> None:
    assert record_time("2026-03-12 21:30:04", "read", "iso_local").timestamp == Timestamp(
        utc=datetime(2026, 3, 12, 21, 30, 4, tzinfo=UTC),
        status="assumed",
        reason="zoneless_read_as_utc",
    )
    dmy = record_time("14/03/2026 21:05:00.250", "read", "dmy_local").timestamp
    assert dmy is not None and dmy.utc == datetime(2026, 3, 14, 21, 5, 0, 250000, tzinfo=UTC)
    counter = record_time("1234.5", "read", "seconds")
    assert counter.timestamp is None and counter.written == "1234.5"
    assert record_time("", "absent", "iso_local").timestamp == Timestamp(
        utc=None, status="unknown", reason="absent"
    )
    assert record_time("x", "unreadable", "iso_local").timestamp == Timestamp(
        utc=None, status="unknown", reason="unreadable"
    )
