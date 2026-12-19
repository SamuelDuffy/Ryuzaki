"""BT01 drift fixture (SYNTHETIC ONLY: every device, record and time is invented; nothing comes
from a dataset or a real recording).

    uv run python scripts/make_clocks_drift.py
    # -> tests/fixtures/synthetic_only/clocks_drift/

One truth timeline (seconds after 2026-03-20 18:00:00 on a true clock) is observed by two logs:
- E1 `E1-door-access.csv`  door controller access log, the reference clock. On time, written
  to whole seconds (truncated).
- E2 `E2-cctv-events.csv`  CCTV recorder event log. 42.3 s slow at truth 0 and running slow by
  150 ppm (so it loses about 3.2 s over the six hours), written to 0.1 s (nearest).

Staged events: three shared alignment events (A1 near the start, A2 in the middle, A3 near
the end), one held-out shared event (H1), two CCTV target events 4 s apart, and one reset-free
segment. With the anchors' declared uncertainty, no constant offset fits all three anchors
(offset-only is inconsistent); a linear drift within 300 ppm does. A1 alone, or A1 with A2's
rows only 20 s apart (`A1b`), is too little to estimate a drift.

Files: the two CSVs, `declarations.json` (examiner input), `truth.json` (staged truth, read only
by tests), `README.md`.
"""

from __future__ import annotations

import csv
import io
import json
from datetime import datetime, timedelta
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "synthetic_only" / "clocks_drift"
T0 = datetime(2026, 3, 20, 18, 0, 0)
DEVICE_OFFSET = -42.3
DEVICE_RATE = -150e-6
"""native(t) = t + DEVICE_OFFSET + DEVICE_RATE * t (seconds after T0)."""
UNCERTAINTY = 0.25
DRIFT_BOUND_PPM = 300.0

# (event id, truth seconds, door?, cctv?, door event, cctv event)
EVENTS = [
    ("F1", 120.0, True, False, "BADGE_GRANTED", ""),
    ("A1", 300.4, True, True, "DOOR_FORCED", "MOTION_START"),
    ("A1b", 320.7, True, True, "DOOR_CLOSED", "MOTION_END"),
    ("F2", 2400.0, False, True, "", "HEARTBEAT"),
    ("A2", 10800.6, True, True, "DOOR_HELD_OPEN", "MOTION_START"),
    ("H1", 15000.2, True, True, "DOOR_CLOSED", "MOTION_START"),
    ("T1", 18000.0, False, True, "", "PERSON_DETECTED"),
    ("T2", 18004.0, False, True, "", "VEHICLE_DETECTED"),
    ("F3", 19500.0, True, False, "BADGE_DENIED", ""),
    ("A3", 21000.3, True, True, "SHUTTER_OPEN", "MOTION_START"),
]


def _native(t: float) -> float:
    return t + DEVICE_OFFSET + DEVICE_RATE * t


def _write(rows: list[list[str]]) -> str:
    buf = io.StringIO()
    csv.writer(buf, lineterminator="\n").writerows(rows)
    return buf.getvalue()


def build() -> dict[str, bytes]:
    """Every fixture file by name (deterministic; no randomness)."""
    door = [["Record ID", "Door", "Event", "Timestamp"]]
    cctv = [["entry", "camera", "event", "dvr_time"]]
    rows: dict[str, dict[str, int]] = {}
    truth_records: list[dict[str, object]] = []
    for eid, t, on_door, on_cctv, door_event, cctv_event in EVENTS:
        rows[eid] = {}
        if on_door:
            written = (T0 + timedelta(seconds=int(t))).strftime("%d/%m/%Y %H:%M:%S")
            door.append([f"DA-{7000 + len(door)}", "Yard door", door_event, written])
            rows[eid]["E1"] = len(door)
            truth_records.append({"file_id": "E1", "source_row": len(door), "event": eid, "t": t})
        if on_cctv:
            n = round(_native(t), 1)
            written = (T0 + timedelta(seconds=n)).strftime("%Y-%m-%d %H:%M:%S.%f")[:-5]
            cctv.append([str(len(cctv)), "cam4", cctv_event, written])
            rows[eid]["E2"] = len(cctv)
            truth_records.append({"file_id": "E2", "source_row": len(cctv), "event": eid, "t": t})

    def anchor(eid: str, role: str = "fit") -> dict[str, object]:
        return {
            "anchor_id": eid,
            "role": role,
            "records": [{"file_id": f, "source_row": rows[eid][f]} for f in ("E1", "E2")],
        }

    declarations = {
        "synthetic_only": True,
        "note": "Examiner input: how each log is read, the anchors and the records to place. "
        "Not truth.",
        "logs": {
            "E1": {
                "filename": "E1-door-access.csv",
                "declaration": {
                    "device_kind": "access_control_log",
                    "time_column": "Timestamp",
                    "record_id_column": "Record ID",
                    "label_column": "Event",
                    "time_format": "dmy_local",
                    "resolution_s": 1.0,
                    "rounding": "floor",
                },
            },
            "E2": {
                "filename": "E2-cctv-events.csv",
                "declaration": {
                    "device_kind": "video_event_log",
                    "time_column": "dvr_time",
                    "record_id_column": "entry",
                    "label_column": "event",
                    "time_format": "iso_local",
                    "resolution_s": 0.1,
                    "rounding": "nearest",
                },
            },
        },
        "reference_file_id": "E1",
        "device_file_id": "E2",
        "anchor_uncertainty_s": UNCERTAINTY,
        "drift_ppm_max": DRIFT_BOUND_PPM,
        "minimum_span_s": 600.0,
        "anchors": [anchor("A1"), anchor("A2"), anchor("A3"), anchor("H1", "held_out")],
        "short_anchors": [anchor("A1"), anchor("A1b")],
        "targets": [{"file_id": "E2", "source_row": rows[e]["E2"]} for e in ("T1", "T2")],
    }
    truth = {
        "synthetic_only": True,
        "t0": T0.isoformat(),
        "device": {"offset_s": DEVICE_OFFSET, "rate": DEVICE_RATE},
        "rate_ppm": (1 / (1 + DEVICE_RATE) - 1) * 1_000_000,
        "records": truth_records,
    }
    readme = (
        "# BT01 drift fixture (synthetic only)\n\n"
        "Generated by `scripts/make_clocks_drift.py`. Two invented logs: a door access log (E1, "
        "the reference clock, whole seconds truncated) and a CCTV event log (E2, 42.3 s slow "
        "and running slow by 150 ppm, 0.1 s). Three alignment events span six hours, one is "
        "held out, and two CCTV events are placed. No constant offset fits the three anchors; "
        "a drift within 300 ppm does. `truth.json` is read only by tests.\n"
    )
    return {
        "E1-door-access.csv": _write(door).encode(),
        "E2-cctv-events.csv": _write(cctv).encode(),
        "declarations.json": (json.dumps(declarations, indent=2) + "\n").encode(),
        "truth.json": (json.dumps(truth, indent=2) + "\n").encode(),
        "README.md": readme.encode(),
    }


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for name, data in build().items():
        (OUT / name).write_bytes(data)


if __name__ == "__main__":
    main()
