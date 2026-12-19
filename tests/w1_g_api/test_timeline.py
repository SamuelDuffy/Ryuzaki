"""Phase 02 timeline (handoff 1): local calendar buckets, timestamp states and drilldowns.

Covers the bucketing rows of the roadmap's "Fixtures and gates" table (New York fall-back and
spring-forward, explicit/naive/invalid/missing times), a brute-force bin enumerator over random
windows and zones, drilldowns that reproduce every count, and the Harbour Dispatch walkthrough
at the API level. Every file and name here is synthetic.
"""

from __future__ import annotations

import json
import random
import zoneinfo
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from textstyle_api.audit import AuditLog
from textstyle_api.settings import Settings
from textstyle_core.schemas import AnalysisResult, EvidenceEvent, Timestamp
from textstyle_core.schemas.timeline import (
    TIMELINE_BUCKETS_MAX,
    TimelineGranularity,
    TimelineResult,
    TimelineSelection,
)
from textstyle_core.timeline import TooManyBuckets, aggregate, bins, select, select_by, zone
from textstyle_core.timeline_mixed import TimedRecord, aggregate_mixed

from .conftest import FakeClock
from .test_evidence_foundation import EXP, HARBOUR, TEXTS, _case, _view

MAPPING = {"speaker": "who", "text": "body", "timestamp": "at", "conversation_id": "thread"}
NY = "America/New_York"


@pytest.fixture
def cc(make_client: Callable[..., TestClient], tmp_path: Path, clock: FakeClock) -> TestClient:
    return make_client(settings=Settings(cases_dir=tmp_path / "store"), audit=AuditLog(clock))


def _csv_case(c: TestClient, rows: list[tuple[str, str]]) -> str:
    """A case with one mapped CSV exhibit E1: (account, time as written) per row."""
    r = c.post("/v1/cases", json={"name": "Timeline synthetic"})
    assert r.status_code == 201, r.text
    case_id: str = r.json()["case_id"]
    lines = ["who,at,thread,body"] + [
        f"{who},{at},t1,synthetic line number {i} about the tide tables"
        for i, (who, at) in enumerate(rows)
    ]
    data = {"file_id": "E1", "mapping": json.dumps(MAPPING), "mapping_source": "examiner"}
    files = {"file": ("log.csv", ("\n".join(lines) + "\n").encode(), "text/csv")}
    r = c.post(f"/v1/cases/{case_id}/files", files=files, data=data)
    assert r.status_code == 201, r.text
    return case_id


def _timeline(c: TestClient, case_id: str, **params: Any) -> dict[str, Any]:
    r = c.get(f"/v1/cases/{case_id}/timeline", params=params)
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    body: dict[str, Any] = r.json()
    return body


def _records(c: TestClient, case_id: str, limit: int = 3, **params: Any) -> list[dict[str, Any]]:
    """Every record of a selection, read page by page."""
    out: list[dict[str, Any]] = []
    cursor: str | None = None
    while True:
        q = {**params, "limit": limit} | ({"cursor": cursor} if cursor else {})
        r = c.get(f"/v1/cases/{case_id}/timeline/records", params=q)
        assert r.status_code == 200, r.text
        page = r.json()
        out += page["records"]
        assert page["n_records"] >= len(out)
        cursor = page["next_cursor"]
        if cursor is None:
            assert page["n_records"] == len(out)
            return out


def _refs(records: list[dict[str, Any]]) -> list[tuple[str, int]]:
    return [(e["ref"]["file_id"], e["ref"]["row_index"]) for e in records]


def _scope_params(result: dict[str, Any]) -> dict[str, Any]:
    scope = result["scope"]
    return {"file_id": scope["file_ids"], "account_ref": scope["account_refs"]}


