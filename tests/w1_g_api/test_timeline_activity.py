"""Phase 02 timeline (handoff 3): weekday x local-hour heatmap, event windows and turn latency.

Covers the heatmap, latency and event rows of the roadmap's "Fixtures and gates" table, a
brute-force minute scan for heatmap cells over random windows and zones, cell drilldowns that
reproduce every count, coverage declarations, and Harbour Dispatch at the API level. Every file
and name here is synthetic.
"""

from __future__ import annotations

import json
import random
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from textstyle_api.audit import AuditLog
from textstyle_api.settings import Settings
from textstyle_core.activity import heatmap
from textstyle_core.schemas import EvidenceEvent
from textstyle_core.schemas.activity import (
    CoverageInterval,
    EventWindowsResult,
    HeatmapResult,
    TurnLatencyResult,
)
from textstyle_core.timeline import zone

from .conftest import FakeClock
from .test_evidence_foundation import HARBOUR, TEXTS, _case
from .test_timeline import _records, _scope_params

MAPPING = {"speaker": "who", "text": "body", "timestamp": "at", "conversation_id": "thread"}
NY = "America/New_York"
SUNDAY = 6


def ev(file_id: str, row: int, account: str, t: datetime) -> EvidenceEvent:
    """A metadata-only event with an explicit time (core-level tests)."""
    return EvidenceEvent.model_validate(
        {
            "ref": {
                "case_id": "0" * 32,
                "file_id": file_id,
                "file_sha256": "0" * 64,
                "parse_revision": "0" * 32,
                "row_index": row,
            },
            "importer": "mapped",
            "evidence_kind": "mapped_record",
            "account": {
                "account_ref": account.ljust(32, "0")[:32],
                "namespace_kind": "exhibit",
                "namespace": f"exhibit:{file_id}",
            },
            "account_label": "synthetic",
            "timestamp": {"utc": t, "status": "explicit"},
            "text": {"eligible": True},
        }
    )


@pytest.fixture
def cc(make_client: Callable[..., TestClient], tmp_path: Path, clock: FakeClock) -> TestClient:
    return make_client(settings=Settings(cases_dir=tmp_path / "store"), audit=AuditLog(clock))


def _rows_case(c: TestClient, rows: list[tuple[str, str, str]]) -> str:
    """A case with one mapped CSV exhibit E1: (account, time as written, thread) per row."""
    r = c.post("/v1/cases", json={"name": "Activity synthetic"})
    assert r.status_code == 201, r.text
    case_id: str = r.json()["case_id"]
    lines = ["who,at,thread,body"] + [
        f"{who},{at},{thread},synthetic line number {i} about the tide tables"
        for i, (who, at, thread) in enumerate(rows)
    ]
    data = {"file_id": "E1", "mapping": json.dumps(MAPPING), "mapping_source": "examiner"}
    files = {"file": ("log.csv", ("\n".join(lines) + "\n").encode(), "text/csv")}
    r = c.post(f"/v1/cases/{case_id}/files", files=files, data=data)
    assert r.status_code == 201, r.text
    return case_id


def _get(c: TestClient, case_id: str, what: str, **params: Any) -> dict[str, Any]:
    r = c.get(f"/v1/cases/{case_id}/timeline/{what}", params=params)
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    body: dict[str, Any] = r.json()
    return body


def _cell(payload: dict[str, Any], weekday: int, hour: int) -> dict[str, Any]:
    cell: dict[str, Any] = payload["cells"][weekday * 24 + hour]
    assert (cell["weekday"], cell["hour"]) == (weekday, hour)
    return cell


def _cell_records(
    c: TestClient, case_id: str, body: dict[str, Any], cell: dict[str, Any]
) -> list[dict[str, Any]]:
    sel = cell["selection"]
    return _records(
        c,
        case_id,
        snapshot_id=body["result"]["snapshot_id"],
        start=sel["start_utc"],
        end=sel["end_utc"],
        include_assumed=sel["include_assumed"],
        tz=sel["local_cell"]["timezone"],
        local_weekday=sel["local_cell"]["weekday"],
        local_hour=sel["local_cell"]["hour"],
        **_scope_params(body["result"]),
    )


