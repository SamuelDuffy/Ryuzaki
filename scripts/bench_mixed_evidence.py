"""RP12 mixed-evidence benchmark: case routes over a seeded synthetic workload.

Builds a throwaway case from `make_harbour_mixed_workload.py` (messages, device-log records,
images, unsupported files, one malformed item) at each requested size, then times the manifest,
artifact table, timeline and (when the route exists at this commit) search and review routes in
process with the FastAPI TestClient: routing, validation, projection, JSON serialization; no
network, no browser. "Cold" is the first request of a freshly created app on the stored case,
"warm" repeats the same request on one app. Per route it records p50/p95 latency, response
bytes and peak memory (tracemalloc peak of one extra untimed request, plus the process peak RSS
after the route). A route that is not in the OpenAPI of this commit is recorded as
status "unavailable" with null numbers, never estimated.

Everything is written under artifacts/runs/mixed_bench-<run_id>/ (metrics.json, workload.json,
bench_manifest.json with the sha256 of each file, host and commit); stdout prints only the path.

    uv run python scripts/bench_mixed_evidence.py --artifacts 10000 100000
    uv run python scripts/bench_mixed_evidence.py --artifacts 2000 --cold 2 --warm 5   # smoke
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import platform
import resource
import statistics
import subprocess
import sys
import tempfile
import time
import tracemalloc
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from textstyle_api.app import create_app
from textstyle_api.settings import Settings

ROOT = Path(__file__).resolve().parents[1]
# Proposed, not release limits (docs/roadmap/review-platform.md RP12). Evaluated on this host only.
BUDGETS = {"search_phrase": ("warm", 750.0), "artifacts_first_page": ("warm", 500.0)}


def _load_workload() -> Any:
    spec = importlib.util.spec_from_file_location(
        "make_harbour_mixed_workload", ROOT / "scripts" / "make_harbour_mixed_workload.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def _pct(xs: list[float], q: float) -> float:
    s = sorted(xs)
    return s[min(len(s) - 1, max(0, round(q * (len(s) - 1))))]


def _summary(ms: list[float], sizes: list[int]) -> dict[str, Any]:
    return {
        "n": len(ms),
        "p50_ms": round(statistics.median(ms), 2),
        "p95_ms": round(_pct(ms, 0.95), 2),
        "response_bytes": sorted(set(sizes)),
    }


def _rss_bytes() -> int:
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak if platform.system() == "Darwin" else peak * 1024  # Linux reports KiB


def _git_commit() -> str | None:
    r = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=False
    )
    return r.stdout.strip() or None


def _routes(
    base: str, first_cursor: str | None, snap: str
) -> dict[str, tuple[str, str, dict[str, Any]]]:
    """name -> (method, url, params). `search` and `review` are looked up in the OpenAPI."""
    routes: dict[str, tuple[str, str, dict[str, Any]]] = {
        "manifest": ("GET", f"{base}/manifest", {}),
        "artifacts_first_page": ("GET", f"{base}/artifacts", {"limit": 100}),
        "artifacts_kind_record_page": (
            "GET",
            f"{base}/artifacts",
            {"limit": 100, "kind": "record"},
        ),
        "timeline_day": ("GET", f"{base}/timeline", {"granularity": "day", "tz": "UTC"}),
        "timeline_records_page": (
            "GET",
            f"{base}/timeline/records",
            {"snapshot_id": snap, "limit": 100},
        ),
    }
    routes["search_phrase"] = ("POST", f"{base}/search", {})
    if first_cursor:
        routes["artifacts_second_page"] = (
            "GET",
            f"{base}/artifacts",
            {"limit": 100, "cursor": first_cursor},
        )
    return routes


def _absent_routes(app_paths: set[str]) -> dict[str, str]:
    """Routes the brief names that this commit does not have (RP04 search, RP05 review)."""
    out = {}
    for name, suffix in (("review_state", "/review"), ("search_phrase", "/search")):
        if f"/v1/cases/{{case_id}}{suffix}" not in app_paths:
            out[name] = f"/v1/cases/{{case_id}}{suffix} is not in this commit's OpenAPI"
    return out


def run(wl: Any, n_artifacts: int, cold_runs: int, warm_runs: int) -> dict[str, Any]:
    w = wl.build(n_artifacts)
    with tempfile.TemporaryDirectory() as tmp:
        settings = Settings(cases_dir=Path(tmp) / "cases", max_file_bytes=4 * 1024 * 1024)

        def client() -> TestClient:
            return TestClient(create_app(settings=settings), raise_server_exceptions=True)

        c = client()
        case_id = c.post("/v1/cases", json={"name": "mixed bench"}).json()["case_id"]
        t0 = time.perf_counter()
        intake = wl.import_workload(c, case_id, w)
        import_s = time.perf_counter() - t0
        base = f"/v1/cases/{case_id}"
        first = c.get(f"{base}/artifacts", params={"limit": 100}).json()
        snap = c.get(f"{base}/timeline", params={"granularity": "day", "tz": "UTC"}).json()[
            "result"
        ]["snapshot_id"]
        facets = first["facets"]
        checks = {
            "n_rows_matches_generator": first["n_in_scope"] == w.expected["n_rows"],
            "rows_by_kind_match_generator": {k["kind"]: k["n_rows"] for k in facets["kinds"]}
            == w.expected["by_kind"],
            "malformed_item_rejected": [r["status"] for r in intake if r["kind"] == "malformed"]
            == [422],
            "all_other_exhibits_imported": all(
                r["status"] == 201 for r in intake if r["kind"] != "malformed"
            ),
        }
        routes = _routes(base, first["next_cursor"], snap)
        paths = set(c.get("/openapi.json").json()["paths"])
        absent = _absent_routes(paths)
        routes = {k: v for k, v in routes.items() if k not in absent}
        if "search_phrase" in routes:
            hits = c.post(
                f"{base}/search", json={"query": f'"{w.expected["planted_phrase"]}"'}
            ).json()
            checks["search_hits_match_generator"] = hits.get("n_hits") == sum(
                w.expected["planted_phrase_rows"].values()
            )
        out_routes: dict[str, Any] = {
            name: {"status": "unavailable", "reason": why, "cold": None, "warm": None}
            for name, why in absent.items()
        }
        for name, (method, url, params) in routes.items():
            body = {"query": f'"{w.expected["planted_phrase"]}"'} if method == "POST" else None
            cold_ms: list[float] = []
            cold_bytes: list[int] = []
            warm_ms: list[float] = []
            warm_bytes: list[int] = []
            for i in range(cold_runs):
                fresh = client()
                t0 = time.perf_counter()
                r = fresh.request(method, url, params=params, json=body)
                cold_ms.append((time.perf_counter() - t0) * 1000)
                assert r.status_code == 200, (name, r.status_code)
                cold_bytes.append(len(r.content))
                if i == 0:
                    for _ in range(warm_runs):
                        t0 = time.perf_counter()
                        r = fresh.request(method, url, params=params, json=body)
                        warm_ms.append((time.perf_counter() - t0) * 1000)
                        warm_bytes.append(len(r.content))
                    tracemalloc.start()
                    fresh.request(method, url, params=params, json=body)
                    _, peak = tracemalloc.get_traced_memory()
                    tracemalloc.stop()
            out_routes[name] = {
                "status": "measured",
                "cold": _summary(cold_ms, cold_bytes),
                "warm": _summary(warm_ms, warm_bytes),
                "tracemalloc_peak_bytes": peak,
                "process_peak_rss_bytes_after": _rss_bytes(),
            }
        budgets: dict[str, Any] = {}
        for name, (which, limit_ms) in BUDGETS.items():
            row = out_routes.get(name)
            p95 = row[which]["p95_ms"] if row and row["status"] == "measured" else None
            budgets[name] = {
                "proposed_limit_p95_ms": limit_ms,
                "basis": which,
                "p95_ms": p95,
                "status": "unavailable"
                if p95 is None
                else ("within" if p95 < limit_ms else "missed"),
            }
        return {
            "n_artifacts_requested": n_artifacts,
            "expected": w.expected,
            "import_seconds": round(import_s, 2),
            "intake": intake,
            "checks": checks,
            "evidence_coverage": {
                "n_exhibits": facets["n_exhibits"],
                "n_rows": facets["n_rows"],
                "provided": facets.get("provided"),
                "missing": facets.get("missing"),
                "unsupported": facets.get("unsupported"),
                "time_status": facets.get("time"),
            },
            "routes": out_routes,
            "proposed_budgets": budgets,
            "not_measured_here": {
                "task_completion": "unavailable: needs a human or scripted-UI run",
                "mistakes": "unavailable: needs a human or scripted-UI run",
                "click_count": "unavailable: needs a human or scripted-UI run",
                "task_timing": "unavailable: needs a human or scripted-UI run",
            },
        }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--artifacts", type=int, nargs="+", default=[10_000, 100_000])
    ap.add_argument("--cold", type=int, default=5)
    ap.add_argument("--warm", type=int, default=20)
    ap.add_argument("--out", type=Path, default=None, help="run directory (default: new)")
    args = ap.parse_args()
    wl = _load_workload()
    started = datetime.now(UTC)
    run_id = f"mixed_bench-{started:%Y%m%dT%H%M%SZ}"
    out = args.out or ROOT / "artifacts" / "runs" / run_id
    out.mkdir(parents=True, exist_ok=True)
    load_start = os.getloadavg()
    results = [run(wl, n, args.cold, args.warm) for n in args.artifacts]
    load_end = os.getloadavg()
    host = {
        "machine": platform.machine(),
        "system": f"{platform.system()} {platform.release()}",
        "python": platform.python_version(),
        "processor": platform.processor(),
    }
    (out / "metrics.json").write_text(
        json.dumps({"host": host, "results": results}, indent=1) + "\n", encoding="utf-8"
    )
    (out / "workload.json").write_text(
        json.dumps([r["expected"] for r in results], indent=1) + "\n", encoding="utf-8"
    )
    files = {
        p.name: hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(out.iterdir())
        if p.name != "bench_manifest.json"
    }
    manifest = {
        "run_id": out.name,
        "kind": "mixed_evidence_benchmark",
        "started_utc": started.isoformat(),
        "git_commit": _git_commit(),
        "argv": sys.argv[1:],
        "seed": 12,
        "sizes": args.artifacts,
        "cold_runs": args.cold,
        "warm_runs": args.warm,
        "method": "in-process FastAPI TestClient; no network; synthetic data only",
        "host": host,
        # Host load (1, 5, 15 min averages) when the run started and ended: other processes on
        # a shared machine slow every route, so read the latencies with it.
        "load_average": {
            "n_cpus": os.cpu_count(),
            "start": [round(x, 2) for x in load_start],
            "end": [round(x, 2) for x in load_end],
        },
        "all_checks_passed": all(all(r["checks"].values()) for r in results),
        "files_sha256": files,
    }
    (out / "bench_manifest.json").write_text(
        json.dumps(manifest, indent=1) + "\n", encoding="utf-8"
    )
    print(out)
    return 0 if manifest["all_checks_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