def _assert_drilldowns_reproduce(c: TestClient, case_id: str, body: dict[str, Any]) -> None:
    """Each bucket's records, the range records and the undated list reproduce the counts."""
    result, payload = body["result"], body["result"]["payload"]
    base = {
        "snapshot_id": result["snapshot_id"],
        "include_assumed": payload["time_policy"]["include_assumed"],
        **_scope_params(result),
    }
    seen: list[tuple[str, int]] = []
    for b in payload["buckets"]:
        refs = _refs(_records(c, case_id, start=b["start_utc"], end=b["end_utc"], **base))
        assert len(refs) == b["count"], b
        seen += refs
    assert len(seen) == len(set(seen)) == payload["status_counts"]["n_counted"]
    if payload["range_selection"] is not None:
        rng = payload["range_selection"]
        whole = _refs(
            _records(c, case_id, limit=200, start=rng["start_utc"], end=rng["end_utc"], **base)
        )
        assert sorted(whole) == sorted(seen)
    undated = _records(
        c, case_id, kind="undated", snapshot_id=result["snapshot_id"], **_scope_params(result)
    )
    sc = payload["status_counts"]
    assert len(undated) == sc["n_undated_missing"] + sc["n_undated_invalid"]
    reasons = Counter(e["timestamp"]["reason"] for e in undated)
    assert reasons["absent"] == sc["n_undated_missing"]
    assert reasons["unreadable"] == sc["n_undated_invalid"]


# -- fixture table rows ------------------------------------------------------------------------


def test_new_york_fall_back_keeps_repeated_hour_distinct(cc: TestClient) -> None:
    case_id = _csv_case(
        cc, [("dock-a", "2025-11-02T05:15:00+00:00"), ("dock-a", "2025-11-02T06:15:00+00:00")]
    )
    body = _timeline(
        cc,
        case_id,
        tz=NY,
        granularity="hour",
        start="2025-11-02T04:00:00+00:00",
        end="2025-11-02T08:00:00+00:00",
    )
    payload = body["result"]["payload"]
    rows = [
        (b["local_label"], b["utc_offset_start"], b["zone_abbrev_start"], b["count"])
        for b in payload["buckets"]
    ]
    assert rows == [
        ("2025-11-02T00:00", "-04:00", "EDT", 0),
        ("2025-11-02T01:00", "-04:00", "EDT", 1),
        ("2025-11-02T01:00", "-05:00", "EST", 1),
        ("2025-11-02T02:00", "-05:00", "EST", 0),
    ]
    one_am = [b for b in payload["buckets"] if b["local_label"] == "2025-11-02T01:00"]
    assert [(b["start_utc"], b["end_utc"]) for b in one_am] == [
        ("2025-11-02T05:00:00Z", "2025-11-02T06:00:00Z"),
        ("2025-11-02T06:00:00Z", "2025-11-02T07:00:00Z"),
    ]
    assert all(b["duration_seconds"] == 3600 and not b["clipped"] for b in payload["buckets"])
    assert body["result"]["observation_class"] == "derived_measurement"
    _assert_drilldowns_reproduce(cc, case_id, body)
    # The local day holds both 01:00 hours: 25 elapsed hours.
    day = _timeline(cc, case_id, tz=NY, granularity="day")["result"]["payload"]
    assert [(b["local_label"], b["duration_seconds"], b["count"]) for b in day["buckets"]] == [
        ("2025-11-02", 25 * 3600, 2)
    ]
    assert (day["buckets"][0]["zone_abbrev_start"], day["buckets"][0]["zone_abbrev_end"]) == (
        "EDT",
        "EST",
    )
    assert day["range_source"] == "data_extent"


def test_new_york_spring_forward_has_no_two_am_bucket(cc: TestClient) -> None:
    case_id = _csv_case(
        cc, [("dock-a", "2025-03-09T06:50:00+00:00"), ("dock-a", "2025-03-09T07:10:00+00:00")]
    )
    body = _timeline(
        cc,
        case_id,
        tz=NY,
        granularity="hour",
        start="2025-03-09T05:00:00+00:00",
        end="2025-03-09T09:00:00+00:00",
    )
    buckets = body["result"]["payload"]["buckets"]
    assert [(b["local_label"], b["count"]) for b in buckets] == [
        ("2025-03-09T00:00", 0),
        ("2025-03-09T01:00", 1),
        ("2025-03-09T03:00", 1),
        ("2025-03-09T04:00", 0),
    ]
    # 02:00 has no bucket and so no exposure: the hours around it are contiguous in UTC.
    assert buckets[1]["end_utc"] == buckets[2]["start_utc"] == "2025-03-09T07:00:00Z"
    _assert_drilldowns_reproduce(cc, case_id, body)
    day = _timeline(cc, case_id, tz=NY, granularity="day")["result"]["payload"]["buckets"]
    assert [(b["local_label"], b["duration_seconds"]) for b in day] == [("2025-03-09", 23 * 3600)]