# -- heatmap fixture rows -----------------------------------------------------------------------


def test_fall_back_hour_gets_both_instances_and_two_covered_hours(cc: TestClient) -> None:
    case_id = _rows_case(
        cc,
        [
            ("dock-a", "2025-11-02T05:15:00+00:00", "t1"),
            ("dock-a", "2025-11-02T06:15:00+00:00", "t1"),
        ],
    )
    day = {"start": "2025-11-02T04:00:00+00:00", "end": "2025-11-03T05:00:00+00:00"}
    body = _get(
        cc,
        case_id,
        "heatmap",
        tz=NY,
        coverage=[f"E1/{day['start']}/{day['end']}"],
        **day,
    )
    HeatmapResult.model_validate(body["result"])
    payload = body["result"]["payload"]
    assert payload["coverage_status"] == "declared_common"
    cell = _cell(payload, SUNDAY, 1)
    assert cell["count"] == 2
    assert cell["elapsed_seconds"] == cell["covered_seconds"] == 7200
    assert sum(c["elapsed_seconds"] for c in payload["cells"]) == 25 * 3600
    assert len(_cell_records(cc, case_id, body, cell)) == 2
    # without a declaration, covered time is unknown, never zero or elapsed
    plain = _get(cc, case_id, "heatmap", tz=NY, **day)["result"]["payload"]
    assert plain["coverage_status"] == "not_declared"
    assert _cell(plain, SUNDAY, 1)["covered_seconds"] is None


def test_spring_forward_skipped_hour_has_no_exposure(cc: TestClient) -> None:
    case_id = _rows_case(
        cc,
        [
            ("dock-a", "2025-03-09T06:50:00+00:00", "t1"),
            ("dock-a", "2025-03-09T07:10:00+00:00", "t1"),
        ],
    )
    payload = _get(
        cc,
        case_id,
        "heatmap",
        tz=NY,
        start="2025-03-09T05:00:00+00:00",
        end="2025-03-10T04:00:00+00:00",
    )["result"]["payload"]
    assert _cell(payload, SUNDAY, 1)["count"] == 1
    assert _cell(payload, SUNDAY, 3)["count"] == 1
    assert _cell(payload, SUNDAY, 2)["count"] == 0
    assert _cell(payload, SUNDAY, 2)["elapsed_seconds"] == 0
    assert sum(c["elapsed_seconds"] for c in payload["cells"]) == 23 * 3600


def test_heatmap_coverage_is_not_pooled_across_differing_sources() -> None:
    t = datetime(2025, 1, 6, 9, tzinfo=UTC)
    events = [ev("E1", 0, "a", t), ev("E2", 0, "b", t)]

    cov = [CoverageInterval(file_id="E1", start_utc=t, end_utc=t + timedelta(hours=1))]
    p = heatmap(
        events, timezone="UTC", include_assumed=False, source_ids=["E1", "E2"], coverage=cov
    )
    assert p.coverage_status == "differs_across_sources"
    assert all(c.covered_seconds is None for c in p.cells)
    both = [*cov, CoverageInterval(file_id="E2", start_utc=t, end_utc=t + timedelta(hours=1))]
    p = heatmap(
        events, timezone="UTC", include_assumed=False, source_ids=["E1", "E2"], coverage=both
    )
    assert p.coverage_status == "declared_common"


ZONES = [
    "UTC",
    NY,
    "Europe/London",
    "Australia/Lord_Howe",
    "Pacific/Chatham",
    "Asia/Kathmandu",
    "Africa/Casablanca",
    "Antarctica/Troll",
    "America/St_Johns",
    "Pacific/Apia",
]


