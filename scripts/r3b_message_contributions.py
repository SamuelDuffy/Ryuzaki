"""R3b: R3 rerun on the DEPLOYED profile (profile-luar-1668bbdc), plus a latency re-measure.

R3 (scripts/r3_message_contributions.py, plan docs/notes/R3-plan.md) used profile 2c424d74 by
mistake. This reruns the same analysis, same pairs, same seeds, on 1668bbdc, reusing R3's
functions unchanged. Validation EVALUATION-half pairs only; the sealed test split is not read.
No message text is written or printed.

Latency: per pair, the RoBERTa document pass and the leave-one-out head are timed separately
(the API reuses the document vectors of the scoring pass, so only the head is added to a
score), with the 1-minute load average sampled before and after every pair (the machine is
shared with other agents).

  uv run python scripts/r3b_message_contributions.py
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import pickle
import time
from pathlib import Path
from typing import Any

os.environ.setdefault("OMP_NUM_THREADS", "2")

import numpy as np
import pandas as pd
import torch
from textstyle_core.encoders import LuarEncoder
from textstyle_core.scoring import EmbeddingCosineScorer
from textstyle_core.windows import WindowConfig, build_windows
from textstyle_eval.artifacts.io import write_json
from textstyle_eval.r3_loo import LooLuar, loo_cosines
from textstyle_eval.runner.run import _build_dataset

torch.set_num_threads(2)

_spec = importlib.util.spec_from_file_location(
    "r3", Path(__file__).with_name("r3_message_contributions.py")
)
assert _spec is not None and _spec.loader is not None
r3 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(r3)

PROFILE = Path("data/models/profile-luar-1668bbdc.pkl")


def q(xs: list[float]) -> dict[str, float | int]:
    return {
        "p50": float(np.quantile(xs, 0.5)),
        "p95": float(np.quantile(xs, 0.95)),
        "max": float(np.max(xs)),
        "n": len(xs),
    }


def latency(model: LooLuar, ps: list[dict[str, Any]], cfg: WindowConfig) -> dict[str, Any]:
    """Per pair: document pass (RoBERTa, both sides) and LOO head, timed apart; load sampled."""
    t_docs, t_head, loads = [], [], []
    for p in ps:
        loads.append(os.getloadavg()[0])
        t0 = time.perf_counter()
        dk = model.doc_vectors(r3.ordered(p["ca"], cfg))
        dq = model.doc_vectors(r3.ordered(p["cb"], cfg))
        t1 = time.perf_counter()
        loo_cosines(model, dk, dq)
        t2 = time.perf_counter()
        t_docs.append(t1 - t0)
        t_head.append(t2 - t1)
    loads.append(os.getloadavg()[0])
    tot = [a + b for a, b in zip(t_docs, t_head, strict=True)]
    return {
        "document_pass_s": q(t_docs),
        "loo_head_s": q(t_head),
        "document_pass_plus_head_s": q(tot),
        "load_avg_1min": {
            "min": float(min(loads)),
            "median": float(np.median(loads)),
            "max": float(max(loads)),
            "n_samples": len(loads),
        },
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--registers", nargs="+", default=["forum", "sms"])
    ap.add_argument("--conditions", nargs="+", default=["25x10", "10x5"])
    ap.add_argument("--naive-n", type=int, default=10)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out", type=Path, default=Path("artifacts/analyses"))
    a = ap.parse_args()
    with PROFILE.open("rb") as f:
        bundle = pickle.load(f)
    params = bundle["comparator"]["params"]
    cfg = WindowConfig(
        target_tokens=int(params["window_tokens"]),
        min_window_fraction=float(params["min_window_fraction"]),
    )
    enc = LuarEncoder(device="cpu", local_files_only=True)
    model = LooLuar(enc)
    scorer = EmbeddingCosineScorer(
        enc,
        lambda c: build_windows(c.messages, corpus_id=c.corpus_id, config=cfg).windows,
        pooling="mean",
    )
    report: dict[str, Any] = {
        "profile": str(PROFILE),
        "profile_sha256": hashlib.sha256(PROFILE.read_bytes()).hexdigest(),
        "plan": "docs/notes/R3-plan.md (unchanged; R3b reruns it on the deployed profile)",
        "replaces": "artifacts/analyses/r3_message_contributions-839a6e51 (profile 2c424d74)",
        "contribution_definition": "score(full) - score(message left out of its side); log10 LR "
        "via the register's deployed calibrator at the FULL case sizes",
        "device": "cpu",
        "torch_threads": torch.get_num_threads(),
        "cpu_count": os.cpu_count(),
        "n_random_draws": r3.N_RANDOM,
        "cells": {},
    }
    rng = np.random.default_rng(a.seed)
    per_pair: list[dict[str, Any]] = []
    for reg in a.registers:
        cfg_path, run = r3.acc.REGISTERS[reg]
        adapter, built = _build_dataset(Path(cfg_path), Path("."))
        fitted = bundle["policies"][reg]["fitted"]
        thr = float(fitted.policy.support_log10_lr)
        for cond in a.conditions:
            ps = r3.pairs_for(reg, built, adapter, run, cond, a.seed)
            eq = r3.check_equivalence(model, scorer, ps[:5], cfg)
            print(reg, cond, "equivalence", eq["max_abs_diff_full_cosine"], flush=True)
            load_before = os.getloadavg()
            recs = []
            for i, p in enumerate(ps):
                nk, nq = len(p["ca"].messages), len(p["cb"].messages)
                recs.append(r3.analyse_pair(model, r3.llr_fn(fitted, nk, nq), thr, p, cfg, rng))
                if i % 50 == 0:
                    print(reg, cond, i, len(ps), flush=True)
            load_after = os.getloadavg()
            lat = latency(model, ps, cfg)
            naive = [r3.naive_latency(enc, p, cfg) for p in ps[: a.naive_n]]
            full_only = []
            for p in ps[: a.naive_n]:
                t0 = time.perf_counter()
                scorer.score(p["ca"], p["cb"])
                full_only.append(time.perf_counter() - t0)
            summ = r3.summarise(recs)
            summ["equivalence"] = eq
            summ["support_threshold_log10lr"] = thr
            summ["reference_run"] = run
            summ["calibration_population"] = fitted.policy.population
            summ["latency_split"] = lat
            summ["load_avg_during_analysis"] = {
                "before": list(load_before),
                "after": list(load_after),
            }
            summ["latency_naive_s"] = q(naive)
            summ["latency_single_score_s"] = q(full_only)
            if cond != "25x10":
                summ["ref_F_check"] = "log10_lr_full vs reference run fused score F, same pair"
            else:
                summ.pop("ref_F_max_abs_diff")  # 25x10 is not a reference-run condition
            report["cells"][f"{reg}:{cond}"] = summ
            for r in recs:
                r["cell"] = f"{reg}:{cond}"
            per_pair.extend(recs)
    h = hashlib.sha256(json.dumps(report, sort_keys=True, default=str).encode()).hexdigest()[:8]
    dest = a.out / f"r3b_message_contributions-{h}"
    dest.mkdir(parents=True, exist_ok=True)
    write_json(dest / "report.json", report)
    pd.DataFrame(per_pair).to_parquet(dest / "per_pair.parquet")
    print(dest)


if __name__ == "__main__":
    main()