def test_explicit_naive_invalid_and_missing_times(cc: TestClient) -> None:
    case_id = _csv_case(
        cc,
        [
            ("dock-a", "2026-02-01T10:00:00+00:00"),  # explicit
            ("dock-a", "2026-02-01T11:00:00"),  # naive: read as UTC, assumed
            ("dock-b", "not a time"),  # invalid
            ("dock-b", ""),  # missing
        ]
        + [("dock-c", f"2026-01-{d:02d}T09:00:00+00:00") for d in range(10, 20)],
    )
    params: dict[str, Any] = {
        "start": "2026-02-01T00:00:00+00:00",
        "end": "2026-02-02T00:00:00+00:00",
    }
    default = _timeline(cc, case_id, **params)["result"]["payload"]
    assert default["time_policy"] == {"include_assumed": False, "label": "explicit_only"}
    assert [(b["count"], b["n_explicit"], b["n_assumed"]) for b in default["buckets"]] == [
        (1, 1, 1)
    ]
    sc = default["status_counts"]
    assert sc == {
        "n_records": 14,
        "n_explicit_in_range": 1,
        "n_assumed_in_range": 1,
        "n_dated_outside_range": 10,
        "n_undated_missing": 1,
        "n_undated_invalid": 1,
        "n_counted": 1,
    }
    opted = _timeline(cc, case_id, include_assumed=True, **params)
    payload = opted["result"]["payload"]
    assert payload["time_policy"] == {"include_assumed": True, "label": "explicit_and_assumed"}
    assert [b["count"] for b in payload["buckets"]] == [2]
    assert payload["status_counts"]["n_undated_missing"] == 1
    assert payload["status_counts"]["n_undated_invalid"] == 1
    assert (
        opted["result"]["config_sha256"]
        != _timeline(cc, case_id, **params)["result"]["config_sha256"]
    )
    _assert_drilldowns_reproduce(cc, case_id, opted)
    # Assumed records drill down labelled as assumed; unknowns stay out of every dated range.
    dated = _records(
        cc, case_id, snapshot_id=opted["result"]["snapshot_id"], include_assumed=True, **params
    )
    assert sorted(e["timestamp"]["status"] for e in dated) == ["assumed", "explicit"]
    # The undated list ignores the date range entirely and refuses one.
    r = cc.get(
        f"/v1/cases/{case_id}/timeline/records",
        params={"snapshot_id": opted["result"]["snapshot_id"], "kind": "undated", **params},
    )
    assert r.status_code == 400 and r.json()["code"] == "invalid_selection"


# -- brute-force oracle ------------------------------------------------------------------------

_STEP = timedelta(minutes=15)
_GRANULARITIES: tuple[TimelineGranularity, ...] = ("hour", "day", "week", "month")
_TRICKY = [
    "UTC",
    NY,
    "Europe/London",
    "Australia/Lord_Howe",
    "Asia/Kathmandu",
    "Australia/Eucla",
    "Pacific/Chatham",
    "Pacific/Apia",
    "America/Santiago",
    "America/Havana",
    "Africa/Casablanca",
    "Antarctica/Troll",
    "Asia/Kolkata",
    "America/St_Johns",
    "Europe/Moscow",
]
_SPAN = {
    "hour": timedelta(days=6),
    "day": timedelta(days=90),
    "week": timedelta(days=300),
    "month": timedelta(days=420),
}


