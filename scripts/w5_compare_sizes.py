"""W5 primary comparison (predeclared in docs/notes/W5.md): TPR at FPR <= 5% of the calibrated
LR in condition A (e.g. 100 known x 10 questioned) minus condition B (25 x 10), same population.

    uv run python scripts/w5_compare_sizes.py --run <run_dir> --profile <pkl> --register irc \
        --a 100x10 --b 25x10 [--negatives negative_length_matched]

The two conditions hold different pairs drawn from the same authors, so a pair-aligned paired
bootstrap does not apply. Instead authors are resampled JOINTLY (vertex bootstrap: one draw of
author multiplicities, applied to both conditions' pairs), and both TPRs are recomputed on
every draw; the CI is the percentile interval of the difference. LRs come from the profile's
deployed mapping (FittedPolicy.log10_lr), exactly as the API computes them.
Counts and metrics only -> artifacts/analyses/w5_compare-<register>-<split>-<hash8>/report.json.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import pickle
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from textstyle_api.scoring_wiring import choose_route
from textstyle_eval.artifacts.io import write_json
from textstyle_eval.metrics import PairSet, tpr_at_fpr

N_RESAMPLES = 2000
SEED = 0


def _cond(df: pd.DataFrame, spec: str) -> pd.DataFrame:
    k, q = (int(x) for x in spec.split("x"))
    return df[(df.k == k) & (df.q == q)].reset_index(drop=True)


def _tpr(d: pd.DataFrame, idx: np.ndarray | None = None) -> float | None:
    x = d if idx is None else d.iloc[idx]
    p = PairSet.from_arrays(
        x.llr.to_numpy(),
        x.label.to_numpy(),
        x.author_a.to_numpy(),
        x.author_b.to_numpy(),
        score_semantics="calibrated_log10_likelihood_ratio",
        slice="w5",
    )
    r = tpr_at_fpr(p, 0.05)
    return r.value


def _weights(d: pd.DataFrame, mult: dict[str, int]) -> np.ndarray:
    a = d.author_a.map(mult).fillna(0).to_numpy(dtype=int)
    b = d.author_b.map(mult).fillna(0).to_numpy(dtype=int)
    return np.where(d.author_a.to_numpy() == d.author_b.to_numpy(), a, a * b)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", type=Path, required=True)
    ap.add_argument("--profile", type=Path, required=True)
    ap.add_argument("--register", required=True)
    ap.add_argument("--a", required=True, help="condition A, e.g. 100x10")
    ap.add_argument("--b", required=True, help="condition B, e.g. 25x10")
    ap.add_argument("--negatives", default="negative_length_matched")
    ap.add_argument("--out", type=Path, default=Path("artifacts/analyses"))
    args = ap.parse_args()
    manifest = json.loads((args.run / "manifest.json").read_text())
    pred = pd.read_parquet(args.run / "predictions.parquet")
    split = str(pred.split.iloc[0])
    if split == "test" and manifest.get("run_category") != "SEALED_TEST":
        raise SystemExit("test predictions outside a SEALED_TEST run")
    with args.profile.open("rb") as f:
        pol = pickle.load(f)["policies"][args.register]
    d = pred[(pred.comparator == "E2") & pred.raw_score.notna()].copy()
    d["k"] = d.messages_per_side.astype(int)
    d["q"] = d.questioned_size.fillna(d.messages_per_side).astype(int)
    d = d[(d.label == 1) | (d.stratum == args.negatives)]
    # each condition's LR from the route the API takes for it (a W5 size band or the default)
    d["llr"] = [
        choose_route(pol, int(k), int(q))["fitted"].log10_lr({"E2": float(s)}, int(k), int(q))
        for s, k, q in zip(d.raw_score, d.k, d.q, strict=True)
    ]
    da, db = _cond(d, args.a), _cond(d, args.b)
    if da.empty or db.empty:
        raise SystemExit(f"no pairs for {args.a if da.empty else args.b}")
    authors = sorted(set(da.author_a) | set(da.author_b) | set(db.author_a) | set(db.author_b))
    rng = np.random.default_rng(SEED)
    diffs = []
    for _ in range(N_RESAMPLES):
        counts = np.bincount(rng.integers(0, len(authors), len(authors)), minlength=len(authors))
        mult = dict(zip(authors, counts.tolist(), strict=True))
        ia = np.repeat(np.arange(len(da)), _weights(da, mult))
        ib = np.repeat(np.arange(len(db)), _weights(db, mult))
        if ia.size == 0 or ib.size == 0:
            continue
        ta, tb = _tpr(da, ia), _tpr(db, ib)
        if ta is not None and tb is not None:
            diffs.append(ta - tb)
    ta, tb = _tpr(da), _tpr(db)
    lo, hi = np.quantile(diffs, [0.025, 0.975]).tolist() if diffs else [None, None]
    report: dict[str, Any] = {
        "register": args.register,
        "run": args.run.name,
        "run_category": manifest.get("run_category"),
        "split": split,
        "profile": args.profile.name,
        "negatives": args.negatives,
        "metric": "TPR at FPR <= 5% of calibrated log10 LR",
        "condition_a": {"spec": args.a, "tpr": ta, "n_pairs": len(da)},
        "condition_b": {"spec": args.b, "tpr": tb, "n_pairs": len(db)},
        "n_authors": len(authors),
        "difference_a_minus_b": None if ta is None or tb is None else ta - tb,
        "ci95": [lo, hi],
        "bootstrap": {
            "method": "joint author vertex bootstrap",
            "B": N_RESAMPLES,
            "valid": len(diffs),
            "seed": SEED,
        },
        "beyond_ci": lo is not None and lo > 0,
    }
    h = hashlib.sha256(json.dumps(report, sort_keys=True, default=str).encode()).hexdigest()[:8]
    dest = args.out / f"w5_compare-{args.register}-{split}-{h}"
    dest.mkdir(parents=True, exist_ok=True)
    write_json(dest / "report.json", report)
    print(dest)
    print(
        json.dumps(
            {
                k: report[k]
                for k in (
                    "condition_a",
                    "condition_b",
                    "difference_a_minus_b",
                    "ci95",
                    "beyond_ci",
                    "n_authors",
                )
            },
            indent=1,
        )
    )


if __name__ == "__main__":
    main()