def test_heatmap_matches_a_brute_force_minute_scan() -> None:
    rng = random.Random(7)
    for _ in range(25):
        tz_name = rng.choice(ZONES)
        tz = zone(tz_name)
        start = datetime(2024, 1, 1, tzinfo=UTC) + timedelta(minutes=rng.randrange(0, 3 * 525600))
        length = timedelta(minutes=rng.randrange(60, 4 * 1440))
        end = start + length
        times = [
            start + timedelta(seconds=rng.randrange(0, int(length.total_seconds())))
            for _ in range(40)
        ]
        outside = [start - timedelta(hours=3), end + timedelta(minutes=5)]
        events = [ev("E1", i, "a", t) for i, t in enumerate(times + outside)]
        p = heatmap(
            events, timezone=tz_name, include_assumed=False, source_ids=["E1"], start=start, end=end
        )
        want_counts = Counter((t.astimezone(tz).weekday(), t.astimezone(tz).hour) for t in times)
        elapsed: Counter[tuple[int, int]] = Counter()
        t = start
        while t < end:  # start is whole minutes, so each minute lies in one local hour
            local = t.astimezone(tz)
            elapsed[(local.weekday(), local.hour)] += 60
            t += timedelta(minutes=1)
        for c in p.cells:
            assert c.count == want_counts[(c.weekday, c.hour)], (tz_name, c)
            assert c.elapsed_seconds == elapsed[(c.weekday, c.hour)], (tz_name, c)
        assert p.status_counts.n_counted == 40
        assert p.status_counts.n_dated_outside_range == 2


def test_every_cell_drills_into_exactly_its_records(cc: TestClient) -> None:
    base = datetime(2025, 11, 1, 20, tzinfo=UTC)
    rows = [
        ("dock-a" if i % 3 else "dock-b", (base + timedelta(minutes=37 * i)).isoformat(), "t1")
        for i in range(60)
    ]
    case_id = _rows_case(cc, rows)
    body = _get(cc, case_id, "heatmap", tz=NY)
    payload = body["result"]["payload"]
    seen: list[tuple[str, int]] = []
    for cell in payload["cells"]:
        if cell["count"]:
            recs = _cell_records(cc, case_id, body, cell)
            assert len(recs) == cell["count"]
            seen += [(r["ref"]["file_id"], r["ref"]["row_index"]) for r in recs]
    assert len(seen) == len(set(seen)) == payload["status_counts"]["n_counted"] == 60


# -- latency fixture rows -----------------------------------------------------------------------


def test_latency_runs_median_and_account_filter(cc: TestClient) -> None:
    case_id = _rows_case(
        cc,
        [
            ("a", "2025-05-01T00:00:00+00:00", "t1"),
            ("a", "2025-05-01T00:01:00+00:00", "t1"),
            ("b", "2025-05-01T00:03:00+00:00", "t1"),
            ("a", "2025-05-01T00:06:00+00:00", "t1"),
            ("a", "2025-05-01T01:00:00+00:00", "t2"),
            ("b", "2025-05-01T01:00:00+00:00", "t2"),
        ],
    )
    body = _get(cc, case_id, "latency")
    TurnLatencyResult.model_validate(body["result"])
    convs = body["result"]["payload"]["conversations"]
    assert len(convs) == 2
    one = next(c for c in convs if c["n_records"] == 4)
    assert one["status"] == "measured"
    assert [t["seconds"] for t in one["transitions"]] == [120.0, 180.0]
    assert one["median_seconds"] == 150.0
    assert (one["min_seconds"], one["max_seconds"]) == (120.0, 180.0)
    rows = (
        [t["preceding"]["row_index"] for t in one["transitions"]],
        [t["opening"]["row_index"] for t in one["transitions"]],
    )
    assert rows == ([1, 2], [2, 3])
    tied = next(c for c in convs if c["n_records"] == 2)
    assert tied["n_transitions"] == 0 and tied["median_seconds"] is None
    assert tied["skipped"] == [{"reason": "timestamp_tie", "count": 1}]

    a_ref = one["transitions"][1]["opening_account_ref"]
    only_a = _get(cc, case_id, "latency", account_ref=[a_ref])["result"]["payload"]
    one_a = next(c for c in only_a["conversations"] if c["n_records"] == 4)
    assert [t["seconds"] for t in one_a["transitions"]] == [180.0]
    assert one_a["n_other_responders"] == 1