def _oracle_key(t: datetime, tz: zoneinfo.ZoneInfo, g: str) -> tuple[object, ...]:
    """Independent statement of the bucket rule: local wall hour plus offset, local date,
    local Monday, local year-month."""
    local = t.astimezone(tz)
    if g == "hour":
        return (local.strftime("%Y-%m-%dT%H"), local.utcoffset())
    if g == "day":
        return (local.strftime("%Y-%m-%d"),)
    if g == "week":
        return ((local.date() - timedelta(days=local.weekday())).isoformat(),)
    return (local.strftime("%Y-%m"),)


def _oracle_bins(
    start: datetime, end: datetime, tz: zoneinfo.ZoneInfo, g: str
) -> list[tuple[datetime, datetime, tuple[object, ...]]]:
    """Maximal runs of equal keys over every quarter hour of the window."""
    runs: list[tuple[datetime, datetime, tuple[object, ...]]] = []
    t = start
    while t < end:
        k = _oracle_key(t, tz, g)
        if runs and runs[-1][2] == k:
            runs[-1] = (runs[-1][0], t + _STEP, k)
        else:
            runs.append((t, t + _STEP, k))
        t += _STEP
    return runs


def _zones(rng: random.Random) -> list[str]:
    plain = sorted(
        z
        for z in zoneinfo.available_timezones()
        if "/" in z and not z.startswith(("posix", "right", "Etc/"))
    )
    return _TRICKY + rng.sample(plain, 25)


def test_bins_match_brute_force_enumerator() -> None:
    rng = random.Random(20251102)
    base = datetime(2000, 1, 1, tzinfo=UTC)
    n_checked = 0
    for name in _zones(rng):
        tz = zone(name)
        for g in _GRANULARITIES:
            quarters = int(_SPAN[g] / _STEP)
            start = base + _STEP * rng.randrange(int(timedelta(days=30 * 365) / _STEP))
            end = start + _STEP * rng.randrange(1, quarters)
            got = [(b.start, b.end, _oracle_key(b.start, tz, g)) for b in bins(start, end, tz, g)]
            assert got == _oracle_bins(start, end, tz, g), (name, g, start, end)
            n_checked += 1
    assert n_checked == len(_zones(random.Random(20251102))) * 4


def test_bins_around_known_transitions_match_brute_force() -> None:
    """Every zone's transitions in 2024-2026 seen through hour and day windows around them."""
    for name in _TRICKY:
        tz = zone(name)
        t = datetime(2024, 1, 1, tzinfo=UTC)
        while t < datetime(2026, 12, 31, tzinfo=UTC):
            nxt = t + timedelta(hours=6)
            if t.astimezone(tz).utcoffset() != nxt.astimezone(tz).utcoffset():
                for g in _GRANULARITIES[:2]:
                    lo, hi = t - timedelta(days=2), nxt + timedelta(days=2)
                    got = [
                        (b.start, b.end, _oracle_key(b.start, tz, g)) for b in bins(lo, hi, tz, g)
                    ]
                    assert got == _oracle_bins(lo, hi, tz, g), (name, g, t)
            t = nxt


def _event(i: int, utc: datetime | None, status: str, reason: str | None) -> EvidenceEvent:
    return EvidenceEvent.model_validate(
        {
            "ref": {
                "case_id": "0" * 32,
                "file_id": "E1",
                "file_sha256": "0" * 64,
                "parse_revision": "0" * 32,
                "row_index": i,
            },
            "importer": "mapped",
            "evidence_kind": "mapped_record",
            "account": {
                "account_ref": "1" * 32,
                "namespace_kind": "exhibit",
                "namespace": "exhibit:E1",
            },
            "account_label": "dock-a",
            "timestamp": {"utc": utc, "status": status, "reason": reason},
            "text": {"eligible": True},
        }
    )


