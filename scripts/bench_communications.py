"""Measure the case communications routes on synthetic workloads (roadmap Phase 05).

Builds throwaway cases of synthetic Telegram group exports (`private_supergroup`, so replies
and group co-posting are both available) in a temporary directory and times the routes in
process (FastAPI TestClient: routing, validation, cached projection, edge aggregation and JSON
serialization; no network). Workloads:

- `split`: N records in exhibits of 10,000 (the focus exhibit holds 10,000 of them);
- `single`: N records in one exhibit (every record is in the focus account's exhibit);
- `group1000`: one group conversation with 1,000 distinct posting accounts.

Each exhibit has 200 accounts (Zipf-like activity) over 20 days; 30% of messages reply to an
earlier message, 2% to an id that is not in the export. The focus is the most active account.
"Cold" is the first request of a freshly created app; "warm" repeats it on that app. Memory is
the peak Python allocation of one warm request (tracemalloc) and the process's peak RSS.
Prints JSON. Nothing is written to the repo.

    uv run python scripts/bench_communications.py --records 10000 100000
"""

from __future__ import annotations

import argparse
import json
import platform
import random
import resource
import statistics
import sys
import tempfile
import time
import tracemalloc
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from textstyle_api.app import create_app
from textstyle_api.settings import Settings

ROWS_PER_EXHIBIT = 10_000
START = datetime(2025, 6, 1, tzinfo=UTC)


