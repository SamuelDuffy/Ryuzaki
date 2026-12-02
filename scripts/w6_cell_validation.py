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

Sealed mode (W6 sealed test, ONLY after an owner-confirmed freeze): the same per-cell rows on
a SEALED_TEST run's raw LUAR predictions, each pair scored through the FROZEN profile's route
for its sizes (scoring_wiring.choose_route, as the API does) and kept only inside that
route's calibrated range. Nothing is fitted. `--allow-split val` is a pipeline dry run.

    uv run python scripts/w6_cell_validation.py --sealed-run artifacts/runs/<sealed run> \
        --profile data/models/<frozen profile>.pkl --register email_technical
-> artifacts/analyses/w6_sealed_cells-<hash8>/report.json.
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
from textstyle_eval.artifacts.compute import by_unit
from textstyle_eval.artifacts.io import write_json
from textstyle_eval.case_validation import condition_tables
from textstyle_eval.metrics import PairSet, author_grouped_bootstrap, tpr_at_fpr

N_RESAMPLES = 1000
SEED = 0
MAX_FALSE_SUPPORTS = 0.05  # predeclared: point estimate, every cell, both negative sets
NEG_SETS = ("all", "negative_same_topic")
# Predeclared W6 size cells (known x questioned; docs/notes/W6.md). Every cell must be present
# for BOTH negative sets with enough pairs, or the verdict is not a pass (audit 2026-12-01:
# all() over zero generated rows passed).
EXPECTED_CELLS = ((10, 5), (10, 10), (25, 5), (25, 25))
MIN_PAIRS = 20  # per side (same-author, different-author) per row: min_slice_pos/neg of the recipe


def expected_cells(min_questioned: int = 5) -> tuple[tuple[int, int], ...]:
    """The predeclared cells a route can serve: a route that requires >= ``min_questioned``
    questioned messages answers INCONCLUSIVE below it, so those cells are out of its scope
    (W6 second route, predeclared 2026-12-02: >= 10 questioned -> 10x10 and 25x25)."""
    return tuple((k, q) for k, q in EXPECTED_CELLS if q >= min_questioned)


def verdict(rows: list[dict[str, Any]], min_questioned: int = 5) -> dict[str, Any]:
    """PASS only if every predeclared (cell, negative set) row the route can serve exists, has
    >= MIN_PAIRS pairs on each side and meets the rule. Missing or thin evidence ->
    UNAVAILABLE, never a pass. No servable cell at all -> UNAVAILABLE."""
    cells = expected_cells(min_questioned)
    by = {(r["known"], r["questioned"], r["negatives"]): r for r in rows}
    missing = [f"{k}x{q}|{neg}" for k, q in cells for neg in NEG_SETS if (k, q, neg) not in by]
    if not cells:
        missing = ["no predeclared cell has >= min_questioned questioned messages"]
    expected = [by[(k, q, n)] for k, q in cells for n in NEG_SETS if (k, q, n) in by]
    thin = [
        f"{r['known']}x{r['questioned']}|{r['negatives']}"
        for r in expected
        if r["status"] == "unavailable"
    ]
    failed = [
        f"{r['known']}x{r['questioned']}|{r['negatives']}"
        for r in expected
        if r["status"] == "fail"
    ]
    status = "fail" if failed else "unavailable" if (missing or thin) else "pass"
    return {
        "status": status,
        "passes": status == "pass",
        "expected_cells": [f"{k}x{q}" for k, q in cells],
        "min_questioned_messages": min_questioned,
        "min_pairs_per_side": MIN_PAIRS,
        "missing": missing,
        "insufficient": thin,
        "failed": failed,
    }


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
    df = by_unit(df)  # count and resample people (split units), not addresses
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
            rule = fs["value"] is not None and fs["value"] <= MAX_FALSE_SUPPORTS
            enough = (
                t["same_author"]["n_pairs"] >= MIN_PAIRS
                and t["different_author"]["n_pairs"] >= MIN_PAIRS
            )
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
                    "passes_false_supports_rule": rule,
                    "status": ("pass" if rule else "fail") if enough else "unavailable",
                }
            )
    return rows


