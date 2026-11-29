"""Latency and memory of one comparison by input size (W3-F requirement).

    uv run python scripts/latency_benchmark.py --profile data/models/profile-luar-2c424d74.pkl \
        [--sizes 10 25 100 250] [--repeats 5]

Runs the deployed LuarPipeline (gates, LUAR, LR, decision, validation tables, habits) on
synthetic chat messages of realistic length, so no dataset is needed. Note that the profile
subsamples each side to its largest validated size, so sizes above it measure the subsampling
path. Run on an otherwise idle machine: background jobs inflate the numbers.
Reports wall-clock p50/p95 per size, peak RSS of the process, and a cold start (first call, which
loads the model). Numbers only -> artifacts/analyses/latency-<hash8>/report.json.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import resource
import time
from pathlib import Path

import numpy as np
from textstyle_api.scoring_wiring import LuarPipeline
from textstyle_core.schemas import Corpus, Message, QualityReport
from textstyle_eval.artifacts.io import write_json

WORDS = [
    "ok",
    "so",
    "i",
    "think",
    "the",
    "build",
    "failed",
    "again",
    "because",
    "the",
    "config",
    "path",
    "was",
    "wrong",
    "but",
    "after",
    "i",
    "restarted",
    "it",
    "worked",
    "fine",
    "thanks",
    "for",
    "the",
    "help",
    "yesterday",
    "honestly",
    "not",
    "sure",
    "why",
]


def _side(n: int, slot: str, seed: int) -> tuple[Corpus, QualityReport]:
    rng = np.random.default_rng(seed)
    msgs = tuple(
        Message(
            message_id=f"{slot}{i}",
            author_id=slot,
            platform="upload",
            text=" ".join(rng.choice(WORDS, size=int(rng.integers(4, 24)))),
        )
        for i in range(n)
    )
    q = QualityReport(eligible_messages=n, total_tokens=12 * n, n_windows=1, sufficient=True)
    return Corpus(corpus_id=slot, author_slot=slot, messages=msgs, source_dataset="synthetic"), q


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", type=Path, required=True)
    ap.add_argument("--sizes", type=int, nargs="+", default=[10, 25, 100, 250])
    ap.add_argument("--repeats", type=int, default=5)
    ap.add_argument("--genre", default="irc")
    ap.add_argument("--out", type=Path, default=Path("artifacts/analyses"))
    a = ap.parse_args()
    t0 = time.perf_counter()
    pipe = LuarPipeline.from_bundle(a.profile)
    ka, qa = _side(25, "A", 1)
    kb, qb = _side(10, "B", 2)
    pipe(ka, qa, kb, qb, declared_register=a.genre)
    cold = time.perf_counter() - t0
    rows = {}
    for n in a.sizes:
        times = []
        for r in range(a.repeats):
            ca, qa = _side(n, "A", 10 + r)
            cb, qb = _side(n, "B", 100 + r)
            t = time.perf_counter()
            pipe(ca, qa, cb, qb, declared_register=a.genre)
            times.append(time.perf_counter() - t)
        rows[str(n)] = {
            "messages_per_side": n,
            "p50_s": float(np.median(times)),
            "p95_s": float(np.quantile(times, 0.95)),
            "repeats": a.repeats,
        }
        print(
            f"{n:5d} msgs/side: p50 {rows[str(n)]['p50_s']:.2f}s  p95 {rows[str(n)]['p95_s']:.2f}s"
        )
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    peak_mb = peak / (1 << 20) if platform.system() == "Darwin" else peak / 1024
    report = {
        "profile": a.profile.name,
        "genre": a.genre,
        "cold_start_s": cold,
        "by_size": rows,
        "peak_rss_mb": peak_mb,
        "machine": {
            "system": platform.system(),
            "machine": platform.machine(),
            "cpus": os.cpu_count(),
        },
        "note": "synthetic messages; CPU inference; subsampling caps sides at the validated max",
    }
    h = hashlib.sha256(json.dumps(report, sort_keys=True).encode()).hexdigest()[:8]
    dest = a.out / f"latency-{h}"
    dest.mkdir(parents=True, exist_ok=True)
    write_json(dest / "report.json", report)
    print(f"cold start {cold:.1f}s, peak RSS {peak_mb:.0f} MB -> {dest}")


if __name__ == "__main__":
    main()
