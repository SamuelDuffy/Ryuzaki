"""Measure the case timeline routes on synthetic workloads (roadmap Phase 02, handoff 1).

Builds a throwaway case of N synthetic mapped-CSV records (random times over one year: mostly
explicit offsets, some zoneless, some missing or unreadable) in a temporary directory, then
times the timeline and drilldown routes in process (FastAPI TestClient: routing, validation,
projection, aggregation and JSON serialization; no network). "Cold" is the first request of a
freshly created app; "warm" repeats the same request on that app. Prints JSON: per-query
p50/p95 in milliseconds, sample counts and response bytes. Nothing is written to the repo.

    uv run python scripts/bench_timeline.py --records 10000 100000
"""

from __future__ import annotations

import argparse
import json
import platform
import random
import statistics
import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from textstyle_api.app import create_app
from textstyle_api.settings import Settings

ROWS_PER_EXHIBIT = 10_000
MAPPING = {"speaker": "who", "text": "body", "timestamp": "at", "conversation_id": "thread"}
YEAR = datetime(2025, 1, 1, tzinfo=UTC)


def _exhibit(rng: random.Random, n: int) -> bytes:
    lines = ["who,at,thread,body"]
    for i in range(n):
        t = YEAR + timedelta(seconds=rng.randrange(365 * 86400))
        roll = rng.random()
        if roll < 0.80:
            at = t.isoformat()
        elif roll < 0.95:
            at = t.replace(tzinfo=None).isoformat()
        elif roll < 0.98:
            at = ""
        else:
            at = "unreadable"
        lines.append(f"acct-{rng.randrange(20)},{at},t{rng.randrange(50)},synthetic row {i}")
    return ("\n".join(lines) + "\n").encode()


def _pct(xs: list[float], q: float) -> float:
    s = sorted(xs)
    return s[min(len(s) - 1, max(0, round(q * (len(s) - 1))))]


def _summary(ms: list[float], sizes: list[int]) -> dict[str, Any]:
    return {
        "n": len(ms),
        "p50_ms": round(statistics.median(ms), 1),
        "p95_ms": round(_pct(ms, 0.95), 1),
        "response_bytes": sorted(set(sizes)),
    }


def run(n_records: int, cold_runs: int, warm_runs: int) -> dict[str, Any]:
    rng = random.Random(n_records)
    with tempfile.TemporaryDirectory() as tmp:
        settings = Settings(cases_dir=Path(tmp) / "cases", max_file_bytes=4 * 1024 * 1024)

        def client() -> TestClient:
            return TestClient(create_app(settings=settings), raise_server_exceptions=True)

        c = client()
        case_id = c.post("/v1/cases", json={"name": "bench"}).json()["case_id"]
        k = 0
        while k * ROWS_PER_EXHIBIT < n_records:
            n = min(ROWS_PER_EXHIBIT, n_records - k * ROWS_PER_EXHIBIT)
            files = {"file": (f"x{k}.csv", _exhibit(rng, n), "text/csv")}
            data = {"file_id": f"E{k + 1}", "mapping": json.dumps(MAPPING)}
            r = c.post(
                f"/v1/cases/{case_id}/files",
                files=files,
                data=data | {"mapping_source": "examiner"},
            )
            assert r.status_code == 201, r.text
            k += 1
        base = f"/v1/cases/{case_id}"
        first = c.get(f"{base}/timeline", params={"granularity": "day", "tz": "UTC"}).json()
        snap = first["result"]["snapshot_id"]
        assert first["result"]["payload"]["status_counts"]["n_records"] == n_records
        queries: dict[str, tuple[str, dict[str, Any]]] = {
            "timeline_day_year_new_york": (
                f"{base}/timeline",
                {"granularity": "day", "tz": "America/New_York"},
            ),
            "timeline_hour_two_weeks_assumed": (
                f"{base}/timeline",
                {
                    "granularity": "hour",
                    "tz": "Europe/London",
                    "include_assumed": True,
                    "start": "2025-03-20T00:00:00+00:00",
                    "end": "2025-04-03T00:00:00+00:00",
                },
            ),
            "records_page_100_one_day": (
                f"{base}/timeline/records",
                {
                    "snapshot_id": snap,
                    "limit": 100,
                    "start": "2025-06-01T04:00:00+00:00",
                    "end": "2025-06-02T04:00:00+00:00",
                },
            ),
        }
        out: dict[str, Any] = {"records": n_records, "exhibits": k}
        for name, (url, params) in queries.items():
            cold_ms: list[float] = []
            cold_bytes: list[int] = []
            warm_ms: list[float] = []
            warm_bytes: list[int] = []
            for i in range(cold_runs):
                fresh = client()
                t0 = time.perf_counter()
                r = fresh.get(url, params=params)
                cold_ms.append((time.perf_counter() - t0) * 1000)
                assert r.status_code == 200, r.text
                cold_bytes.append(len(r.content))
                if i == 0:
                    for _ in range(warm_runs):
                        t0 = time.perf_counter()
                        r = fresh.get(url, params=params)
                        warm_ms.append((time.perf_counter() - t0) * 1000)
                        warm_bytes.append(len(r.content))
            out[name] = {
                "cold": _summary(cold_ms, cold_bytes),
                "warm": _summary(warm_ms, warm_bytes),
            }
        return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--records", type=int, nargs="+", default=[10_000, 100_000])
    ap.add_argument("--cold", type=int, default=5)
    ap.add_argument("--warm", type=int, default=20)
    args = ap.parse_args()
    host = {
        "machine": platform.machine(),
        "system": f"{platform.system()} {platform.release()}",
        "python": platform.python_version(),
        "processor": platform.processor(),
    }
    results = [run(n, args.cold, args.warm) for n in args.records]
    print(json.dumps({"host": host, "results": results}, indent=2))


if __name__ == "__main__":
    main()
