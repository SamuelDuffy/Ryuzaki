"""BT01 clocks fixture for Harbour Dispatch (SYNTHETIC ONLY: every device, record and time is
invented; nothing comes from a dataset or a real recording).

    uv run python scripts/make_clocks_harbour.py
    # -> tests/fixtures/synthetic_only/clocks_harbour/

One truth timeline (seconds after 2026-03-14 21:00:00 on a true clock) is observed by three
device logs that stand in for media (no media is decoded):
- E7 `E7-cctv-events.csv`  CCTV recorder event log. Clock 37.6 s slow, written to 0.1 s
  (nearest). The recorder restarts at truth 362.4 s and its clock restarts at
  2000-01-01 00:00:00 (a reset the examiner declares at the `SYSTEM_START` row).
- E8 `E8-alarm-audio-log.csv`  alarm-audio event log. A seconds counter since the recorder
  started (truth -512.35 s), written to 0.01 s (nearest). One row has no time.
- E9 `E9-door-access.csv`  door controller access log, the reference clock. 63 s fast,
  written to whole seconds (truncated). One row has an unreadable time.

Staged events: two shared alignment events (A1, A2) in all three logs, one held-out shared
event (H1), three target events (one per log), an anchor that is missing from the door log
after the CCTV reset (A3, so the post-reset CCTV segment has no anchor), and an ambiguous
match (two CCTV motion rows 0.3 s apart at A1). The CCTV and alarm targets are 0.3 s apart
(ambiguous order); the door target is 6 s later (definite order).

Files:
- the three CSVs (the only files the examiner-facing import reads);
- `declarations.json`: the examiner's declarations (column reading per log, the reset, the
  anchors as matched rows with their uncertainty, the targets). Examiner input, not truth;
- `truth.json`: the staged truth (clock models, truth times, each record's true reading on the
  reference clock, the expected relations). Only tests read it;
- `README.md`.
"""

from __future__ import annotations

import csv
import io
import json
import math
import random
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "tests" / "fixtures" / "synthetic_only" / "clocks_harbour"
SEED = 20260314
TRUE_ZERO = datetime(2026, 3, 14, 21, 0, 0)

CCTV_OFFSET = -37.6
CCTV_RESET_AT = 362.4
ALARM_START = -512.35
DOOR_OFFSET = 63.0
ANCHOR_UNCERTAINTY_S = 0.25

# (event key, truth seconds, {stream: (label, extra)}) in truth order. `extra` is the CCTV
# camera, the alarm channel or the door name.
EVENTS: list[tuple[str, float, dict[str, tuple[str, str]]]] = [
    (
        "A1",
        100.62,
        {
            "cctv": ("MOTION_START", "cam2"),
            "alarm": ("SIREN_ONSET", "ch1"),
            "door": ("DOOR_FORCED", "Shutter 2"),
        },
    ),
    ("A1-echo", 100.92, {"cctv": ("MOTION_START", "cam3")}),
    (
        "H1",
        185.37,
        {
            "cctv": ("MOTION_START", "cam1"),
            "alarm": ("DOOR_HELD_TONE", "ch2"),
            "door": ("DOOR_HELD_OPEN", "Loading door"),
        },
    ),
    ("T-cctv", 240.00, {"cctv": ("PERSON_IN_FRAME", "cam1")}),
    ("T-alarm", 240.30, {"alarm": ("GLASS_BREAK", "ch1")}),
    ("T-door", 246.00, {"door": ("BADGE_REJECTED", "Loading door")}),
    (
        "A2",
        300.18,
        {
            "cctv": ("MOTION_START", "cam2"),
            "alarm": ("DOOR_CHIME", "ch2"),
            "door": ("DOOR_CONTACT_OPEN", "Loading door"),
        },
    ),
    ("RESET", CCTV_RESET_AT, {"cctv": ("SYSTEM_START", "dvr")}),
    ("A3", 421.55, {"cctv": ("LIGHT_CHANGE", "cam1"), "alarm": ("PANEL_BEEP", "ch2")}),
    ("T-cctv-after-reset", 450.80, {"cctv": ("PERSON_IN_FRAME", "cam2")}),
]


def _cctv_reading(t: float) -> str:
    if t >= CCTV_RESET_AT:
        written = datetime(2000, 1, 1) + timedelta(seconds=round(t - CCTV_RESET_AT, 1))
    else:
        written = TRUE_ZERO + timedelta(seconds=round(t + CCTV_OFFSET, 1))
    return written.strftime("%Y-%m-%d %H:%M:%S.") + f"{written.microsecond // 100_000}"