def test_counts_and_selections_match_brute_force() -> None:
    rng = random.Random(7)
    for trial, name in enumerate(_zones(rng)[:30]):
        g = _GRANULARITIES[trial % 4]
        tz = zone(name)
        start = datetime(2010, 1, 1, tzinfo=UTC) + timedelta(
            seconds=rng.randrange(15 * 365 * 86400)
        )
        end = start + _SPAN[g] * rng.random() + timedelta(seconds=1)
        events = []
        for i in range(400):
            kind = rng.choice(["explicit", "explicit", "assumed", "absent", "unreadable"])
            utc = start + (end - start) * rng.uniform(-0.2, 1.2)
            if kind in ("absent", "unreadable"):
                events.append(_event(i, None, "unknown", kind))
            else:
                reason = "zoneless_read_as_utc" if kind == "assumed" else None
                events.append(_event(i, utc, kind, reason))
        for include_assumed in (False, True):
            p = aggregate(
                events,
                timezone=name,
                granularity=g,
                include_assumed=include_assumed,
                start=start,
                end=end,
            )
            statuses = ("explicit", "assumed") if include_assumed else ("explicit",)
            admitted = [
                e
                for e in events
                if e.timestamp.status in statuses
                and e.timestamp.utc is not None
                and start <= e.timestamp.utc < end
            ]
            times = [e.timestamp.utc for e in admitted if e.timestamp.utc is not None]
            expected = Counter(
                next(i for i, b in enumerate(p.buckets) if b.start_utc <= t < b.end_utc)
                for t in times
            )
            assert [b.count for b in p.buckets] == [expected[i] for i in range(len(p.buckets))]
            assert p.status_counts.n_counted == len(admitted)
            for b in p.buckets:
                sel = TimelineSelection(
                    kind="dated",
                    start_utc=b.start_utc,
                    end_utc=b.end_utc,
                    include_assumed=include_assumed,
                )
                assert len(select(events, sel)) == b.count
                # A bucket's key is the same at its first and its last instant.
                assert _oracle_key(b.start_utc, tz, g) == _oracle_key(
                    b.end_utc - timedelta(microseconds=1), tz, g
                )
            assert len(select(events, p.undated_selection)) == (
                p.status_counts.n_undated_missing + p.status_counts.n_undated_invalid
            )


_MIXED_KINDS = ("message", "record", "image", "unsupported")
_MIXED_STATUSES = (
    "explicit",
    "explicit",
    "assumed",
    "assumed",
    "absent",
    "unreadable",
    "native_only",
    "not_read",
)


def _mixed_record(rng: random.Random, start: datetime, end: datetime) -> tuple[TimedRecord, int]:
    status: Any = rng.choice(_MIXED_STATUSES)
    kind: Any = rng.choice(_MIXED_KINDS)
    ordinal = rng.randrange(10**6)
    if status in ("native_only", "not_read"):
        return TimedRecord(kind=kind, timestamp=None, status=status), ordinal
    if status in ("absent", "unreadable"):
        ts = Timestamp(utc=None, status="unknown", reason=status)
    else:
        utc = start + (end - start) * rng.uniform(-0.2, 1.2)
        reason = "zoneless_read_as_utc" if status == "assumed" else None
        ts = Timestamp(utc=utc, status=status, reason=reason)
    return TimedRecord(kind=kind, timestamp=ts, status=status), ordinal


