"""Tower and BSSID reference fixture (gap 10). SYNTHETIC ONLY: every key, coordinate, date and
record is invented; nothing comes from a carrier, a crowd-sourced database, a survey or a case.
Every BSSID is a locally administered address (second hex digit 2, 6, A or E).

    uv run python scripts/make_radio_reference.py
    # -> tests/fixtures/synthetic_only/radio_reference/

- `reference/harbour-synthetic-v1/`: the pinned offline reference in the `radio-reference-v1`
  import format (`reference.json` manifest with the CSV's SHA-256, `reference.csv`).
  Snapshot 2026-06-30, stale after 365 days. Cell keys are `site/sector` for the BT05 carrier
  records in `sectors_harbour/E1-carrier-events.csv`; BSSIDs are for `E3-wifi-scan.csv`.
- `E3-wifi-scan.csv`: a Wi-Fi scan log (record exhibit, local America/New_York time).
- `declarations.json`: examiner input (device-log and lookup declarations), not truth.
- `expected.json`: the staged expected state per record, written here by hand (only tests read
  it; it is never computed by the lookup).
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "tests" / "fixtures" / "synthetic_only" / "radio_reference"
REF_DIR = "reference/harbour-synthetic-v1"

HEADER = [
    "record_id",
    "key_type",
    "key",
    "lat",
    "lon",
    "precision_m",
    "first_seen",
    "last_seen",
    "source",
]
MAST = ("41.51410", "-71.09520")
S_A, S_B, W_1, W_2 = (
    "synthetic-survey-A",
    "synthetic-survey-B",
    "synthetic-wardrive-1",
    "synthetic-wardrive-2",
)
# fmt: off
REFERENCE = [
    ["R-C01", "cell", "1001/1", *MAST, "800", "2023-01-01", "2026-05-30", S_A],
    ["R-C02", "cell", "1001/2", *MAST, "1500", "2023-01-01", "2026-05-30", S_A],
    # Last observed 2025-03-01: older than 365 days before the 2026-06-30 snapshot.
    ["R-C03", "cell", "1001/4", *MAST, "900", "2025-02-01", "2025-03-01", S_A],
    # Two sources place 2001/1 in different places: conflicting.
    ["R-C04", "cell", "2001/1", *MAST, "800", "2025-03-01", "2026-06-01", S_A],
    ["R-C05", "cell", "2001/1", "41.53020", "-71.08110", "600", "2025-03-01", "2026-06-01", S_B],
    # No precision stated: listed, never drawn.
    ["R-C06", "cell", "3001/1", "41.50650", "-71.10400", "", "2024-01-01", "2026-06-01", S_A],
    # First observed 2025-04-01: an earlier record is stale.
    ["R-C07", "cell", "4001/1", "41.52200", "-71.11000", "1000", "2025-04-01", "2026-06-01", S_A],
    # Two sources agree exactly: known, both listed.
    ["R-C08", "cell", "5001/1", "41.50000", "-71.09000", "700", "2024-01-01", "2026-06-01", S_A],
    ["R-C09", "cell", "5001/1", "41.50000", "-71.09000", "700", "2024-01-01", "2026-06-01", S_B],
    # First observed 2025-07-01 (a UTC date): a 00:30 London record that day is
    # 23:30 UTC the day before.
    ["R-C10", "cell", "2001/7", *MAST, "800", "2025-07-01", "2026-06-01", S_A],
    ["R-W01", "bssid", "02:11:22:33:44:55", "41.51245", "-71.09860", "60", "2025-11-01", "2026-06-01", W_1],
    ["R-W02", "bssid", "0a:1b:2c:3d:4e:5f", "41.51262", "-71.09812", "40", "2025-09-01", "2026-06-01", W_1],
    # Same BSSID written with hyphens and capitals in another batch, placed elsewhere.
    ["R-W03", "bssid", "0A-1B-2C-3D-4E-5F", "41.52010", "-71.08900", "40", "2025-09-01", "2026-06-01", W_2],
    ["R-W04", "bssid", "02:00:00:00:00:09", "41.51190", "-71.09910", "50", "2023-01-01", "2024-05-01", W_1],
    ["R-W05", "bssid", "02:00:00:00:00:10", "41.51300", "-71.09700", "50", "2025-01-01", "2026-06-01", W_1],
]

WIFI_HEADER = ["scan_id", "scan_time", "bssid", "rssi_dbm"]
SEP, LOW, DOT = "bssid_separators_normalised", "bssid_lowercased", "bssid_dotted_groups"
# (id, local time, bssid as written, expected state, expected conversions, event time status, why)
WIFI = [
    ("W01", "2026-03-12 21:40:00", "02:11:22:33:44:55", "known", [], "compared", "one current record"),
    ("W02", "2026-03-12 21:41:00", "02-11-22-33-44-55", "known", [SEP], "compared", "hyphens"),
    ("W03", "2026-03-12 21:42:00", "0A:1B:2C:3D:4E:5F", "conflicting", [LOW], "compared", "two batches"),
    ("W04", "2026-03-12 21:43:00", "02:00:00:00:00:09", "stale", [], "compared", "last seen 2024-05-01"),
    ("W05", "2026-03-12 21:44:00", "02:00:00:00:00:99", "absent", [], "compared", "not in the reference"),
    ("W06", "2026-03-12 21:45:00", "zz:11:22:33:44:55", "key_invalid", [], "compared", "not hexadecimal"),
    ("W07", "2026-03-12 21:46:00", "", "key_missing", [], "compared", "no BSSID written"),
    ("W08", "2026-03-12 21:47:00", "021122334455", "known", [SEP], "compared", "bare hex"),
    ("W09", "2026-03-12 21:48:00", "0211.2233.4455", "known", [DOT], "compared", "dotted groups"),
    ("W10", "2026-03-08 02:30:00", "02:11:22:33:44:55", "known", [], "local_time_nonexistent", "skipped hour"),
]
# fmt: on

# Expected state per BT05 carrier record (sectors_harbour E1, Europe/London).
CARRIER = {
    "C01": ("known", "compared"),
    "C02": ("known", "compared"),
    "C03": ("known", "compared"),
    "C04": ("stale", "compared"),
    "C05": ("stale", "compared"),
    "C06": ("known", "compared"),
    "C07": ("conflicting", "compared"),
    "C08": ("conflicting", "compared"),
    "C09": ("known", "compared"),
    "C10": ("known", "compared"),
    "C11": ("conflicting", "compared"),
    "C12": ("known", "compared"),
    "C13": ("known", "compared"),
    "C14": ("stale", "compared"),
    "C15": ("known", "compared"),
    "C16": ("absent", "compared"),
    "C17": ("absent", "compared"),
    "C18": ("known", "compared"),
    "C19": ("absent", "compared"),
    "C20": ("absent", "compared"),
    "C21": ("absent", "compared"),
    "C22": ("absent", "compared"),
    "C23": ("absent", "local_time_nonexistent"),  # 01:30 skipped that night
    "C24": ("known", "time_absent"),
    "C25": ("known", "time_unreadable"),
    "C26": ("key_missing", "compared"),
    "C27": ("absent", "compared"),
    "C28": ("stale", "compared"),
}
STALE_REASONS = {
    "C04": ["not_seen_within_window_of_snapshot"],
    "C05": ["not_seen_within_window_of_snapshot", "event_before_first_seen"],
    "C14": ["event_before_first_seen"],
    "C28": ["event_before_first_seen"],
    "W04": ["not_seen_within_window_of_snapshot", "event_after_last_seen"],
}
LINKED = {"C07": ["R-C04", "R-C05"], "C15": ["R-C08", "R-C09"], "W03": ["R-W02", "R-W03"]}

DECLARATIONS = {
    "synthetic_only": True,
    "note": "The examiner's declarations. Not truth.",
    "exhibits": {
        "E3": {
            "filename": "E3-wifi-scan.csv",
            "declaration": {
                "device_kind": "other_device_log",
                "time_column": "scan_time",
                "record_id_column": "scan_id",
                "time_format": "iso_local",
                "resolution_s": 1,
                "rounding": "floor",
            },
        }
    },
    "lookups": {
        "cell": {
            "file_id": "E1",
            "key_type": "cell",
            "key_columns": ["site", "sector"],
            "time_zone": "Europe/London",
        },
        "bssid": {
            "file_id": "E3",
            "key_type": "bssid",
            "key_columns": ["bssid"],
            "time_zone": "America/New_York",
        },
    },
}


def _csv(header: list[str], rows: list[list[str]]) -> str:
    buf = io.StringIO(newline="")
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(header)
    w.writerows(rows)
    return buf.getvalue()


def build() -> dict[str, str]:
    data = _csv(HEADER, REFERENCE)
    manifest = {
        "format": "radio-reference-v1",
        "reference_id": "harbour-synthetic",
        "revision": "v1",
        "snapshot_date": "2026-06-30",
        "datum": "WGS84",
        "cell_key_form": "site/sector",
        "stale_after_days": 365,
        "licence": "Synthetic test data, no licence needed. Not real tower or AP locations.",
        "synthetic": True,
        "data_file": "reference.csv",
        "data_sha256": hashlib.sha256(data.encode("utf-8")).hexdigest(),
    }
    expected = {
        "synthetic_only": True,
        "note": "Staged expected states. Written by hand; only tests read it.",
        "reference": {"reference_id": "harbour-synthetic", "revision": "v1"},
        "cell": {k: {"state": s, "event_time": t} for k, (s, t) in CARRIER.items()},
        "bssid": {
            r: {"state": s, "conversions": c, "event_time": t, "why": why}
            for r, _, _, s, c, t, why in WIFI
        },
        "stale_reasons": STALE_REASONS,
        "linked_records": LINKED,
    }
    return {
        f"{REF_DIR}/reference.csv": data,
        f"{REF_DIR}/reference.json": json.dumps(manifest, indent=2) + "\n",
        "E3-wifi-scan.csv": _csv(WIFI_HEADER, [[r, t, b, "-60"] for r, t, b, *_ in WIFI]),
        "declarations.json": json.dumps(DECLARATIONS, indent=2) + "\n",
        "expected.json": json.dumps(expected, indent=2) + "\n",
    }


def main() -> None:
    for name, text in build().items():
        path = OUT / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="")


if __name__ == "__main__":
    main()
