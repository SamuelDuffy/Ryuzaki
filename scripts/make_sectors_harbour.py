"""BT05 cell-sector fixture for Harbour Dispatch (SYNTHETIC ONLY: every site, sector, date and
record is invented; nothing comes from a carrier, a dataset or a real case).

    uv run python scripts/make_sectors_harbour.py
    # -> tests/fixtures/synthetic_only/sectors_harbour/

Two record exhibits:
- E1 `E1-carrier-events.csv`  carrier event records. Event times are LOCAL (Europe/London) to
  the minute (floor). Each record names a site and a sector.
- E2 `E2-site-inventory.csv`  dated site/sector inventory in UTC. `effective_to` is exclusive
  and empty = still in force. Staged history: site 1001 is renumbered 2001 on 2025-03-01 (with
  a sector change, 1001/2 replaced by 1001/4 on 2025-02-01), overlapping effective dates (3001
  in May 2025), a sector id reused for another physical sector (4001), a pending change (5001),
  a gap in history (6001), a clock change (7001 on 2025-10-26 at 01:00 UTC), a row with no
  start (8001) and a sector added at midnight UTC (2001/7 on 2025-07-01).

`truth.json` is the staged expected verdict and reason for each event record; only tests read
it. `declarations.json` is examiner input (how each file is read).
"""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path
from typing import Any

OUT = (
    Path(__file__).resolve().parents[1]
    / "tests"
    / "fixtures"
    / "synthetic_only"
    / "sectors_harbour"
)

INVENTORY_HEADER = [
    "row_id",
    "site",
    "sector",
    "site_key",
    "effective_from",
    "effective_to",
    "status",
    "work_order",
]
D = "00:00:00"
INVENTORY: list[list[str]] = [
    ["I01", "1001", "1", "TWR-A", f"2024-01-01 {D}", f"2025-03-01 {D}", "confirmed", "WO-100"],
    ["I02", "1001", "2", "TWR-A", f"2024-01-01 {D}", f"2025-02-01 {D}", "confirmed", "WO-100"],
    ["I03", "1001", "4", "TWR-A", f"2025-02-01 {D}", f"2025-03-01 {D}", "confirmed", "WO-104"],
    ["I04", "2001", "1", "TWR-A", f"2025-03-01 {D}", "", "confirmed", "WO-101"],
    ["I05", "2001", "4", "TWR-A", f"2025-03-01 {D}", "", "confirmed", "WO-101"],
    ["I06", "3001", "1", "TWR-B", f"2024-06-01 {D}", f"2025-06-01 {D}", "confirmed", "WO-110"],
    ["I07", "3001", "1", "TWR-B", f"2025-05-01 {D}", "", "confirmed", "WO-111"],
    ["I08", "4001", "1", "TWR-C", f"2024-01-01 {D}", "", "confirmed", "WO-120"],
    ["I09", "4001", "1", "TWR-D", f"2025-04-01 {D}", "", "confirmed", "WO-121"],
    ["I10", "5001", "1", "TWR-E", f"2025-04-01 {D}", "", "pending", "WO-130"],
    ["I11", "6001", "1", "TWR-F", f"2024-01-01 {D}", f"2024-12-01 {D}", "confirmed", "WO-140"],
    ["I12", "6001", "1", "TWR-F", f"2025-02-01 {D}", "", "confirmed", "WO-141"],
    ["I13", "7001", "1", "TWR-G", f"2024-01-01 {D}", "2025-10-26 01:00:00", "confirmed", "WO-150"],
    ["I14", "7001", "2", "TWR-G", "2025-10-26 01:00:00", "", "confirmed", "WO-150"],
    ["I15", "8001", "1", "TWR-H", "", "", "confirmed", "WO-160"],
    ["I16", "2001", "7", "TWR-A", f"2025-07-01 {D}", "", "confirmed", "WO-170"],
]