def test_latency_withholds_a_conversation_with_an_undated_row(cc: TestClient) -> None:
    case_id = _rows_case(
        cc,
        [
            ("a", "2025-05-01T00:00:00+00:00", "t1"),
            ("b", "", "t1"),
            ("a", "2025-05-01T00:06:00+00:00", "t1"),
            ("a", "2025-05-01T00:00:00", "t2"),
            ("b", "2025-05-01T00:02:00", "t2"),
        ],
    )
    convs = _get(cc, case_id, "latency")["result"]["payload"]["conversations"]
    by_n = {c["n_records"]: c for c in convs}
    assert by_n[3]["status"] == "withheld" and by_n[3]["withheld_reason"] == "undated_row"
    assert by_n[2]["withheld_reason"] == "assumed_time_excluded"
    opt_in = _get(cc, case_id, "latency", include_assumed=True)["result"]["payload"]
    two = next(c for c in opt_in["conversations"] if c["n_records"] == 2)
    assert two["status"] == "measured" and two["median_seconds"] == 120.0


def test_latency_respects_range_and_declared_gaps(cc: TestClient) -> None:
    case_id = _rows_case(
        cc,
        [
            ("a", "2025-05-01T00:00:00+00:00", "t1"),
            ("b", "2025-05-01T00:10:00+00:00", "t1"),
            ("a", "2025-05-01T02:00:00+00:00", "t1"),
        ],
    )
    ranged = _get(
        cc, case_id, "latency", start="2025-05-01T00:00:00+00:00", end="2025-05-01T01:00:00+00:00"
    )["result"]["payload"]["conversations"][0]
    assert ranged["n_transitions"] == 1
    assert ranged["skipped"] == [{"reason": "outside_range", "count": 1}]
    gap = _get(
        cc,
        case_id,
        "latency",
        coverage=["E1/2025-05-01T00:00:00+00:00/2025-05-01T01:00:00+00:00"],
    )["result"]["payload"]
    assert gap["coverage_basis"] == "request_declared"
    assert gap["conversations"][0]["skipped"] == [{"reason": "coverage_gap", "count": 1}]


# -- event windows fixture row ------------------------------------------------------------------


EVENT_ROWS = [
    ("a", f"2025-06-01T{hm}:00+00:00", "t1") for hm in ("11:00", "11:59", "12:00", "12:05", "13:00")
]


def test_event_windows_counts_and_rates_only_under_full_coverage(cc: TestClient) -> None:
    case_id = _rows_case(cc, EVENT_ROWS)
    q = {"event": "2025-06-01T12:00:00+00:00", "duration_seconds": 3600, "tz": NY}
    body = _get(cc, case_id, "event", **q)
    EventWindowsResult.model_validate(body["result"])
    p = body["result"]["payload"]
    before, after = p["windows"]
    assert (before["count"], after["count"], p["count_difference"]) == (2, 2, 0)
    assert before["start_utc"].startswith("2025-06-01T11:00:00")
    assert after["end_utc"].startswith("2025-06-01T13:00:00")
    assert before["start_local"] == "2025-06-01T07:00:00-04:00"
    assert p["sources"][0]["rate_status"] == "coverage_not_declared"
    assert p["sources"][0]["before_per_covered_hour"] is None
    assert p["event_label_is_annotation"] is True

    full = _get(
        cc, case_id, "event", coverage=["E1/2025-06-01T10:00:00Z/2025-06-01T14:00:00Z"], **q
    )
    s = full["result"]["payload"]["sources"][0]
    assert s["rate_status"] == "compared"
    assert (s["before_per_covered_hour"], s["after_per_covered_hour"]) == (2.0, 2.0)
    assert s["rate_difference_per_covered_hour"] == 0.0

    cut = _get(cc, case_id, "event", coverage=["E1/2025-06-01T10:00:00Z/2025-06-01T12:30:00Z"], **q)
    cp = cut["result"]["payload"]
    assert (cp["windows"][0]["count"], cp["windows"][1]["count"]) == (2, 2)
    s = cp["sources"][0]
    assert s["rate_status"] == "incomplete_coverage"
    assert (s["before_covered_seconds"], s["after_covered_seconds"]) == (3600, 1800)
    assert s["before_per_covered_hour"] is None and s["rate_difference_per_covered_hour"] is None

    # Two disjoint declarations in one request (the UI sends several): carried, no 500.
    two = [
        "E1/2025-06-01T10:00:00Z/2025-06-01T11:30:00Z",
        "E1/2025-06-01T11:45:00Z/2025-06-01T14:00:00Z",
    ]
    for what in ("heatmap", "latency"):
        got = _get(cc, case_id, what, coverage=two)["result"]["payload"]
        assert len(got["declared_coverage"]) == 2
    pair = _get(cc, case_id, "event", coverage=two, **q)["result"]["payload"]
    assert len(pair["declared_coverage"]) == 2
    s = pair["sources"][0]
    assert s["rate_status"] == "incomplete_coverage"
    assert (s["before_covered_seconds"], s["after_covered_seconds"]) == (2700, 3600)

    for w in p["windows"]:
        sel = w["selection"]
        recs = _records(
            cc,
            case_id,
            snapshot_id=body["result"]["snapshot_id"],
            start=sel["start_utc"],
            end=sel["end_utc"],
        )
        assert len(recs) == w["count"]