def _alarm_reading(t: float) -> str:
    return f"{t - ALARM_START:.2f}"


def _door_reading(t: float) -> str:
    written = TRUE_ZERO + timedelta(seconds=math.floor(t + DOOR_OFFSET))
    return written.strftime("%d/%m/%Y %H:%M:%S")


def _fillers(rng: random.Random) -> list[tuple[str, float, str, str, str]]:
    """Routine rows (stream, truth seconds, label, extra, key) that no declaration names."""
    out = []
    for stream, labels in (
        ("cctv", ["HEARTBEAT", "MOTION_END"]),
        ("alarm", ["LEVEL_CHECK"]),
        ("door", ["BADGE_GRANTED", "DOOR_CLOSED"]),
    ):
        for i in range(4):
            t = round(20 + i * 90 + rng.uniform(0, 40), 2)
            label = labels[i % len(labels)]
            extra = {"cctv": "cam1", "alarm": "ch1", "door": "Staff door"}[stream]
            out.append((stream, t, label, extra, f"filler-{stream}-{i}"))
    return out


def _rows(rng: random.Random) -> dict[str, list[dict[str, Any]]]:
    rows: dict[str, list[dict[str, Any]]] = {"cctv": [], "alarm": [], "door": []}
    for key, t, seen in EVENTS:
        for stream, (label, extra) in seen.items():
            rows[stream].append({"key": key, "t": t, "label": label, "extra": extra})
    for stream, t, label, extra, key in _fillers(rng):
        if stream == "cctv" and CCTV_RESET_AT - 5 < t < CCTV_RESET_AT + 5:
            continue
        rows[stream].append({"key": key, "t": t, "label": label, "extra": extra})
    for stream in rows:
        rows[stream].sort(key=lambda r: r["t"])
    # One alarm row whose time is missing and one door row whose time can't be read.
    rows["alarm"].append(
        {"key": "alarm-no-time", "t": None, "label": "LEVEL_CHECK", "extra": "ch1"}
    )
    rows["door"].append(
        {"key": "door-bad-time", "t": None, "label": "DOOR_CLOSED", "extra": "Staff door"}
    )
    return rows


def _csv(header: list[str], body: list[list[str]]) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(header)
    w.writerows(body)
    return buf.getvalue().encode()