EVENT_HEADER = ["rec_id", "event_time", "site", "sector", "event_kind"]
# (rec_id, local time, site, sector, expected verdict, expected reasons, why)
EVENTS: list[tuple[str, str, str, str, str, list[str], str]] = [
    ("C01", "2025-01-15 10:00:00", "1001", "1", "agrees", ["valid_at_time"], "plain match"),
    ("C02", "2025-01-15 10:05:00", "1001", "2", "agrees", ["valid_at_time"], "plain match"),
    ("C03", "2025-02-10 09:00:00", "1001", "2", "disagrees", ["period_ended"], "sector 2 replaced"),
    ("C04", "2025-02-10 09:05:00", "1001", "4", "agrees", ["valid_at_time"], "its replacement"),
    ("C05", "2025-01-10 09:00:00", "1001", "4", "disagrees", ["period_not_started"], "too early"),
    ("C06", "2025-03-10 12:00:00", "1001", "1", "disagrees", ["period_ended"], "old site number"),
    ("C07", "2025-03-10 12:05:00", "2001", "1", "agrees", ["valid_at_time"], "new site number"),
    (
        "C08",
        "2025-02-10 12:00:00",
        "2001",
        "1",
        "disagrees",
        ["period_not_started"],
        "number early",
    ),
    ("C09", "2025-02-28 23:58:00", "1001", "1", "agrees", ["valid_at_time"], "before the change"),
    ("C10", "2025-02-28 23:59:30", "1001", "1", "ambiguous", ["boundary_uncertain"], "straddles"),
    ("C11", "2025-03-01 00:00:00", "2001", "1", "agrees", ["valid_at_time"], "first minute"),
    (
        "C12",
        "2025-05-15 10:00:00",
        "3001",
        "1",
        "ambiguous",
        ["overlapping_effective_dates"],
        "overlap",
    ),
    (
        "C13",
        "2025-04-15 10:00:00",
        "4001",
        "1",
        "ambiguous",
        ["conflicting_inventory_rows"],
        "reuse",
    ),
    ("C14", "2025-03-15 10:00:00", "4001", "1", "agrees", ["valid_at_time"], "before the reuse"),
    (
        "C15",
        "2025-05-01 10:00:00",
        "5001",
        "1",
        "ambiguous",
        ["unresolved_inventory_change"],
        "pending",
    ),
    ("C16", "2025-01-10 10:00:00", "6001", "1", "ambiguous", ["history_gap"], "gap in history"),
    ("C17", "2025-02-10 10:00:00", "6001", "1", "agrees", ["valid_at_time"], "after the gap"),
    (
        "C18",
        "2023-06-01 10:00:00",
        "1001",
        "1",
        "abstained",
        ["before_inventory_history"],
        "no history",
    ),
    (
        "C19",
        "2025-02-01 10:00:00",
        "9999",
        "1",
        "abstained",
        ["site_not_in_inventory"],
        "not listed",
    ),
    (
        "C20",
        "2025-10-26 01:30:00",
        "7001",
        "1",
        "ambiguous",
        ["time_zone_ambiguous"],
        "repeated hour",
    ),
    (
        "C21",
        "2025-10-26 01:30:00",
        "7001",
        "2",
        "ambiguous",
        ["time_zone_ambiguous"],
        "repeated hour",
    ),
    ("C22", "2025-10-26 03:00:00", "7001", "2", "agrees", ["valid_at_time"], "after the repeat"),
    (
        "C23",
        "2025-03-30 01:30:00",
        "7001",
        "1",
        "abstained",
        ["local_time_nonexistent"],
        "skipped hour",
    ),
    ("C24", "", "1001", "1", "abstained", ["time_absent"], "no time"),
    ("C25", "26/10/2025 03:00", "1001", "1", "abstained", ["time_unreadable"], "unreadable time"),
    ("C26", "2025-01-15 10:00:00", "1001", "", "abstained", ["identifier_missing"], "no sector"),
    (
        "C27",
        "2025-06-01 10:00:00",
        "8001",
        "1",
        "ambiguous",
        ["unresolved_inventory_change"],
        "no start",
    ),
    (
        "C28",
        "2025-07-01 00:30:00",
        "2001",
        "7",
        "disagrees",
        ["period_not_started"],
        "BST is 23:30Z",
    ),
]

DECLARATIONS: dict[str, Any] = {
    "synthetic_only": True,
    "note": "The examiner's declarations. Not truth.",
    "exhibits": {
        "E1": {
            "filename": "E1-carrier-events.csv",
            "declaration": {
                "device_kind": "other_device_log",
                "time_column": "event_time",
                "record_id_column": "rec_id",
                "time_format": "iso_local",
                "resolution_s": 60,
                "rounding": "floor",
            },
        },
        "E2": {
            "filename": "E2-site-inventory.csv",
            "declaration": {
                "device_kind": "other_device_log",
                "time_column": "effective_from",
                "record_id_column": "row_id",
                "time_format": "iso_local",
                "resolution_s": 1,
                "rounding": "floor",
            },
        },
    },
    "events": {
        "file_id": "E1",
        "site_column": "site",
        "sector_column": "sector",
        "time_zone": "Europe/London",
    },
    "inventory": {
        "file_id": "E2",
        "site_column": "site",
        "sector_column": "sector",
        "effective_to_column": "effective_to",
        "entity_column": "site_key",
        "status_column": "status",
        "unresolved_values": ["pending"],
        "source_column": "work_order",
        "time_zone": "UTC",
    },
}


def _csv(header: list[str], rows: list[list[str]]) -> str:
    buf = io.StringIO(newline="")
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(header)
    w.writerows(rows)
    return buf.getvalue()


def build() -> dict[str, str]:
    events = [[r, t, s, c, "voice"] for r, t, s, c, *_ in EVENTS]
    truth = {
        "synthetic_only": True,
        "note": "Staged expected verdicts for the declared reading. Only tests read this.",
        "rows": {r: {"verdict": v, "reasons": rs, "why": w} for r, _, _, _, v, rs, w in EVENTS},
    }
    return {
        "E1-carrier-events.csv": _csv(EVENT_HEADER, events),
        "E2-site-inventory.csv": _csv(INVENTORY_HEADER, INVENTORY),
        "declarations.json": json.dumps(DECLARATIONS, indent=2) + "\n",
        "truth.json": json.dumps(truth, indent=2) + "\n",
    }


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for name, text in build().items():
        (OUT / name).write_text(text, encoding="utf-8", newline="")


if __name__ == "__main__":
    main()
