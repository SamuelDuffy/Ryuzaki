"""W6 step 4 (predeclared in docs/notes/W6.md): per size cell on the fusion run's EVALUATION
half, false SUPPORTS against all negatives and against same-topic (same-project) negatives,
true SUPPORTS and TPR at FPR <= 5%, with author counts and author-grouped bootstrap CIs.

    uv run python scripts/w6_cell_validation.py \
        --fusion-run artifacts/runs/<w6 fusion run> --val-run artifacts/runs/<w6 val run> \
        --profile data/models/<deployed profile>.pkl --compare-register email

Decision rates reuse textstyle_eval.case_validation.condition_tables (the same tables the
deployed profile carries). The optional comparison applies the deployed register's calibration
(e.g. Enron business email) to the SAME evaluation-half pairs' raw LUAR scores, through the
route the API takes, to answer the plan's question: do the two populations give the same LRs?
Validation data only; refuses test predictions. Counts and metrics only ->
artifacts/analyses/w6_cells-<hash8>/report.json.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import pickle
from pathlib import Path
from typing import Any, cast

import numpy as np
import pandas as pd
from textstyle_api.scoring_wiring import choose_route
from textstyle_eval.artifacts.io import write_json
from textstyle_eval.case_validation import condition_tables
from textstyle_eval.metrics import PairSet, author_grouped_bootstrap, tpr_at_fpr

N_RESAMPLES = 1000
SEED = 0
MAX_FALSE_SUPPORTS = 0.05  # predeclared: point estimate, every cell, both negative sets
NEG_SETS = ("all", "negative_same_topic")


def _tpr_at_fpr(g: pd.DataFrame) -> dict[str, Any]:
    p = PairSet.from_arrays(
        g.score.to_numpy(),
        g.label.to_numpy(),
        g.author_a.to_numpy(),
        g.author_b.to_numpy(),
        score_semantics="calibrated_log10_likelihood_ratio",
        slice="w6_cell",
    )
    rec = author_grouped_bootstrap(
        p, lambda x: tpr_at_fpr(x, 0.05), n_resamples=N_RESAMPLES, seed=SEED
    )
    return {"value": rec.value, "ci_lower": rec.ci_lower, "ci_upper": rec.ci_upper}


def cell_rows(
    df: pd.DataFrame, *, support: float, inconsistent: float, min_questioned: int, label: str
) -> list[dict[str, Any]]:
    """One row per (known, questioned) cell and negative set. ``df`` holds the evaluation half
    with ``score`` = calibrated log10 LR, ``label``, ``stratum``, authors and sizes."""
    rows: list[dict[str, Any]] = []
    for neg in NEG_SETS:
        sub = df if neg == "all" else df[(df.label == 1) | (df.stratum == neg)]
        tables = condition_tables(
            sub,
            support_log10_lr=support,
            inconsistent_log10_lr=inconsistent,
            min_questioned_messages=min_questioned,
            register="w6",
            population=label,
            run_id=label,
        )
        q_all = sub.questioned_size.fillna(sub.messages_per_side).astype(int)
        for t in tables:
            k, q = t["condition_known_messages"], t["condition_questioned_messages"]
            g = sub[(sub.messages_per_side.astype(int) == k) & (q_all == q)]
            fs = t["different_author"]["supports"]
            rows.append(
                {
                    "known": k,
                    "questioned": q,
                    "negatives": neg,
                    "n_authors": len(set(g.author_a) | set(g.author_b)),
                    "same_author": {
                        "n_pairs": t["same_author"]["n_pairs"],
                        "n_authors": t["same_author"]["n_authors"],
                        "true_supports": t["same_author"]["supports"],
                        "false_inconsistent": t["same_author"]["inconsistent"],
                    },
                    "different_author": {
                        "n_pairs": t["different_author"]["n_pairs"],
                        "n_authors": t["different_author"]["n_authors"],
                        "false_supports": fs,
                    },
                    "tpr_at_fpr_0_05": _tpr_at_fpr(g),
                    "cllr": t["cllr"],
                    "passes_false_supports_rule": fs["value"] is not None
                    and fs["value"] <= MAX_FALSE_SUPPORTS,
                }
            )
    return rows


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fusion-run", type=Path, required=True)
    ap.add_argument("--val-run", type=Path, required=True)
    ap.add_argument("--profile", type=Path)
    ap.add_argument("--compare-register", default="email")
    ap.add_argument("--out", type=Path, default=Path("artifacts/analyses"))
    args = ap.parse_args()
    fusion = json.loads((args.fusion_run / "fusion.json").read_text())
    ev = pd.read_parquet(args.fusion_run / "predictions.parquet")
    if set(ev.split) != {"val"}:
        raise SystemExit("fusion predictions must be the validation evaluation half only")
    th = fusion["thresholds"]
    min_q = int(fusion["spec"]["min_questioned"])
    report: dict[str, Any] = {
        "fusion_run": args.fusion_run.name,
        "val_run": args.val_run.name,
        "half": "validation evaluation half (authors disjoint from the calibration half)",
        "calibration_population": fusion["calibration"]["population"],
        "thresholds": {
            "support_log10_lr": th["support_log10_lr"],
            "inconsistent_log10_lr": th["inconsistent_log10_lr"],
        },
        "n_authors_evaluation_half": len(set(ev.author_a) | set(ev.author_b)),
        "rule": f"false SUPPORTS <= {MAX_FALSE_SUPPORTS} (point estimate) in every cell, "
        "all negatives and same-project negatives",
        "bootstrap": {"method": "author-grouped vertex", "B": N_RESAMPLES, "seed": SEED},
        "cells": cell_rows(
            ev,
            support=th["support_log10_lr"],
            inconsistent=th["inconsistent_log10_lr"],
            min_questioned=min_q,
            label=args.fusion_run.name,
        ),
    }
    report["passes"] = all(r["passes_false_supports_rule"] for r in report["cells"])
    if args.profile is not None:
        report["comparison"] = _compare(ev, args.val_run, args.profile, args.compare_register)
    h = hashlib.sha256(json.dumps(report, sort_keys=True, default=str).encode()).hexdigest()[:8]
    dest = args.out / f"w6_cells-{h}"
    dest.mkdir(parents=True, exist_ok=True)
    write_json(dest / "report.json", report)
    print(dest)


def _compare(ev: pd.DataFrame, val_run: Path, profile: Path, register: str) -> dict[str, Any]:
    """The deployed register's calibration applied to the same evaluation-half pairs."""
    raw = pd.read_parquet(val_run / "predictions.parquet")
    raw = raw[(raw.comparator == "E2") & raw.raw_score.notna()][["pair_id", "raw_score"]]
    d = ev.merge(raw, on="pair_id", how="inner", suffixes=("", "_e2"), validate="one_to_one")
    if len(d) != len(ev):
        raise SystemExit("evaluation-half pairs missing from the val run")
    with profile.open("rb") as f:
        pol = pickle.load(f)["policies"][register]
    k = d.messages_per_side.astype(int)
    q = d.questioned_size.fillna(d.messages_per_side).astype(int)
    routes = [choose_route(pol, int(a), int(b)) for a, b in zip(k, q, strict=True)]
    other = d.assign(
        score=[
            r["fitted"].log10_lr({"E2": float(s)}, int(a), int(b))
            for r, s, a, b in zip(routes, d.raw_score_e2, k, q, strict=True)
        ]
    )
    fitted = pol["fitted"].policy
    diff = d.score.to_numpy() - other.score.to_numpy()
    by_cell = []
    for key, idx in d.groupby([k, q]).groups.items():
        kk, qq = cast(tuple[int, int], key)
        dd = diff[d.index.get_indexer(idx)]
        by_cell.append(
            {
                "known": int(kk),
                "questioned": int(qq),
                "n_pairs": len(dd),
                "median_w6_minus_deployed_log10_lr": float(np.median(dd)),
                "median_abs_difference": float(np.median(np.abs(dd))),
            }
        )
    return {
        "profile": profile.name,
        "register": register,
        "population": (pol.get("case_validation") or [{}])[0].get("calibration_population"),
        "thresholds": {
            "support_log10_lr": fitted.support_log10_lr,
            "inconsistent_log10_lr": fitted.inconsistent_log10_lr,
        },
        "log10_lr_difference_by_cell": by_cell,
        "cells": cell_rows(
            other,
            support=fitted.support_log10_lr,
            inconsistent=fitted.inconsistent_log10_lr,
            min_questioned=int(fitted.min_questioned_messages),
            label=f"{profile.name}:{register}",
        ),
    }


if __name__ == "__main__":
    main()