def test_mixed_kind_counts_lanes_and_selections_match_brute_force() -> None:
    """RP11: records of every evidence type (explicit, assumed, unknown, native-only and
    not-read times) in random zones and granularities. Every bucket, every lane cell and the
    undated list equal an independent scan, and each drilldown lists exactly those records."""
    rng = random.Random(1103)
    for trial, name in enumerate(_TRICKY + _zones(rng)[len(_TRICKY) : len(_TRICKY) + 10]):
        g = _GRANULARITIES[trial % 4]
        tz = zone(name)
        start = datetime(2012, 1, 1, tzinfo=UTC) + timedelta(
            seconds=rng.randrange(14 * 365 * 86400)
        )
        end = start + _SPAN[g] * rng.random() + timedelta(seconds=1)
        records = [_mixed_record(rng, start, end) for _ in range(300)]
        timed = [r for r, _ in records]
        for include_assumed in (False, True):
            for bounds in ((start, end), (None, None)):
                p = aggregate_mixed(
                    timed,
                    kinds=(),
                    timezone=name,
                    granularity=g,
                    include_assumed=include_assumed,
                    start=bounds[0],
                    end=bounds[1],
                )
                buckets = p.timeline.buckets
                statuses = ("explicit", "assumed") if include_assumed else ("explicit",)

                def admitted(
                    r: TimedRecord, lo: datetime, hi: datetime, statuses: tuple[str, ...] = statuses
                ) -> bool:
                    t = r.timestamp
                    return (
                        t is not None
                        and t.status in statuses
                        and t.utc is not None
                        and lo <= t.utc < hi
                    )

                for i, b in enumerate(buckets):
                    want = [r for r in timed if admitted(r, b.start_utc, b.end_utc)]
                    assert b.count == len(want), (name, g, i)
                    by_kind = Counter(r.kind for r in want)
                    assert {lane.kind: lane.counts[i] for lane in p.lanes} == {
                        k: by_kind[k] for k in {lane.kind for lane in p.lanes}
                    }
                    sel = TimelineSelection(
                        kind="dated",
                        start_utc=b.start_utc,
                        end_utc=b.end_utc,
                        include_assumed=include_assumed,
                    )
                    assert select_by(timed, sel, lambda r: r.timestamp) == want
                    assert _oracle_key(b.start_utc, tz, g) == _oracle_key(
                        b.end_utc - timedelta(microseconds=1), tz, g
                    )
                undated = [r for r in timed if r.timestamp is None or r.timestamp.utc is None]
                assert p.status_counts.n_undated == len(undated)
                assert select_by(timed, p.timeline.undated_selection, lambda r: r.timestamp) == (
                    undated
                )
                assert p.status_counts.n_native_only == sum(
                    r.status == "native_only" for r in timed
                )
                assert p.status_counts.n_not_read == sum(r.status == "not_read" for r in timed)
                assert sum(lane.status_counts.n_records for lane in p.lanes) == len(timed)
                # The buckets are exactly the Phase 02 timeline of the placed records.
                only_timed = aggregate(
                    [
                        _event(i, r.timestamp.utc, r.timestamp.status, r.timestamp.reason)
                        for i, (r, _) in enumerate(records)
                        if r.timestamp is not None
                    ],
                    timezone=name,
                    granularity=g,
                    include_assumed=include_assumed,
                    start=bounds[0],
                    end=bounds[1],
                )
                assert only_timed.buckets == buckets
                assert only_timed.status_counts == p.timeline.status_counts


def test_bucket_limit_and_clipping() -> None:
    tz = zone(NY)
    with pytest.raises(TooManyBuckets):
        bins(datetime(2020, 1, 1, tzinfo=UTC), datetime(2030, 1, 1, tzinfo=UTC), tz, "hour")
    exact = bins(
        datetime(2025, 1, 1, 5, tzinfo=UTC),
        datetime(2025, 1, 1, 5, tzinfo=UTC) + timedelta(hours=TIMELINE_BUCKETS_MAX),
        tz,
        "hour",
    )
    assert len(exact) == TIMELINE_BUCKETS_MAX
    part = bins(
        datetime(2025, 1, 1, 5, 30, tzinfo=UTC), datetime(2025, 1, 3, 10, tzinfo=UTC), tz, "day"
    )
    assert [b.clipped for b in part] == [True, False, True]


def test_timeline_result_is_a_plain_analysis_result(cc: TestClient) -> None:
    case_id = _csv_case(cc, [("dock-a", "2026-02-01T10:00:00+00:00")])
    result = _timeline(cc, case_id)["result"]
    assert TimelineResult.model_validate(result).result_id == result["result_id"]
    assert AnalysisResult.model_validate(result).result_id == result["result_id"]