def _export(rng: random.Random, n: int, n_accounts: int, base_id: int) -> bytes:
    weights = [1 / (k + 1) for k in range(n_accounts)]
    who = rng.choices(range(n_accounts), weights=weights, k=n)
    msgs = []
    for i in range(n):
        m: dict[str, Any] = {
            "id": base_id + i,
            "type": "message",
            "date": (START + timedelta(seconds=i * 20 * 86400 // n)).strftime("%Y-%m-%dT%H:%M:%S"),
            "from": f"acct-{who[i]:04d}",
            "from_id": f"user{who[i]}",
            "text": f"synthetic row {i}",
        }
        roll = rng.random()
        if i and roll < 0.30:
            m["reply_to_message_id"] = base_id + rng.randrange(max(0, i - 500), i)
        elif roll < 0.32:
            m["reply_to_message_id"] = 10**9 + i
        msgs.append(m)
    doc = {"name": "bench group", "type": "private_supergroup", "id": 1, "messages": msgs}
    return json.dumps(doc).encode()


def _group1000(rng: random.Random) -> bytes:
    order = ["acct-0000"] * 50 + [f"acct-{k:04d}" for k in range(1, 1000)]
    rng.shuffle(order)
    msgs = [
        {
            "id": i + 1,
            "type": "message",
            "date": (START + timedelta(seconds=60 * i)).strftime("%Y-%m-%dT%H:%M:%S"),
            "from": who,
            "from_id": who,
            "text": f"synthetic row {i}",
        }
        for i, who in enumerate(order)
    ]
    doc = {"name": "bench group", "type": "private_supergroup", "id": 1, "messages": msgs}
    return json.dumps(doc).encode()


def _pct(xs: list[float], q: float) -> float:
    s = sorted(xs)
    return s[min(len(s) - 1, max(0, round(q * (len(s) - 1))))]


def _summary(ms: list[float]) -> dict[str, Any]:
    return {
        "n": len(ms),
        "p50_ms": round(statistics.median(ms), 1),
        "p95_ms": round(_pct(ms, 0.95), 1),
    }


def _peak_rss_mb() -> float:
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return round(rss / (1024 * 1024 if sys.platform == "darwin" else 1024), 1)


def run(name: str, exhibits: list[bytes], cold_runs: int, warm_runs: int) -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as tmp:
        biggest = max(len(x) for x in exhibits)
        settings = Settings(cases_dir=Path(tmp) / "cases", max_file_bytes=biggest + 1024)

        def client() -> TestClient:
            return TestClient(create_app(settings=settings), raise_server_exceptions=True)

        c = client()
        case_id = c.post("/v1/cases", json={"name": "bench"}).json()["case_id"]
        for k, data in enumerate(exhibits):
            r = c.post(
                f"/v1/cases/{case_id}/files",
                files={"file": (f"x{k}.json", data, "application/json")},
                data={"file_id": f"E{k + 1}"},
            )
            assert r.status_code == 201, r.text
        base = f"/v1/cases/{case_id}/communications"
        snap = c.get(f"/v1/cases/{case_id}/evidence/events", params={"limit": 1}).json()[
            "snapshot"
        ]["snapshot_id"]
        accounts = c.get(
            f"{base}/accounts", params={"snapshot_id": snap, "file_id": "E1", "limit": 200}
        ).json()["accounts"]
        top = max(accounts, key=lambda a: a["n_records"])
        focus = top["account"]["account"]["account_ref"]
        ego = c.get(base, params={"focus": focus, "edge_type": ["reply", "co_post"]}).json()
        p = ego["result"]["payload"]
        top_edge = p["graph"][0]["edges"][0]["edge_id"]
        week = {"start": "2025-06-08T00:00:00+00:00", "end": "2025-06-15T00:00:00+00:00"}
        queries: dict[str, tuple[str, dict[str, Any]]] = {
            "ego_direct_reply_all_time": (base, {"focus": focus}),
            "ego_reply_co_post_one_week": (
                base,
                {"focus": focus, "edge_type": ["reply", "co_post"], **week},
            ),
            "edges_page_100_by_count": (
                f"{base}/edges",
                {
                    "focus": focus,
                    "snapshot_id": snap,
                    "edge_type": ["reply", "co_post"],
                    "sort": "count",
                    "limit": 100,
                },
            ),
            "edge_records_page_100": (
                f"{base}/edges/{top_edge}/records",
                {"focus": focus, "snapshot_id": snap, "limit": 100},
            ),
        }
        out: dict[str, Any] = {
            "workload": name,
            "records": sum(json.loads(x)["messages"].__len__() for x in exhibits),
            "exhibits": len(exhibits),
            "focus_records": top["n_records"],
            "neighbors_reply_co_post": p["n_neighbors"],
            "edges_reply_co_post": p["n_edges"],
            "graph_shown": len(p["graph"]),
            "neighbors_omitted": p["n_neighbors_omitted"],
        }
        for qname, (url, params) in queries.items():
            cold_ms: list[float] = []
            warm_ms: list[float] = []
            sizes: set[int] = set()
            peak = 0
            for i in range(cold_runs):
                fresh = client()
                t0 = time.perf_counter()
                r = fresh.get(url, params=params)
                cold_ms.append((time.perf_counter() - t0) * 1000)
                assert r.status_code == 200, r.text
                sizes.add(len(r.content))
                if i == 0:
                    for _ in range(warm_runs):
                        t0 = time.perf_counter()
                        r = fresh.get(url, params=params)
                        warm_ms.append((time.perf_counter() - t0) * 1000)
                        sizes.add(len(r.content))
                    tracemalloc.start()
                    fresh.get(url, params=params)
                    peak = tracemalloc.get_traced_memory()[1]
                    tracemalloc.stop()
            out[qname] = {
                "cold": _summary(cold_ms),
                "warm": _summary(warm_ms),
                "response_bytes": sorted(sizes),
                "warm_request_peak_alloc_mb": round(peak / 2**20, 1),
            }
        out["process_peak_rss_mb"] = _peak_rss_mb()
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
    results = []
    for n in args.records:
        rng = random.Random(n)
        split = [
            _export(rng, min(ROWS_PER_EXHIBIT, n - k), 200, 1)
            for k in range(0, n, ROWS_PER_EXHIBIT)
        ]
        results.append(run(f"split_{n}", split, args.cold, args.warm))
        if n > ROWS_PER_EXHIBIT:
            results.append(run(f"single_{n}", [_export(rng, n, 200, 1)], args.cold, args.warm))
    results.append(run("group1000", [_group1000(random.Random(1000))], args.cold, args.warm))
    print(json.dumps({"host": host, "results": results}, indent=2))


if __name__ == "__main__":
    main()
