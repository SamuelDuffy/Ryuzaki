"""Text reuse benchmark runs (roadmap Phase 03, handoff 2). Synthetic data only.

    uv run python scripts/bench_reuse.py calibrate
        Grid over the verifier settings on the calibration fixtures; the predeclared rule
        picks the operating point (calibration pair precision >= 0.95 and candidate recall
        >= 0.95, then highest pair recall, then highest span-IoU share, then fewest alignment
        cells, then the smallest band, margin and penalty). Also measures the index floor's
        effect (6/8/10 tokens) and the template fixture. Writes
        artifacts/runs/reuse_calibration-<hash8>/.
    uv run python scripts/bench_reuse.py heldout --operating-point <calibration dir>
        Runs the frozen operating point once on the held-out fixtures (refuses if the code's
        defaults differ from it) and checks the roadmap gate. Writes
        artifacts/runs/reuse_heldout-<hash8>/.
    uv run python scripts/bench_reuse.py scale --messages 10000 100000
        Wall time, peak traced memory, postings frequency, caps and candidate ratios of the
        core search, and the case route's latency, on generated corpora. Writes
        artifacts/runs/reuse_scale-<hash8>/timings.json.

No message text is written: outputs hold counts, rates and settings only.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import random
import statistics
import subprocess
import tempfile
import time
import tracemalloc
from collections import Counter
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any

from textstyle_core.reuse import ReuseParams, find_reuse
from textstyle_eval import reuse_bench as rb

ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "artifacts" / "runs"
GRID = {"mismatch_penalty": (1, 2), "band": (2, 4, 8), "margin": (4, 8, 16)}
CAL_TEMPLATE_SEED = 105
HELD_TEMPLATE_SEED = 205


def _git() -> str:
    try:
        return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def _host() -> dict[str, str]:
    return {
        "machine": platform.machine(),
        "processor": platform.processor(),
        "system": f"{platform.system()} {platform.release()}",
        "python": platform.python_version(),
    }


def _run_dir(prefix: str, config: dict[str, Any]) -> Path:
    h = hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()[:8]
    d = RUNS / f"{prefix}-{h}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _write(d: Path, name: str, obj: Any) -> None:
    (d / name).write_text(json.dumps(obj, indent=1, sort_keys=True, default=str) + "\n")


def _evaluate(
    fixtures: list[rb.Fixture], params: ReuseParams, cache: dict[str, Any], n_boot: int
) -> tuple[list[rb.FixtureEval], dict[str, Any]]:
    evals = [rb.evaluate_fixture(fx, params, oracle_cache=cache) for fx in fixtures]
    s = rb.summarize(evals, fixtures, n_boot=n_boot)
    s["exact_oracle_equal_all"] = all(e.exact_oracle_equal for e in evals)
    s["exact_oracle_symmetric_difference"] = sum(e.exact_oracle_diff or 0 for e in evals)
    s["alignment_cells"] = sum(e.work["n_alignment_cells"] for e in evals)
    return evals, s


def _template_report(split: str, seed: int, params: ReuseParams) -> dict[str, Any]:
    """The 14-token disclaimer in 200 messages: capped (defaults) and uncapped."""
    fx = rb.make_template_fixture(split, seed)
    truth_docs = {o.msg for o in fx.occurrences}
    out: dict[str, Any] = {"n_messages": len(fx.texts), "n_template_messages": len(truth_docs)}
    uncapped = replace(params, posting_cap=10_000)
    for label, p in (("default_cap", params), ("uncapped", uncapped)):
        f = find_reuse(fx.texts, p)
        templ = [g for g in f.groups if g.template]
        best = max(templ, key=lambda g: len(g.occurrences), default=None)
        n_pairs = len(truth_docs) * (len(truth_docs) - 1) // 2
        verified = {
            (h.a, h.b) for h in f.hits if h.a in truth_docs and h.b in truth_docs and h.edits == 0
        }
        out[label] = {
            "posting_cap": p.posting_cap,
            "template_groups": len(templ),
            "largest_template_occurrences": len(best.occurrences) if best else 0,
            "largest_template_basis": best.template_basis if best else None,
            "largest_template_messages_recovered": len(
                {o.doc for o in best.occurrences} & truth_docs
            )
            if best
            else 0,
            "verified_template_pairs": len(verified),
            "template_pairs_total": n_pairs,
            "partial_recall": bool(f.work.partial_reasons),
            "partial_reasons": list(f.work.partial_reasons),
            "n_postings_skipped": f.work.n_postings_skipped,
            "non_template_hits": sum(
                1 for h in f.hits if not (h.a in truth_docs and h.b in truth_docs)
            ),
        }
    return out


def calibrate(n_boot: int) -> Path:
    fixtures = [rb.make_fixture("calibration", s) for s in rb.CALIBRATION_SEEDS]
    base = ReuseParams()
    config = {
        "bench_version": rb.BENCH_VERSION,
        "split": "calibration",
        "seeds": list(rb.CALIBRATION_SEEDS),
        "template_seed": CAL_TEMPLATE_SEED,
        "grid": GRID,
        "fixed": {k: v for k, v in asdict(base).items() if k not in GRID},
        "selection_rule": "precision>=0.95 and candidate_recall>=0.95; max pair_recall; max "
        "span_iou_share; min alignment_cells; min band, margin, mismatch_penalty",
        "n_bootstrap": n_boot,
    }
    d = _run_dir("reuse_calibration", config)
    cache: dict[str, Any] = {}
    grid: list[dict[str, Any]] = []
    for pen in GRID["mismatch_penalty"]:
        for band in GRID["band"]:
            for margin in GRID["margin"]:
                p = replace(base, mismatch_penalty=pen, band=band, margin=margin)
                _, s = _evaluate(fixtures, p, cache, n_boot)
                grid.append(
                    {
                        "params": {"mismatch_penalty": pen, "band": band, "margin": margin},
                        "summary": s,
                    }
                )
                print(pen, band, margin, s["pair_precision"]["value"], s["pair_recall"]["value"])

    def ok(r: dict[str, Any]) -> bool:
        s = r["summary"]
        return (s["pair_precision"]["value"] or 0) >= 0.95 and (
            s["candidate_recall"]["value"] or 0
        ) >= 0.95

    eligible = [r for r in grid if ok(r)]
    if not eligible:
        raise SystemExit("no grid point meets the calibration constraints")
    chosen = min(
        eligible,
        key=lambda r: (
            -(r["summary"]["pair_recall"]["value"] or 0),
            -(r["summary"]["span_iou_share"]["value"] or 0),
            r["summary"]["alignment_cells"],
            r["params"]["band"],
            r["params"]["margin"],
            r["params"]["mismatch_penalty"],
        ),
    )
    op = asdict(replace(base, **chosen["params"]))
    evals, summary = _evaluate(fixtures, ReuseParams(**op), cache, n_boot)
    floor = {}
    for fl in (6, 8, 10):
        p = ReuseParams(**{**op, "min_index_tokens": fl})
        fe = [rb.evaluate_fixture(fx, p, oracles=False) for fx in fixtures]
        s = rb.summarize(fe, fixtures, n_boot=0)
        floor[str(fl)] = {
            "messages_below_floor": sum(e.work["n_below_floor"] for e in fe),
            "n_messages": sum(e.n_messages for e in fe),
            "predicted_pairs": s["n_predicted_pairs"],
            "false_positive_pairs": s["n_false_positive_pairs"],
            "short_stratum": rb.strata(fe, fixtures).get("length:short"),
            "note": "envelope pairs are defined with the same floor, so recall rows compare "
            "different denominators; the short stratum shows what each floor admits",
        }
    _write(d, "config.json", config | {"git_commit": _git(), "host": _host()})
    _write(d, "grid.json", grid)
    _write(d, "operating_point.json", op)
    _write(d, "metrics.json", summary | {"strata": rb.strata(evals, fixtures)})
    _write(d, "review.json", [e.review | {"fixture": e.name} for e in evals])
    _write(d, "floor_effect.json", floor)
    _write(
        d, "template.json", _template_report("calibration", CAL_TEMPLATE_SEED, ReuseParams(**op))
    )
    print(d)
    return d


def heldout(op_dir: Path, n_boot: int) -> Path:
    op = json.loads((op_dir / "operating_point.json").read_text())
    params = ReuseParams(**op)
    if params != ReuseParams():
        raise SystemExit("the code defaults differ from the frozen operating point")
    fixtures = [rb.make_fixture("heldout", s) for s in rb.HELDOUT_SEEDS]
    config = {
        "bench_version": rb.BENCH_VERSION,
        "split": "heldout",
        "seeds": list(rb.HELDOUT_SEEDS),
        "template_seed": HELD_TEMPLATE_SEED,
        "operating_point": op,
        "operating_point_from": str(op_dir.relative_to(ROOT)),
        "n_bootstrap": n_boot,
    }
    d = _run_dir("reuse_heldout", config)
    evals, summary = _evaluate(fixtures, params, {}, n_boot)
    review = [e.review | {"fixture": e.name} for e in evals]
    tool = sum(r["tool_pairs"] or 0 for r in review)
    chrono = sum(r["chronological_pairs"] or 0 for r in review)
    near_off = replace(params, near_copy=False)
    off_evals = [rb.evaluate_fixture(fx, near_off, oracles=False) for fx in fixtures]
    _write(d, "config.json", config | {"git_commit": _git(), "host": _host()})
    _write(d, "metrics.json", summary)
    _write(d, "strata.json", rb.strata(evals, fixtures))
    _write(d, "gate.json", rb.gate(summary, summary["exact_oracle_equal_all"]))
    _write(
        d,
        "review.json",
        {
            "per_fixture": review,
            "tool_pairs_total": tool,
            "chronological_pairs_total": chrono,
            "reduction_factor": chrono / tool if tool else None,
        },
    )
    _write(
        d,
        "near_copy_disabled.json",
        rb.summarize(off_evals, fixtures, n_boot=0) | {"strata": rb.strata(off_evals, fixtures)},
    )
    _write(d, "template.json", _template_report("heldout", HELD_TEMPLATE_SEED, params))
    print(d)
    return d


# -- scale ----------------------------------------------------------------------------------------


def scale_texts(n: int, seed: int) -> list[str]:
    """Chat-like messages (3-40 tokens, Zipf-like words); 1% carry an edited copy of one of
    200 passages and 0.5% the disclaimer."""
    rng = random.Random(seed)
    vocab = rb._vocab(rng, 5000)
    weights = [1 / (r + 1) for r in range(len(vocab))]
    words = rng.choices(vocab, weights=weights, k=n * 25)
    passages = [rng.choices(vocab, k=rng.randint(12, 30)) for _ in range(200)]
    out: list[str] = []
    pos = 0
    for _ in range(n):
        k = rng.randint(3, 40)
        body = words[pos : pos + k]
        pos = (pos + k) % (len(words) - 50)
        roll = rng.random()
        if roll < 0.01:
            p = list(rng.choice(passages))
            p[rng.randrange(len(p))] = rng.choice(vocab)
            body = body[: k // 2] + p + body[k // 2 :]
        elif roll < 0.015:
            body = [*body, *rb.DISCLAIMER]
        out.append(" ".join(body))
    return out


def _core_scale(n: int) -> dict[str, Any]:
    texts = scale_texts(n, seed=7)
    params = ReuseParams()
    t = time.perf_counter()
    f = find_reuse(texts, params)
    wall = time.perf_counter() - t
    tracemalloc.start()
    find_reuse(texts, params)
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    w = f.work
    n_idx = w.n_indexed
    classes = Counter(h.match_class for h in f.hits)
    return {
        "messages": n,
        "wall_seconds": round(wall, 2),
        "peak_traced_mib": round(peak / 2**20, 1),
        "work": asdict(w) | {"partial_reasons": list(w.partial_reasons)},
        "candidate_pairs_per_indexed_pair": w.n_candidate_pairs / (n_idx * (n_idx - 1) / 2)
        if n_idx > 1
        else None,
        "verified_hits_per_candidate_region": w.n_verified_hits / w.n_candidate_regions
        if w.n_candidate_regions
        else None,
        "hits_by_class": dict(classes),
        "template_groups": sum(g.template for g in f.groups),
    }


def _route_scale(n: int, samples: int) -> dict[str, Any]:
    from fastapi.testclient import TestClient
    from textstyle_api.app import create_app
    from textstyle_api.settings import Settings

    texts = scale_texts(n, seed=7)
    mapping = {"speaker": "who", "text": "body", "timestamp": "at", "conversation_id": "thread"}
    with tempfile.TemporaryDirectory() as tmp:
        app = create_app(settings=Settings(cases_dir=Path(tmp) / "store"))
        c = TestClient(app)
        case_id = c.post("/v1/cases", json={"name": "reuse bench"}).json()["case_id"]
        per = 10_000
        for x in range(0, n, per):
            lines = ["who,at,thread,body"] + [
                f"acct-{i % 20},2025-01-01T00:00:00+00:00,t{i % 50},{t}"
                for i, t in enumerate(texts[x : x + per], start=x)
            ]
            files = {"file": ("log.csv", ("\n".join(lines) + "\n").encode(), "text/csv")}
            data = {
                "file_id": f"E{x // per + 1}",
                "mapping": json.dumps(mapping),
                "mapping_source": "examiner",
            }
            r = c.post(f"/v1/cases/{case_id}/files", files=files, data=data)
            assert r.status_code == 201, r.status_code
        ms: list[float] = []
        size = 0
        for _ in range(samples):
            t = time.perf_counter()
            r = c.get(f"/v1/cases/{case_id}/reuse")
            ms.append((time.perf_counter() - t) * 1000)
            assert r.status_code == 200, r.status_code
            size = len(r.content)
        body = r.json()["result"]
    return {
        "messages": n,
        "samples": samples,
        "p50_ms": round(statistics.median(ms), 1),
        "max_ms": round(max(ms), 1),
        "response_bytes": size,
        "status": body["status"],
        "reasons": body["reasons"],
        "n_pairs": body["payload"]["n_pairs"],
        "n_groups": body["payload"]["n_groups"],
        "truncated": body["payload"]["truncated"],
    }


def scale(sizes: list[int], samples: int) -> Path:
    config = {
        "bench_version": rb.BENCH_VERSION,
        "sizes": sizes,
        "route_samples": samples,
        "params": asdict(ReuseParams()),
    }
    d = _run_dir("reuse_scale", config)
    core = [_core_scale(n) for n in sizes]
    route = [_route_scale(n, samples) for n in sizes]
    _write(
        d,
        "timings.json",
        config
        | {
            "git_commit": _git(),
            "host": _host(),
            "core": core,
            "route": route,
            "notes": "core: find_reuse in process (wall without tracing; peak from a second, "
            "traced run). route: GET /v1/cases/{id}/reuse through the FastAPI TestClient, "
            "including parsing every exhibit (nothing is cached).",
        },
    )
    print(d)
    return d


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("calibrate")
    c.add_argument("--n-boot", type=int, default=2000)
    h = sub.add_parser("heldout")
    h.add_argument("--operating-point", type=Path, required=True)
    h.add_argument("--n-boot", type=int, default=2000)
    s = sub.add_parser("scale")
    s.add_argument("--messages", type=int, nargs="+", default=[10_000, 100_000])
    s.add_argument("--samples", type=int, default=3)
    a = ap.parse_args()
    if a.cmd == "calibrate":
        calibrate(a.n_boot)
    elif a.cmd == "heldout":
        heldout(a.operating_point.resolve(), a.n_boot)
    else:
        scale(a.messages, a.samples)


if __name__ == "__main__":
    main()