@pytest.mark.parametrize(
    ("what", "params", "status", "code"),
    [
        (
            "event",
            {"event": "2025-06-01T12:00:00", "duration_seconds": 3600},
            400,
            "invalid_event_time",
        ),
        (
            "event",
            {"event": "2025-06-01T12:00:00Z", "duration_seconds": 3600, "tz": "Mars/Base"},
            400,
            "invalid_timezone",
        ),
        (
            "heatmap",
            {"coverage": ["E1/2025-06-01T12:00:00/2025-06-01T13:00:00Z"]},
            400,
            "invalid_coverage",
        ),
        (
            "heatmap",
            {"coverage": ["E1/2025-06-01T13:00:00Z/2025-06-01T12:00:00Z"]},
            400,
            "invalid_coverage",
        ),
        (
            "heatmap",
            {"coverage": ["E7/2025-06-01T12:00:00Z/2025-06-01T13:00:00Z"]},
            422,
            "coverage_outside_scope",
        ),
        (
            "heatmap",
            {"start": "2020-01-01T00:00:00Z", "end": "2025-01-01T00:00:00Z"},
            400,
            "range_too_long",
        ),
        ("records", {"tz": NY, "local_weekday": 1}, 400, "invalid_selection"),
        (
            "records",
            {"kind": "undated", "tz": NY, "local_weekday": 1, "local_hour": 2},
            400,
            "invalid_selection",
        ),
    ],
)
def test_errors(cc: TestClient, what: str, params: dict[str, Any], status: int, code: str) -> None:
    case_id = _rows_case(cc, EVENT_ROWS)
    if what == "records":
        snap = _get(cc, case_id, "heatmap")["result"]["snapshot_id"]
        params = {"snapshot_id": snap, **params}
    r = cc.get(f"/v1/cases/{case_id}/timeline/{what}", params=params)
    assert r.status_code == status, r.text
    assert r.json()["code"] == code


def test_harbour_dispatch_activity_has_no_text(
    cc: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    case_id = _case(cc, HARBOUR)
    heat = _get(cc, case_id, "heatmap", tz=NY, include_assumed=True)
    lat = _get(cc, case_id, "latency", include_assumed=True)
    evt = _get(cc, case_id, "event", event="2026-03-01T07:42:00Z", duration_seconds=3600)
    for body, cls in ((heat, HeatmapResult), (lat, TurnLatencyResult), (evt, EventWindowsResult)):
        cls.model_validate(body["result"])
    sc = heat["result"]["payload"]["status_counts"]
    assert sum(c["count"] for c in heat["result"]["payload"]["cells"]) == sc["n_counted"]
    blob = json.dumps([heat, lat, evt])
    assert not any(t in blob for t in TEXTS)
    assert not any(t in rec.getMessage() for rec in caplog.records for t in TEXTS)