def build() -> dict[str, bytes]:
    """Every fixture file by name, exactly as committed."""
    rng = random.Random(SEED)
    rows = _rows(rng)
    located: dict[str, dict[str, Any]] = {}
    body: dict[str, list[list[str]]] = {"cctv": [], "alarm": [], "door": []}
    for i, r in enumerate(rows["cctv"]):
        reading = _cctv_reading(r["t"])
        body["cctv"].append([str(i + 1), r["extra"], r["label"], reading])
        located.setdefault(r["key"], {})["cctv"] = {"source_row": i + 2, "native_time": reading}
    for i, r in enumerate(rows["alarm"]):
        reading = "" if r["t"] is None else _alarm_reading(r["t"])
        body["alarm"].append([f"S{i + 1:03d}", r["extra"], r["label"], reading])
        located.setdefault(r["key"], {})["alarm"] = {"source_row": i + 2, "native_time": reading}
    for i, r in enumerate(rows["door"]):
        reading = "14/03/2026 2?:??:??" if r["t"] is None else _door_reading(r["t"])
        body["door"].append([f"AC-{5100 + i}", r["extra"], r["label"], reading])
        located.setdefault(r["key"], {})["door"] = {"source_row": i + 2, "native_time": reading}

    files = {
        "E7-cctv-events.csv": _csv(["entry", "camera", "event", "dvr_time"], body["cctv"]),
        "E8-alarm-audio-log.csv": _csv(["seq", "channel", "label", "elapsed_s"], body["alarm"]),
        "E9-door-access.csv": _csv(["Record ID", "Door", "Event", "Timestamp"], body["door"]),
    }
    exhibit = {"cctv": "E7", "alarm": "E8", "door": "E9"}

    def rec(key: str, stream: str) -> dict[str, Any]:
        return {"file_id": exhibit[stream], **located[key][stream]}

    anchors = [
        {
            "anchor_id": "A1",
            "role": "fit",
            "records": [rec("A1", s) for s in ("door", "cctv", "alarm")],
        },
        {
            "anchor_id": "A2",
            "role": "fit",
            "records": [rec("A2", s) for s in ("door", "cctv", "alarm")],
        },
        {
            "anchor_id": "H1",
            "role": "held_out",
            "records": [rec("H1", s) for s in ("door", "cctv", "alarm")],
        },
        # A3 is missing from the door log: the examiner can only pair the CCTV and alarm rows,
        # which no reference record joins, so it cannot be declared (see the README).
    ]
    declarations = {
        "synthetic_only": True,
        "note": "The examiner's declarations: how each log is read, the reset, the anchors "
        "(matched rows with a declared uncertainty) and the events to place. Not truth.",
        "logs": {
            "E7": {
                "filename": "E7-cctv-events.csv",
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
            "E8": {
                "filename": "E8-alarm-audio-log.csv",
                "declaration": {
                    "device_kind": "audio_event_log",
                    "time_column": "elapsed_s",
                    "record_id_column": "seq",
                    "label_column": "label",
                    "time_format": "seconds",
                    "resolution_s": 0.01,
                    "rounding": "nearest",
                },
            },
            "E9": {
                "filename": "E9-door-access.csv",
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
        },
        "reference_file_id": "E9",
        "resets": [{"file_id": "E7", "first_source_row": located["RESET"]["cctv"]["source_row"]}],
        "anchor_uncertainty_s": ANCHOR_UNCERTAINTY_S,
        "anchors": anchors,
        "ambiguous_match": {"anchor_id": "A1", "extra_record": rec("A1-echo", "cctv")},
        "targets": [
            rec("T-cctv", "cctv"),
            rec("T-alarm", "alarm"),
            rec("T-door", "door"),
            rec("T-cctv-after-reset", "cctv"),
        ],
    }

    def on_reference(t: float) -> float:
        """The true door-clock value (before truncation) at truth `t`, in native seconds."""
        when = TRUE_ZERO + timedelta(seconds=t + DOOR_OFFSET)
        return round((when - datetime(2000, 1, 1)).total_seconds(), 6)

    truth = {
        "synthetic_only": True,
        "note": "Staged truth. Only tests read this file; the examiner-facing import never does.",
        "seed": SEED,
        "true_zero": TRUE_ZERO.isoformat(),
        "clocks": {
            "E7": {
                "offset_s": CCTV_OFFSET,
                "drift_ppm": 0,
                "reset_at_truth_s": CCTV_RESET_AT,
                "after_reset_origin": "2000-01-01T00:00:00",
            },
            "E8": {"counter_start_truth_s": ALARM_START, "drift_ppm": 0},
            "E9": {"offset_s": DOOR_OFFSET, "drift_ppm": 0, "quantization": "floor_1s"},
        },
        "events": {
            key: {
                "truth_s": t,
                "reference_native_s": on_reference(t),
                "records": {exhibit[s]: located[key][s] for s in seen},
            }
            for key, t, seen in EVENTS
        },
        "missing_anchor": {"event": "A3", "absent_from": "E9"},
        "expected": {
            "T-cctv vs T-alarm": "ambiguous",
            "T-cctv vs T-door": "before",
            "T-alarm vs T-door": "before",
            "T-cctv-after-reset": "insufficient_anchors",
            "H1 held out": "consistent",
            "A1 with the echo row": "ambiguous_anchors",
        },
    }
    readme = (
        "# BT01 clocks fixture (synthetic only)\n\n"
        "Generated by `scripts/make_clocks_harbour.py` (seed "
        f"{SEED}). Three invented device logs that extend the Harbour Dispatch story: a CCTV "
        "recorder event log (E7), an alarm-audio event log (E8) and a door access log (E9, the "
        "reference clock). They stand in for media; nothing is decoded.\n\n"
        "- `declarations.json` is the examiner's input (log reading, reset, anchors, targets).\n"
        "- `truth.json` is the staged truth. Only tests read it; the import never does.\n\n"
        "A3 (lights on) is seen by E7 after its reset and by E8, but the door log has no "
        "record of it, so no anchor joins the post-reset CCTV segment to the reference clock "
        "and that segment is insufficient. A1 has an echo row on another camera 0.3 s later "
        "(an ambiguous match if both are declared).\n"
    )
    files["declarations.json"] = (json.dumps(declarations, indent=2) + "\n").encode()
    files["truth.json"] = (json.dumps(truth, indent=2) + "\n").encode()
    files["README.md"] = readme.encode()
    return files


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    files = build()
    for name, data in files.items():
        (OUT / name).write_bytes(data)
    print(f"wrote {len(files)} files to {OUT}")


if __name__ == "__main__":
    main()
