"""R6 step 2: LambdaG vs LUAR vs their logistic fusion on the SAME validation pairs, per
(known x questioned) cell. Plan: docs/notes/R6-plan.md.

    uv run python scripts/r6_lambdag_analyze.py artifacts/analyses/r6_lambdag-asf-<h> [...]

Per population and cell: every fit (Platt calibration of LUAR, of LambdaG, logistic fusion of
the two + Platt) uses the CALIBRATION author half only; every number is computed on the
EVALUATION half (fusion_run's salted author halves). Authors are split units (people).
Negative sets: "all" and "same_topic" (only where the dataset has that stratum).
Metrics: ROC-AUC, TPR at FPR <= 5% (oracle threshold on the slice; primary), Cllr, Cllr_min,
author-grouped bootstrap CIs; paired author-grouped bootstrap fused - LUAR (TPR5, Cllr).
Output: artifacts/analyses/r6_compare-<hash8>/{report.json, checksums.sha256}. No text.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any, cast

import numpy as np
import pandas as pd
from textstyle_core.calibration import ScoreCalibrator, cllr, cllr_min
from textstyle_core.fusion import LogisticFusion
from textstyle_core.schemas import MetricRecord
from textstyle_eval.artifacts.compute import by_unit
from textstyle_eval.artifacts.io import sha256_file, write_checksums, write_json
from textstyle_eval.metrics import (
    PairSet,
    author_grouped_bootstrap,
    paired_bootstrap,
    roc_auc,
    tpr_at_fpr,
)
from textstyle_eval.metrics._pairs import make_record

N_RES = 1000
SEED = 0
SYSTEMS = ("luar", "lambdag", "fused")
PRIMARY_CELL = {"asf": (25, 5, "same_topic"), "ubuntu": (25, 10, "all")}
AUC_EXPLAIN = 0.75


def cllr_metric(p: PairSet) -> MetricRecord:
    n_pos, n_neg = int(p.labels.sum()), int((~p.labels).sum())
    problems = [] if n_pos >= 2 and n_neg >= 2 else ["fewer than 2 pairs per class"]
    return make_record(
        p,
        metric_id="cllr",
        human_title="Cllr (bits)",
        direction="lower_is_better",
        defined_at="r6_lambdag_analyze.cllr_metric",
        value=None if problems else cllr(p.scores, p.labels.astype(int)),
        problems=problems,
    )


def tpr5(p: PairSet) -> MetricRecord:
    return tpr_at_fpr(p, 0.05)


def _ps(df: pd.DataFrame, col: str, sem: str, name: str) -> PairSet:
    return PairSet.from_arrays(
        df[col].to_numpy(float),
        df["label"].to_numpy(int),
        df["author_a"].to_numpy(str),
        df["author_b"].to_numpy(str),
        score_semantics=sem,
        slice=name,
        pair_ids=df["pair_id"].to_numpy(str),
    )


def _ci(rec: MetricRecord) -> dict[str, Any]:
    return {
        "value": rec.value,
        "ci_lower": rec.ci_lower,
        "ci_upper": rec.ci_upper,
        "status": rec.result_status,
    }


def _fit_cell(cal: pd.DataFrame, ev: pd.DataFrame, pop: str) -> pd.DataFrame:
    """Fit on the calibration half, return the eval half with three log10-LR columns."""
    ev = ev.copy()
    y = cal["label"].to_numpy(int)
    n_auth = len(set(cal.author_a) | set(cal.author_b))
    popname = f"{pop} val calibration-half authors (n={n_auth}), per cell"
    for col, src in (("luar", "luar_raw"), ("lambdag", "lambdag_raw")):
        c = ScoreCalibrator("platt", population=popname).fit(cal[src].to_numpy(float), y)
        ev[col] = c.log10_lr(ev[src].to_numpy(float))
    feats = ["luar_raw", "lambdag_raw"]
    fus = LogisticFusion(tuple(feats)).fit(cal[feats].to_numpy(float), y)
    c = ScoreCalibrator("platt", population=popname).fit(fus.score(cal[feats].to_numpy(float)), y)
    ev["fused"] = c.log10_lr(fus.score(ev[feats].to_numpy(float)))
    ev.attrs["fusion_coefficients"] = fus.coefficients()
    return ev


def analyze(score_dir: Path) -> dict[str, Any]:
    meta = json.loads((score_dir / "meta.json").read_text())
    pop = meta["spec"]["population"]
    val_run = Path("artifacts/runs") / meta["spec"]["val_run"]
    lg = pd.read_parquet(score_dir / "scores.parquet")
    luar = pd.read_parquet(val_run / "predictions.parquet")
    luar = by_unit(luar[luar.comparator == "E2"])
    df = luar.merge(lg, on="pair_id", how="inner", validate="one_to_one")
    if len(df) != len(lg):
        raise SystemExit("pairs missing in LUAR run")
    df = df.rename(columns={"score": "luar_raw", "lambdag": "lambdag_raw"})
    df = df[np.isfinite(df.lambdag_raw) & np.isfinite(df.luar_raw)]
    df["q"] = df.questioned_size.fillna(df.messages_per_side).astype(int)
    df["k"] = df.messages_per_side.astype(int)
    has_topic = (df.stratum == "negative_same_topic").any()
    cells = []
    for (k, q), g in sorted(df.groupby(["k", "q"])):
        cal, ev = g[g.half == 0], g[g.half == 1]
        ev = _fit_cell(cal, ev, pop)
        negsets = {"all": ev}
        if has_topic:
            negsets["same_topic"] = ev[(ev.label == 1) | (ev.stratum == "negative_same_topic")]
        row: dict[str, Any] = {
            "known": int(k),
            "questioned": int(q),
            "calibration_half": {
                "n_pairs": len(cal),
                "n_authors": len(set(cal.author_a) | set(cal.author_b)),
                "n_same": int(cal.label.sum()),
            },
            "fusion_coefficients_standardized": ev.attrs["fusion_coefficients"],
            "median_questioned_tokens_posnoise": float(g.questioned_tokens.median()),
            "spearman_luar_lambdag_eval": float(
                cast(float, ev[["luar_raw", "lambdag_raw"]].rank().corr().iloc[0, 1])
            ),
            "negatives": {},
        }
        for name, sub in negsets.items():
            ent: dict[str, Any] = {
                "n_pairs": len(sub),
                "n_same_pairs": int(sub.label.sum()),
                "n_authors": len(set(sub.author_a) | set(sub.author_b)),
                "n_same_authors": len(set(sub[sub.label == 1].author_a)),
                "n_diff_authors": len(
                    set(sub[sub.label == 0].author_a) | set(sub[sub.label == 0].author_b)
                ),
            }
            for s in SYSTEMS:
                p = _ps(sub, s, "calibrated_log10_likelihood_ratio", f"{pop}:{k}x{q}:{name}")
                ent[s] = {
                    "roc_auc": _ci(
                        author_grouped_bootstrap(p, roc_auc, n_resamples=N_RES, seed=SEED)
                    ),
                    "tpr_at_fpr_0_05": _ci(
                        author_grouped_bootstrap(p, tpr5, n_resamples=N_RES, seed=SEED)
                    ),
                    "cllr": _ci(
                        author_grouped_bootstrap(p, cllr_metric, n_resamples=N_RES, seed=SEED)
                    ),
                    "cllr_min": cllr_min(p.scores, p.labels.astype(int)),
                }
            # sqrt-normalised lambdaG, discrimination only (secondary, no decision)
            p2 = _ps(sub, "lambdag_sqrt", "uncalibrated lambdaG/sqrt(tokens)", name)
            ent["lambdag_sqrt_roc_auc"] = roc_auc(p2).value
            pf = _ps(sub, "fused", "calibrated_log10_likelihood_ratio", name)
            pl = _ps(sub, "luar", "calibrated_log10_likelihood_ratio", name)
            ent["fused_minus_luar"] = {
                "tpr_at_fpr_0_05": _ci(
                    paired_bootstrap(pf, pl, tpr5, n_resamples=N_RES, seed=SEED)
                ),
                "cllr": _ci(paired_bootstrap(pf, pl, cllr_metric, n_resamples=N_RES, seed=SEED)),
            }
            row["negatives"][name] = ent
            auc = {s: ent[s]["roc_auc"]["value"] for s in SYSTEMS}
            tpr = {s: ent[s]["tpr_at_fpr_0_05"]["value"] for s in SYSTEMS}
            print(f"{pop} {k}x{q} {name}: AUC {auc} TPR5 {tpr}", flush=True)
        cells.append(row)
    return {
        "population": pop,
        "score_dir": score_dir.name,
        "scores_sha256": sha256_file(score_dir / "scores.parquet"),
        "luar_val_run": val_run.name,
        "luar_predictions_sha256": sha256_file(val_run / "predictions.parquet"),
        "same_topic_negatives_available": bool(has_topic),
        "cells": cells,
    }


def decide(pops: list[dict[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {"primary_cells": {}, "rule": None}
    fuse_ok, any_worse = True, False
    for r in pops:
        k, q, neg = PRIMARY_CELL[r["population"]]
        for c in r["cells"]:
            for ent in c["negatives"].values():
                d = ent["fused_minus_luar"]["tpr_at_fpr_0_05"]
                if d["ci_upper"] is not None and d["ci_upper"] < 0:
                    any_worse = True
            if (c["known"], c["questioned"]) == (k, q):
                ent = c["negatives"][neg]
                d = ent["fused_minus_luar"]["tpr_at_fpr_0_05"]
                beats = d["ci_lower"] is not None and d["ci_lower"] > 0
                fuse_ok &= beats
                auc = ent["lambdag"]["roc_auc"]["value"]
                out["primary_cells"][r["population"]] = {
                    "cell": f"{k}x{q}",
                    "negatives": neg,
                    "fused_minus_luar_tpr5": d,
                    "fusion_beats_luar_beyond_ci": beats,
                    "lambdag_auc": auc,
                    "explanation_view_recommended": auc is not None and auc >= AUC_EXPLAIN,
                }
    out["any_cell_fused_worse_beyond_ci"] = any_worse
    out["add_as_fused_second_system"] = bool(fuse_ok and not any_worse and len(pops) == 2)
    out["rule"] = (
        "add only if fused-LUAR TPR5 paired CI lower > 0 in both primary cells and no cell "
        f"CI upper < 0; explanation view if LambdaG AUC >= {AUC_EXPLAIN} in a primary cell"
    )
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("score_dirs", type=Path, nargs="+")
    ap.add_argument("--artifacts", type=Path, default=Path("artifacts"))
    args = ap.parse_args()
    pops = [analyze(d) for d in args.score_dirs]
    report = {"populations": pops, "decision": decide(pops), "n_resamples": N_RES, "seed": SEED}
    h = hashlib.sha256("".join(p["scores_sha256"] for p in pops).encode()).hexdigest()[:8]
    out = args.artifacts / "analyses" / f"r6_compare-{h}"
    out.mkdir(parents=True, exist_ok=True)
    write_json(out / "report.json", report)
    write_checksums(out)
    print(json.dumps(report["decision"], indent=1))
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
