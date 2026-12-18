"""Phase 02 handoff 3: core timings of the heatmap, event windows and turn latency on synthetic
metadata events (no text). Run: `uv run python scripts/bench_activity.py`."""

from __future__ import annotations

import random
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from textstyle_core.activity import event_windows, heatmap, turn_latency
from textstyle_core.schemas import EvidenceEvent


def ev(i: int, t: datetime, acct: str, conv: str) -> EvidenceEvent:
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
                "account_ref": acct * 32,
                "namespace_kind": "exhibit",
                "namespace": "exhibit:E1",
            },
            "conversation": {
                "conversation_ref": conv,
                "namespace_kind": "exhibit",
                "namespace": "exhibit:E1",
            },
            "account_label": "s",
            "timestamp": {"utc": t, "status": "explicit"},
            "text": {"eligible": True},
        }
    )


rng = random.Random(1)
t0 = datetime(2023, 1, 1, tzinfo=UTC)
evs = [
    ev(
        i,
        t0 + timedelta(seconds=rng.randrange(0, 3 * 365 * 86400)),
        rng.choice("abcd"),
        format(rng.randrange(100), "032x"),
    )
    for i in range(100_000)
]
cases: list[tuple[str, Callable[[], Any]]] = [
    (
        "heatmap 3y NY",
        lambda: heatmap(evs, timezone="America/New_York", include_assumed=False, source_ids=["E1"]),
    ),
    (
        "event 1d",
        lambda: event_windows(
            evs,
            event=t0 + timedelta(days=400),
            duration=timedelta(days=1),
            timezone="UTC",
            include_assumed=False,
            source_ids=["E1"],
        ),
    ),
    ("latency", lambda: turn_latency(evs, include_assumed=False)),
]
for name, f in cases:
    ts: list[float] = []
    for _ in range(3):
        a = time.perf_counter()
        f()
        ts.append(time.perf_counter() - a)
    print(name, " ".join(f"{x * 1000:.0f}ms" for x in ts))