def test_timeline_errors_use_the_envelope(cc: TestClient) -> None:
    case_id = _csv_case(cc, [("dock-a", "2026-02-01T10:00:00+00:00")])
    url = f"/v1/cases/{case_id}/timeline"

    def code(r: Any) -> tuple[int, str]:
        return r.status_code, r.json()["code"]

    assert code(cc.get(url, params={"tz": "Mars/Olympus"})) == (400, "invalid_timezone")
    assert code(cc.get(url, params={"tz": "../../etc/passwd"})) == (400, "invalid_timezone")
    many = {"granularity": "hour", "start": "2020-01-01T00:00:00Z", "end": "2026-01-01T00:00:00Z"}
    assert code(cc.get(url, params=many)) == (400, "too_many_buckets")
    assert code(cc.get(url, params={"start": "2026-02-01T00:00:00"})) == (400, "invalid_scope")
    assert code(cc.get(url, params={"snapshot_id": "a" * 32})) == (409, "snapshot_changed")
    records = f"/v1/cases/{case_id}/timeline/records"
    assert code(cc.get(records)) == (400, "malformed_request")  # snapshot_id is required
    snap = _timeline(cc, case_id)["result"]["snapshot_id"]
    assert code(cc.get(records, params={"snapshot_id": "b" * 32})) == (409, "snapshot_changed")
    first = cc.get(records, params={"snapshot_id": snap, "limit": 1}).json()
    assert first["next_cursor"] is None and first["n_records"] == 1
    # A cursor from one selection never continues another.
    two = _csv_case(cc, [("dock-a", "2026-02-01T10:00:00+00:00")] * 3)
    snap2 = _timeline(cc, two)["result"]["snapshot_id"]
    page = cc.get(
        f"/v1/cases/{two}/timeline/records", params={"snapshot_id": snap2, "limit": 1}
    ).json()
    other = cc.get(
        f"/v1/cases/{two}/timeline/records",
        params={"snapshot_id": snap2, "include_assumed": True, "cursor": page["next_cursor"]},
    )
    assert code(other) == (400, "cursor_mismatch")


def test_snapshot_change_stops_a_drilldown(cc: TestClient) -> None:
    case_id = _csv_case(cc, [("dock-a", "2026-02-01T10:00:00+00:00")])
    snap = _timeline(cc, case_id)["result"]["snapshot_id"]
    extra = "who,at,thread,body\ndock-c,2026-02-01T12:00:00+00:00,t1,synthetic other line\n"
    data = {"file_id": "E2", "mapping": json.dumps(MAPPING), "mapping_source": "examiner"}
    files = {"file": ("more.csv", extra.encode(), "text/csv")}
    assert cc.post(f"/v1/cases/{case_id}/files", files=files, data=data).status_code == 201
    r = cc.get(f"/v1/cases/{case_id}/timeline/records", params={"snapshot_id": snap})
    assert r.status_code == 409 and r.json()["code"] == "snapshot_changed"


# -- Harbour Dispatch walkthrough ---------------------------------------------------------------


