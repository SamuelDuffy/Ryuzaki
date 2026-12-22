"""Carrier CDR fixtures for the two documented export profiles (SYNTHETIC ONLY: every number is
in the Ofcom drama range +44 7700 900xxx, and no real carrier's layout is copied).
Deterministic: no clock, no network, no third-party libraries.

    uv run python scripts/make_cdr_fixtures.py
    # -> tests/fixtures/synthetic_only/cdr_carrier/

One served line, +447700900101, exported twice with overlapping periods:

- `profile-a.csv` (`cdr_profile_a_v1`): UTC (`Z`) and offset times, MO/MT and VOICE/SMS codes,
  E.164 numbers, durations in seconds, first/last cell global ids. Edge rows: an undocumented
  direction code, a short (malformed) row, a time without an offset, an unreadable time, an
  unreadable cell id (a note, not an exclusion), a withheld caller, and the same SMS twice.
- `profile-b.csv` (`cdr_profile_b_v1`): local Europe/London wall times across the 25 October
  2026 clock change, MOC/MTC/SMS-MO/SMS-MT, international digits without `+`, HH:MM:SS, LAC and
  cell id. Edge rows: a repeated local hour, a skipped local hour (29 March 2026), an
  undocumented call type, an unreadable duration and a national-format number.

`expected.json` is written by hand below (`KNOWN`, `EXPECTED_A`, `EXPECTED_B`, `CASE`), never
computed by the reader, so tests check the normalizer against an independent statement of what
each row is.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "tests" / "fixtures" / "synthetic_only" / "cdr_carrier"
SERVED = "+447700900101"

A_HEADER = (
    "record_id,start_time_utc,direction,service,served_msisdn,other_party,duration_s,"
    "first_cgi,last_cgi"
)
A_ROWS = [
    "A-001,2026-10-20T08:15:00Z,MO,VOICE,+447700900101,+447700900202,125,234-15-1001-2,234-15-1001-3",
    "A-002,2026-10-20T09:02:30Z,MT,SMS,+447700900101,+447700900303,0,234-15-1001-2,",
    "A-003,2026-10-21T17:40:05Z,MT,VOICE,+447700900101,+447700900202,600,1001/2,234-15-1002-1",
    "A-004,2026-10-22T10:00:00,MO,VOICE,+447700900101,+447700900404,12,234-15-1001-2,",
    "A-005,2026-10-22T12:00:00Z,MT,VOICE,+447700900101,withheld,30,234-15-1001-2,",
    "A-006,2026-10-22T13:00:00Z,FWD,VOICE,+447700900101,+447700900202,40,234-15-1001-2,",
    "A-007,2026-10-23T22:10:00+01:00,MO,VOICE,+447700900101,+447700900404,47,234-15-1003-1,",
    "A-008,2026-10-23T23:00:00Z,MO,VOICE,+447700900101",
    "A-009,2026-13-01T00:00:00Z,MO,SMS,+447700900101,+447700900303,0,,",
    "A-010,2026-10-24T23:30:00Z,MO,VOICE,+447700900101,+447700900202,310,234-15-1001-2,234-15-1001-2",
    "A-011,2026-10-25T00:45:00Z,MO,SMS,+447700900101,+447700900303,0,234-15-1001-2,",
    "A-012,2026-10-25T10:00:00Z,MT,VOICE,+447700900101,+447700900404,95,234-15-1002-1,234-15-1002-1",
    "A-002,2026-10-20T09:02:30Z,MT,SMS,+447700900101,+447700900303,0,234-15-1001-2,",
]
B_HEADER = "Seq No,Call Start,Call Type,Calling Number,Called Number,Duration,LAC,Cell ID"
B_ROWS = [
    "B-1,29/03/2026 01:30:00,MOC,447700900101,447700900202,00:00:20,1001,2",
    "B-2,25/10/2026 00:30:00,MOC,447700900101,447700900202,00:05:10,1001,2",
    "B-3,25/10/2026 01:45:00,SMS-MO,447700900101,447700900303,00:00:00,1001,2",
    "B-4,25/10/2026 10:00:00,MTC,447700900404,447700900101,00:01:35,1002,1",
    "B-5,26/10/2026 12:00:00,MOC,447700900101,447700900202,00:01:01,1001,3",
    "B-6,26/10/2026 15:00:00,MOC,447700900101,07700900606,00:00:20,1001,2",
    "B-7,26/10/2026 16:00:00,FWD,447700900101,447700900202,00:00:40,1001,2",
    "B-8,26/10/2026 17:00:00,MTC,447700900303,447700900101,1:5,1001,2",
    "B-9,27/10/2026 07:05:00,SMS-MT,447700900505,447700900101,00:00:00,,",
]

# The call events these exports describe, by hand (UTC). `rows` names every normalized copy.
KNOWN: list[dict[str, Any]] = [
    {
        "id": "K01",
        "utc": "2026-10-20T08:15:00Z",
        "type": "voice",
        "dir": "outgoing",
        "other": "+447700900202",
        "s": 125,
        "rows": ["A:0"],
    },
    {
        "id": "K02",
        "utc": "2026-10-20T09:02:30Z",
        "type": "sms",
        "dir": "incoming",
        "other": "+447700900303",
        "s": 0,
        "rows": ["A:1", "A:12"],
    },
    {
        "id": "K03",
        "utc": "2026-10-21T17:40:05Z",
        "type": "voice",
        "dir": "incoming",
        "other": "+447700900202",
        "s": 600,
        "rows": ["A:2"],
    },
    {
        "id": "K04",
        "utc": "2026-10-22T12:00:00Z",
        "type": "voice",
        "dir": "incoming",
        "other": "withheld",
        "s": 30,
        "rows": ["A:4"],
    },
    {
        "id": "K05",
        "utc": "2026-10-23T21:10:00Z",
        "type": "voice",
        "dir": "outgoing",
        "other": "+447700900404",
        "s": 47,
        "rows": ["A:6"],
    },
    {
        "id": "K06",
        "utc": "2026-10-24T23:30:00Z",
        "type": "voice",
        "dir": "outgoing",
        "other": "+447700900202",
        "s": 310,
        "rows": ["A:9", "B:1"],
    },
    {
        "id": "K07",
        "utc": "2026-10-25T00:45:00Z",
        "type": "sms",
        "dir": "outgoing",
        "other": "+447700900303",
        "s": 0,
        "rows": ["A:10"],
    },
    {
        "id": "K08",
        "utc": "2026-10-25T10:00:00Z",
        "type": "voice",
        "dir": "incoming",
        "other": "+447700900404",
        "s": 95,
        "rows": ["A:11", "B:3"],
    },
    {
        "id": "K09",
        "utc": "2026-10-26T12:00:00Z",
        "type": "voice",
        "dir": "outgoing",
        "other": "+447700900202",
        "s": 61,
        "rows": ["B:4"],
    },
    {
        "id": "K10",
        "utc": "2026-10-26T15:00:00Z",
        "type": "voice",
        "dir": "outgoing",
        "other": "07700900606",
        "s": 20,
        "rows": ["B:5"],
    },
    {
        "id": "K11",
        "utc": "2026-10-27T07:05:00Z",
        "type": "sms",
        "dir": "incoming",
        "other": "+447700900505",
        "s": 0,
        "rows": ["B:8"],
    },
]


def _n(i: int, known: str, basis: str, notes: list[str] | None = None) -> dict[str, Any]:
    return {
        "index": i,
        "status": "normalized",
        "known": known,
        "basis": basis,
        "notes": notes or [],
    }


def _x(i: int, reasons: list[str], **extra: Any) -> dict[str, Any]:
    return {"index": i, "status": "excluded", "reasons": reasons, **extra}


# Per row, as the profile alone states it (before case-level duplicates).
EXPECTED_A: list[dict[str, Any]] = [
    _n(0, "K01", "utc_by_profile"),
    _n(1, "K02", "utc_by_profile"),
    _n(2, "K03", "utc_by_profile", ["tower_unreadable"]),
    _x(3, ["time_offset_missing"], timeline="native_only"),
    _n(4, "K04", "utc_by_profile", ["other_number_not_e164"]),
    _x(5, ["direction_unknown"], timeline="explicit"),
    _n(6, "K05", "explicit_offset"),
    _x(7, ["row_malformed"], timeline="unreadable"),
    _x(8, ["time_unreadable"], timeline="unreadable"),
    _n(9, "K06", "utc_by_profile"),
    _n(10, "K07", "utc_by_profile"),
    _n(11, "K08", "utc_by_profile"),
    _n(12, "K02", "utc_by_profile"),
]
EXPECTED_B: list[dict[str, Any]] = [
    _x(0, ["local_time_nonexistent"], timeline="native_only"),
    _n(1, "K06", "local_declared_zone"),
    _x(
        2,
        ["local_time_ambiguous"],
        timeline="native_only",
        candidates=["2026-10-25T00:45:00Z", "2026-10-25T01:45:00Z"],
    ),
    _n(3, "K08", "local_declared_zone"),
    _n(4, "K09", "local_declared_zone"),
    _n(5, "K10", "local_declared_zone", ["other_number_not_e164"]),
    _x(6, ["event_type_unknown", "direction_unknown"], timeline="explicit"),
    _x(7, ["duration_unreadable"], timeline="explicit"),
    _n(8, "K11", "local_declared_zone"),
]
# With profile A uploaded as E1 and profile B as E2 (Europe/London), in that order.
CASE: dict[str, Any] = {
    "duplicates": [
        {"row": "A:12", "reason": "duplicate_in_same_upload", "of": "A:1"},
        {"row": "B:1", "reason": "duplicate_in_other_upload", "of": "A:9"},
        {"row": "B:3", "reason": "duplicate_in_other_upload", "of": "A:11"},
    ],
    "overlap": {
        "start_utc": "2026-10-24T23:30:00Z",
        "end_utc": "2026-10-25T10:00:00Z",
        "n_duplicates": 2,
        "n_only_first": 1,
        "n_only_second": 0,
    },
    "n_normalized_kept": 11,
    "connections": [
        {
            "other": "+447700900202",
            "status": "e164",
            "n_events": 4,
            "n_outgoing": 3,
            "n_incoming": 1,
            "total_duration_s": 1096,
        },
        {
            "other": "+447700900303",
            "status": "e164",
            "n_events": 2,
            "n_outgoing": 1,
            "n_incoming": 1,
            "total_duration_s": 0,
        },
        {
            "other": "+447700900404",
            "status": "e164",
            "n_events": 2,
            "n_outgoing": 1,
            "n_incoming": 1,
            "total_duration_s": 142,
        },
        {
            "other": "+447700900505",
            "status": "e164",
            "n_events": 1,
            "n_outgoing": 0,
            "n_incoming": 1,
            "total_duration_s": 0,
        },
        {
            "other": "07700900606",
            "status": "ambiguous",
            "n_events": 1,
            "n_outgoing": 1,
            "n_incoming": 0,
            "total_duration_s": 20,
        },
        {
            "other": "withheld",
            "status": "not_a_number",
            "n_events": 1,
            "n_outgoing": 0,
            "n_incoming": 1,
            "total_duration_s": 30,
        },
    ],
}


def build() -> dict[str, bytes]:
    a = "\r\n".join([A_HEADER, *A_ROWS]) + "\r\n"
    b = "\r\n".join([B_HEADER, *B_ROWS]) + "\r\n"
    expected = {
        "synthetic_only": True,
        "served": SERVED,
        "profiles": {
            "profile-a.csv": {"profile": "cdr_profile_a_v1", "time_zone": None},
            "profile-b.csv": {"profile": "cdr_profile_b_v1", "time_zone": "Europe/London"},
        },
        "known_events": KNOWN,
        "rows": {"profile-a.csv": EXPECTED_A, "profile-b.csv": EXPECTED_B},
        "case": CASE,
    }
    return {
        "profile-a.csv": a.encode(),
        "profile-b.csv": b.encode(),
        "expected.json": (json.dumps(expected, indent=1) + "\n").encode(),
    }


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for name, data in build().items():
        (OUT / name).write_bytes(data)
    print(f"wrote {len(build())} files to {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
