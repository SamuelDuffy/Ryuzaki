"""Seeded SYNTHETIC mixed-evidence workload for the RP12 benchmark and smoke tests.

Every name, number and sentence is invented. Deterministic: seeded `random.Random`, no clock, no
network. Extends the Harbour Dispatch story (`make_harbour_demo.py`, `make_harbour_mixed.py`)
to N artifacts:

- mapped message CSV exhibits (10,000 rows each), some rows carrying the planted phrase
  PLANT_PHRASE and, more rarely, the planted contact value SECRET (the value a redacted export
  must not show);
- device-log CSV exhibits (10,000 records each) with a missing and an unreadable device time on
  a fixed share of rows and the planted phrase in some notes;
- PNG images (the harbour_mixed generator, distinct seed per image, EXIF time with offset);
- unsupported binary files;
- one malformed message file that intake must reject without disturbing the rest.

`build()` returns the exhibits plus `expected`: counts computed from the generator's own
bookkeeping (not from any API result), which tests and the benchmark compare with the API.

    uv run python scripts/make_harbour_mixed_workload.py --artifacts 10000   # prints expected
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import random
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]

PLANT_PHRASE = "skerrin berth maintenance dispatch"
SECRET = "+1-555-0142"
ROWS_PER_EXHIBIT = 10_000
PLANT_EVERY = 997  # a message / record carries the phrase when its global index % this == 0
SECRET_EVERY = 4_999
MAPPING = {"speaker": "who", "text": "body", "timestamp": "at", "conversation_id": "thread"}
DECLARATION = {
    "device_kind": "access_control_log",
    "time_column": "device_time",
    "record_id_column": "event_id",
    "label_column": "event",
    "time_format": "iso_local",
    "resolution_s": 1,
    "rounding": "floor",
}
DAY = datetime(2026, 3, 12, 12, 0, tzinfo=UTC)
_VOCAB = (
    "gate crane quay pilot tug berth pier lantern alarm badge log relocked crew shift radio "
    "tide mooring fuel lane clear standing watch handover supervisor dock"
)
WORDS = _VOCAB.split(" ")


def _load_mixed() -> Any:
    spec = importlib.util.spec_from_file_location(
        "make_harbour_mixed", ROOT / "scripts" / "make_harbour_mixed.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod  # dataclasses resolve annotations through sys.modules
    spec.loader.exec_module(mod)
    return mod


@dataclass
class Exhibit:
    file_id: str
    filename: str
    data: bytes
    media_type: str
    kind: str  # message | record | image | unsupported | malformed
    n_rows: int  # artifact rows this exhibit adds (0 for malformed)
    form: dict[str, str] = field(default_factory=dict)
    route: str = "files"  # files | exhibits


@dataclass
class Workload:
    seed: int
    exhibits: list[Exhibit]
    expected: dict[str, Any]


def _sentence(rng: random.Random, planted: bool, secret: bool) -> str:
    words = [rng.choice(WORDS) for _ in range(rng.randrange(6, 14))]
    if planted:
        words.insert(rng.randrange(len(words) + 1), PLANT_PHRASE)
    text = " ".join(words)
    return f"{text} call {SECRET}" if secret else text


def _messages(rng: random.Random, start: int, n: int) -> tuple[bytes, list[int], list[int]]:
    lines = ["who,at,thread,body"]
    planted: list[int] = []
    secret: list[int] = []
    for i in range(start, start + n):
        t = DAY + timedelta(seconds=rng.randrange(6 * 3600))
        roll = rng.random()
        at = t.isoformat() if roll < 0.85 else t.replace(tzinfo=None).isoformat()
        if roll > 0.98:
            at = ""
        p, s = i % PLANT_EVERY == 0, i % SECRET_EVERY == 0
        planted += [i] if p else []
        secret += [i] if s else []
        body = _sentence(rng, p, s).replace('"', "")
        lines.append(f'acct-{rng.randrange(12)},{at},t{rng.randrange(40)},"{body}"')
    return ("\n".join(lines) + "\n").encode(), planted, secret


def _records(rng: random.Random, k: int, start: int, n: int) -> tuple[bytes, list[int], int, int]:
    lines = ["event_id,device_time,door,badge,event,note"]
    planted: list[int] = []
    n_missing = n_bad = 0
    for i in range(start, start + n):
        t = DAY.replace(tzinfo=None) + timedelta(seconds=rng.randrange(6 * 3600))
        roll = rng.random()
        when = t.strftime("%Y-%m-%d %H:%M:%S")
        if roll > 0.985:
            when, n_missing = "", n_missing + 1
        elif roll > 0.97:
            when, n_bad = "clock-fault", n_bad + 1
        p = i % PLANT_EVERY == 0
        planted += [i] if p else []
        note = _sentence(rng, p, False).replace(",", " ")
        event = rng.choice(["granted", "denied", "alarm"])
        lines.append(
            f"DC{k}-{i - start:06d},{when},gate-{rng.choice('abc')},"
            f"B-{rng.randrange(500):04d},{event},{note}"
        )
    return ("\n".join(lines) + "\n").encode(), planted, n_missing, n_bad


def build(n_artifacts: int, seed: int = 12) -> Workload:
    """About `n_artifacts` artifact rows: 70% messages, 28% device-log records, plus images and
    unsupported files (counted as one row each)."""
    rng = random.Random(seed)
    mixed = _load_mixed()
    n_images = max(1, n_artifacts // 5_000)
    n_unsupported = max(1, n_artifacts // 25_000)
    n_msg = int(n_artifacts * 0.70)
    n_rec = n_artifacts - n_msg - n_images - n_unsupported
    ex: list[Exhibit] = []
    label = 0

    def next_id() -> str:
        nonlocal label
        label += 1
        return f"E{label}"

    planted_msg: list[int] = []
    secret_msg: list[int] = []
    for start in range(0, n_msg, ROWS_PER_EXHIBIT):
        n = min(ROWS_PER_EXHIBIT, n_msg - start)
        data, p, s = _messages(rng, start, n)
        planted_msg += p
        secret_msg += s
        fid = next_id()
        ex.append(
            Exhibit(
                fid,
                f"{fid}-radio-{start // ROWS_PER_EXHIBIT}.csv",
                data,
                "text/csv",
                "message",
                n,
                {"mapping": json.dumps(MAPPING), "mapping_source": "examiner"},
            )
        )
    planted_rec: list[int] = []
    n_missing = n_bad = 0
    for k, start in enumerate(range(0, n_rec, ROWS_PER_EXHIBIT)):
        n = min(ROWS_PER_EXHIBIT, n_rec - start)
        data, p, m, b = _records(rng, k, start, n)
        planted_rec += p
        n_missing += m
        n_bad += b
        fid = next_id()
        ex.append(
            Exhibit(
                fid,
                f"{fid}-door-{k}.csv",
                data,
                "text/csv",
                "record",
                n,
                {"reader": "device_log_csv", "declaration": json.dumps(DECLARATION)},
                "exhibits",
            )
        )
    for j in range(n_images):
        exif = mixed._exif(f"2026:03:12 21:{40 + j % 19:02d}:{j % 60:02d}", "-04:00")
        data = mixed._png(f"workload-{seed}-{j}", exif, [])
        fid = next_id()
        ex.append(
            Exhibit(
                fid,
                f"{fid}-camera-{j}.png",
                data,
                "image/png",
                "image",
                1,
                {"reader": "image_png"},
                "exhibits",
            )
        )
    for j in range(n_unsupported):
        fid = next_id()
        data = bytes(rng.randrange(256) for _ in range(512))
        ex.append(
            Exhibit(
                fid,
                f"{fid}-unknown-{j}.bin",
                data,
                "application/octet-stream",
                "unsupported",
                1,
                {"reader": "unsupported"},
                "exhibits",
            )
        )
    ex.append(
        Exhibit(
            "",
            "malformed-export.json",
            b'{"messages": [ {"id": 1, ',
            "application/json",
            "malformed",
            0,
        )
    )
    expected = {
        "seed": seed,
        "n_requested": n_artifacts,
        "n_rows": sum(e.n_rows for e in ex),
        "n_exhibits": len(ex) - 1,
        "by_kind": {
            k: sum(e.n_rows for e in ex if e.kind == k)
            for k in ("message", "record", "image", "unsupported")
        },
        "n_malformed_rejected_expected": 1,
        "planted_phrase": PLANT_PHRASE,
        "planted_phrase_rows": {"message": len(planted_msg), "record": len(planted_rec)},
        "secret_value_rows": len(secret_msg),
        "record_time_missing": n_missing,
        "record_time_unreadable": n_bad,
    }
    return Workload(seed, ex, expected)


def import_workload(client: Any, case_id: str, w: Workload) -> list[dict[str, Any]]:
    """Intake every exhibit. Returns one status row per exhibit (no content, no message text)."""
    out: list[dict[str, Any]] = []
    for e in w.exhibits:
        files = {"file": (e.filename, e.data, e.media_type)}
        data = dict(e.form)
        if e.file_id:
            data["file_id"] = e.file_id
        r = client.post(f"/v1/cases/{case_id}/{e.route}", files=files, data=data)
        out.append({"file_id": e.file_id or None, "kind": e.kind, "status": r.status_code})
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--artifacts", type=int, default=10_000)
    ap.add_argument("--seed", type=int, default=12)
    args = ap.parse_args()
    print(json.dumps(build(args.artifacts, args.seed).expected, indent=1))


if __name__ == "__main__":
    main()