def test_harbour_dispatch_walkthrough(cc: TestClient, caplog: pytest.LogCaptureFixture) -> None:
    case_id = _case(cc, HARBOUR)

    # 1. E1 only: its dated records, against the fixture refs.
    e1 = _timeline(cc, case_id, file_id="E1", granularity="hour")
    payload = e1["result"]["payload"]
    assert payload["status_counts"]["n_records"] == len(EXP["rows"]["E1"])
    assert payload["status_counts"]["n_counted"] == len(EXP["rows"]["E1"])
    assert payload["status_counts"]["n_undated_missing"] == 0
    dated = _records(
        cc,
        case_id,
        snapshot_id=e1["result"]["snapshot_id"],
        file_id="E1",
        start=payload["range_start_utc"],
        end=payload["range_end_utc"],
    )
    assert _refs(dated) == [("E1", r["row_index"]) for r in EXP["rows"]["E1"]]
    assert [e["timestamp"]["utc"].replace("Z", "+00:00") for e in dated] == [
        r["timestamp_utc"] for r in EXP["rows"]["E1"]
    ]
    _assert_drilldowns_reproduce(cc, case_id, e1)

    # 2. Add E2: its undated records appear in the separate list, unaffected by the range.
    both = _timeline(cc, case_id, granularity="day")
    sc = both["result"]["payload"]["status_counts"]
    e2_unknown = [r for r in EXP["rows"]["E2"] if r["timestamp_status"] == "unknown"]
    assert sc["n_undated_missing"] + sc["n_undated_invalid"] == len(e2_unknown)
    assert sc["n_undated_missing"] == sum(r["timestamp_reason"] == "absent" for r in e2_unknown)
    undated = _records(cc, case_id, kind="undated", snapshot_id=both["result"]["snapshot_id"])
    assert _refs(undated) == [("E2", r["row_index"]) for r in e2_unknown]
    # The exact repeat of an E1 dispatch in E2 stays a separate record (assumed time, so
    # counted only with the opt-in).
    (repeat_e1, repeat_e2) = EXP["exact_repeats"][0]
    opted = _timeline(cc, case_id, granularity="day", include_assumed=True)
    harbour_rows = EXP["rows"]["E1"] + EXP["rows"]["E2"]
    assert opted["result"]["payload"]["status_counts"]["n_counted"] == sum(
        r["timestamp_status"] != "unknown" for r in harbour_rows
    )
    opted_refs = _refs(
        _records(
            cc,
            case_id,
            limit=200,
            snapshot_id=opted["result"]["snapshot_id"],
            include_assumed=True,
        )
    )
    assert tuple(repeat_e1) in opted_refs and tuple(repeat_e2) in opted_refs
    _assert_drilldowns_reproduce(cc, case_id, both)
    _assert_drilldowns_reproduce(cc, case_id, opted)

    # 3. Brush a range around the explicit reply and open it from the table.
    reply = next(r for r in EXP["rows"]["E1"] if r["reply"] and r["reply"]["status"] == "resolved")
    at = datetime.fromisoformat(reply["timestamp_utc"])
    brush: dict[str, Any] = {
        "start": (at - timedelta(minutes=5)).isoformat(),
        "end": (at + timedelta(minutes=5)).isoformat(),
    }
    brushed = _timeline(cc, case_id, granularity="hour", **brush)
    buckets = brushed["result"]["payload"]["buckets"]
    assert [(b["count"], b["clipped"]) for b in buckets] == [(1, True)]
    rows = _records(cc, case_id, snapshot_id=brushed["result"]["snapshot_id"], **brush)
    assert _refs(rows) == [("E1", reply["row_index"])]
    assert rows[0]["reply"]["status"] == "resolved"
    opened = _view(cc, case_id, rows[0]["ref"])
    assert opened.status_code == 200 and opened.json()["event"]["ref"] == rows[0]["ref"]

    # No message text in any timeline payload or log line.
    blob = json.dumps([e1, both, opted, brushed, undated, rows])
    assert not any(t in blob for t in TEXTS)
    assert not any(t in rec.getMessage() for rec in caplog.records for t in TEXTS)


def test_account_scope_limits_counts_and_undated_list(cc: TestClient) -> None:
    case_id = _case(cc, HARBOUR)
    body = _timeline(cc, case_id)
    all_e2 = _records(cc, case_id, kind="undated", snapshot_id=body["result"]["snapshot_id"])
    account = all_e2[0]["account"]["account_ref"]
    scoped = _timeline(cc, case_id, account_ref=account)
    sc = scoped["result"]["payload"]["status_counts"]
    assert sc["n_undated_missing"] + sc["n_undated_invalid"] == 1
    _assert_drilldowns_reproduce(cc, case_id, scoped)


def test_cached_projection_never_outlives_its_source(cc: TestClient, tmp_path: Path) -> None:
    """A warm timeline re-checks each exhibit's bytes: changed or removed ones are unavailable."""
    case_id = _case(cc, HARBOUR)
    warm = _timeline(cc, case_id)
    assert warm["result"]["status"] == "ready"
    assert _timeline(cc, case_id)["result"]["result_id"] == warm["result"]["result_id"]
    path = tmp_path / "store" / case_id / "files" / "E2.bin"
    path.write_bytes(path.read_bytes() + b"\n")
    changed = _timeline(cc, case_id)
    assert {s["file_id"]: s["reason"] for s in changed["sources"]}["E2"] == "source_changed"
    assert changed["result"]["status"] == "partial"
    assert changed["result"]["reasons"] == ["source_unavailable"]
    path.unlink()
    r = cc.get(f"/v1/cases/{case_id}/timeline", params={"file_id": "E2"})
    assert r.status_code == 409 and r.json()["code"] == "source_unavailable"
    assert cc.delete(f"/v1/cases/{case_id}").status_code in (200, 204)
    assert cc.get(f"/v1/cases/{case_id}/timeline").status_code == 404