def sealed_cells(
    pred: pd.DataFrame, pol: dict[str, Any], label: str
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Per-cell rows for raw predictions scored through the profile route the API takes."""
    df = by_unit(pred[(pred.comparator == "E2") & pred.raw_score.notna()]).copy()
    k = df.messages_per_side.astype(int)
    q = df.questioned_size.fillna(df.messages_per_side).astype(int)
    routes = [choose_route(pol, int(a), int(b)) for a, b in zip(k, q, strict=True)]
    if any(r["band"] is not None for r in routes):
        raise SystemExit("sealed mode expects a route without size bands")
    policy = pol["fitted"].policy
    (kmin, kmax), (_, qmax) = pol["size_range"]["known"], pol["size_range"]["questioned"]
    keep = (q >= policy.min_questioned_messages) & (k >= kmin) & (k <= kmax) & (q <= qmax)
    g = df[keep.to_numpy()].copy()
    g["score"] = [
        pol["fitted"].log10_lr({"E2": float(s)}, int(a), int(b))
        for s, a, b in zip(
            g.raw_score,
            g.messages_per_side,
            g.questioned_size.fillna(g.messages_per_side),
            strict=True,
        )
    ]
    rows = cell_rows(
        g,
        support=policy.support_log10_lr,
        inconsistent=policy.inconsistent_log10_lr,
        min_questioned=int(policy.min_questioned_messages),
        label=label,
    )
    info = {
        "calibration_population": policy.population,
        "thresholds": {
            "support_log10_lr": policy.support_log10_lr,
            "inconsistent_log10_lr": policy.inconsistent_log10_lr,
        },
        "min_questioned_messages": int(policy.min_questioned_messages),
        "n_pairs_scored": len(g),
        "n_pairs_outside_route": int((~keep).sum()),
        "n_authors": len(set(g.author_a) | set(g.author_b)),
    }
    return rows, info


def _sealed_main(args: argparse.Namespace) -> None:
    manifest = json.loads((args.sealed_run / "manifest.json").read_text())
    pred = pd.read_parquet(args.sealed_run / "predictions.parquet")
    if set(pred.split) != {args.allow_split}:
        raise SystemExit(f"run has split(s) {sorted(set(pred.split))}; --allow-split?")
    if args.allow_split == "test" and manifest.get("run_category") != "SEALED_TEST":
        raise SystemExit("test predictions outside a SEALED_TEST run")
    with args.profile.open("rb") as f:
        pol = pickle.load(f)["policies"][args.register]  # our own frozen artifact
    rows, info = sealed_cells(pred, pol, f"{args.profile.stem}:{args.register}")
    report: dict[str, Any] = {
        "run": args.sealed_run.name,
        "split": args.allow_split,
        "profile": args.profile.name,
        "register": args.register,
        **info,
        "rule": f"false SUPPORTS <= {MAX_FALSE_SUPPORTS} (point estimate) in every cell, "
        "all negatives and same-project negatives; every predeclared cell required with "
        f">= {MIN_PAIRS} pairs per side (else unavailable)",
        "bootstrap": {"method": "author-grouped vertex", "B": N_RESAMPLES, "seed": SEED},
        "cells": rows,
    }
    report["verdict"] = verdict(rows, info["min_questioned_messages"])
    report["passes"] = report["verdict"]["passes"]
    h = hashlib.sha256(json.dumps(report, sort_keys=True, default=str).encode()).hexdigest()[:8]
    dest = args.out / f"w6_sealed_cells-{h}"
    dest.mkdir(parents=True, exist_ok=True)
    write_json(dest / "report.json", report)
    print(dest)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fusion-run", type=Path)
    ap.add_argument("--val-run", type=Path)
    ap.add_argument("--profile", type=Path)
    ap.add_argument("--compare-register", default="email")
    ap.add_argument("--sealed-run", type=Path)
    ap.add_argument("--register", default="email_technical")
    ap.add_argument("--allow-split", default="test", choices=["test", "val"])
    ap.add_argument("--out", type=Path, default=Path("artifacts/analyses"))
    args = ap.parse_args()
    if args.sealed_run is not None:
        if args.profile is None:
            raise SystemExit("--sealed-run needs --profile (the frozen profile)")
        _sealed_main(args)
        return
    if args.fusion_run is None or args.val_run is None:
        raise SystemExit("--fusion-run and --val-run are required (or use --sealed-run)")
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
        "n_authors_evaluation_half": len(set(by_unit(ev).author_a) | set(by_unit(ev).author_b)),
        "rule": f"false SUPPORTS <= {MAX_FALSE_SUPPORTS} (point estimate) in every cell, "
        "all negatives and same-project negatives; every predeclared cell required with "
        f">= {MIN_PAIRS} pairs per side (else unavailable)",
        "bootstrap": {"method": "author-grouped vertex", "B": N_RESAMPLES, "seed": SEED},
        "cells": cell_rows(
            ev,
            support=th["support_log10_lr"],
            inconsistent=th["inconsistent_log10_lr"],
            min_questioned=min_q,
            label=args.fusion_run.name,
        ),
    }
    report["verdict"] = verdict(report["cells"], min_q)
    report["passes"] = report["verdict"]["passes"]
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
