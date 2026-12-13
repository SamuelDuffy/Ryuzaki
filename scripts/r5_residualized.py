"""R5 stage 2: Residualized Similarity (arXiv 2510.05362) with the 41-feature registry.

Input: the features.npz written by scripts/r5_build_features.py (train + val pairs only).
- s_I (interpretable, in [-1, 1]):
    I_lr  = tanh(logit/2) of a logistic regression on per-statistic standardized |diff|
            (trained on TRAIN pairs; cross-fitted by author half for the residual target);
    I_cos = cosine of train-median/robust-scale z-scored registry statistics (paper's form).
- residual r: predicts y - s_I (y = +1 same author, -1 different) from LUAR pair features
  [e_a*e_b, |e_a-e_b|, cos, s_I]; MLPRegressor (predeclared) or Ridge (sensitivity); TRAIN only.
- s = s_I + r. Evaluated on VAL authors at the deployed gate (questioned >= 5), positives vs
  same-topic negatives; paired author-grouped bootstrap vs LUAR cosine.
Writes artifacts/analyses/r5_residualized/<name>/{results.json, scores.parquet, checksums}.
No message text is read or written here.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Any

os.environ.setdefault("OMP_NUM_THREADS", "2")

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression, Ridge  # type: ignore[import-untyped]
from sklearn.neural_network import MLPRegressor  # type: ignore[import-untyped]
from sklearn.preprocessing import StandardScaler  # type: ignore[import-untyped]
from textstyle_core.schemas.provenance import MetricRecord
from textstyle_eval.artifacts.io import sha256_file, write_checksums, write_json
from textstyle_eval.metrics import PairSet, paired_bootstrap, tpr_at_fpr
from textstyle_eval.metrics.bootstrap import author_grouped_bootstrap as bootstrap_ci
from textstyle_eval.metrics.ranking import roc_auc

CAP = 10.0
N_BOOT = 1000


def robust_scale(col: np.ndarray) -> float | None:  # mirrors features.distance._robust_scale
    xs = col[np.isfinite(col)]
    if xs.size < 2:
        return None
    q75, q25 = np.quantile(xs, [0.75, 0.25])
    s = float(q75 - q25) / 1.349
    if s < 1e-9:
        s = float(np.std(xs, ddof=1))
    return s if np.isfinite(s) and s >= 1e-9 else None


def author_half(h: np.ndarray) -> np.ndarray:
    return np.array([int(hashlib.sha256(("r5" + x).encode()).hexdigest(), 16) % 2 for x in h])


def lr_fit(x: np.ndarray, y: np.ndarray) -> LogisticRegression:
    return LogisticRegression(C=1.0, max_iter=5000, class_weight="balanced").fit(x, y)


def to_unit(logit: np.ndarray) -> np.ndarray:
    return np.tanh(logit / 2.0)


def threshold_at_fpr(score: np.ndarray, label: np.ndarray, max_fpr: float) -> float:
    neg = np.sort(score[label == 0])
    cands = np.unique(score)[::-1]  # descending
    best = np.inf
    for t in cands:
        if np.mean(neg >= t) <= max_fpr:
            best = t
        else:
            break
    return float(best)


def pairset(df: pd.DataFrame, col: str, name: str) -> PairSet:
    return PairSet.from_arrays(
        df[col].to_numpy(float),
        df["label"].to_numpy(int),
        df["author_a"].to_numpy(str),
        df["author_b"].to_numpy(str),
        score_semantics="uncalibrated_similarity",
        slice=name,
        pair_ids=df["pair_id"].to_numpy(str),
    )


def rec(r: MetricRecord) -> dict[str, Any]:
    d = r.model_dump(mode="json")
    keep = (
        "metric_id",
        "value",
        "ci_lower",
        "ci_upper",
        "result_status",
        "n_pairs",
        "n_authors",
        "numerator",
        "denominator",
        "warnings",
        "estimation_method",
    )
    return {k: v for k, v in d.items() if k in keep}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("features", type=Path)
    ap.add_argument("--name", required=True)
    ap.add_argument("--luar-check-run", type=Path, default=None)
    ap.add_argument("--artifacts", type=Path, default=Path("artifacts"))
    args = ap.parse_args()
    out = args.artifacts / "analyses" / "r5_residualized" / args.name
    out.mkdir(parents=True, exist_ok=False)

    z = np.load(args.features / "features.npz")
    meta = json.loads((args.features / "features_meta.json").read_text())
    stats = z["stats"].tolist()
    split = z["split"]
    assert set(np.unique(split)) <= {"train", "val"}, "test pairs present"
    label = z["label"].astype(int)
    y = np.where(label == 1, 1.0, -1.0)
    aa, ab = z["author_a"], z["author_b"]

    # train-only standardisation of registry statistics
    ta = z["train_author_aggs"]
    keep, scales, locs = [], [], []
    for j in range(len(stats)):
        s = robust_scale(ta[:, j])
        if s is not None:
            keep.append(j)
            scales.append(s)
            locs.append(float(np.nanmedian(ta[:, j])))
    keep_a = np.array(keep)
    sc, lo = np.array(scales), np.array(locs)
    fa, fb = z["agg_a"][:, keep_a], z["agg_b"][:, keep_a]
    diffs = np.minimum(np.abs(fa - fb) / sc, CAP)
    diffs = np.where(np.isfinite(diffs), diffs, 0.0)
    za = np.nan_to_num(np.clip((fa - lo) / sc, -CAP, CAP))
    zb = np.nan_to_num(np.clip((fb - lo) / sc, -CAP, CAP))
    nz = np.linalg.norm(za, axis=1) * np.linalg.norm(zb, axis=1)
    i_cos = np.where(nz > 0, np.sum(za * zb, axis=1) / np.maximum(nz, 1e-12), 0.0)
    kept_stats = [stats[j] for j in keep]

    ea, eb = z["emb_a"].astype(np.float64), z["emb_b"].astype(np.float64)
    ea /= np.linalg.norm(ea, axis=1, keepdims=True)
    eb /= np.linalg.norm(eb, axis=1, keepdims=True)
    luar_cos = np.sum(ea * eb, axis=1)
    luar_feats = np.hstack([ea * eb, np.abs(ea - eb), luar_cos[:, None]])

    tr = split == "train"
    va = split == "val"
    # author halves of TRAIN for cross-fitting I_lr
    ha, hb = author_half(aa), author_half(ab)
    within = tr & (ha == hb)
    i_lr_oof = np.full(len(y), np.nan)
    for h in (0, 1):
        fit_m = within & (ha == h)
        pred_m = within & (ha == 1 - h)
        m = lr_fit(diffs[fit_m], label[fit_m])
        i_lr_oof[pred_m] = to_unit(m.decision_function(diffs[pred_m]))
    lr_full = lr_fit(diffs[tr], label[tr])
    i_lr = np.where(tr, i_lr_oof, to_unit(lr_full.decision_function(diffs)))
    coefs = sorted(zip(kept_stats, lr_full.coef_[0].tolist(), strict=True), key=lambda t: t[1])

    scores: dict[str, np.ndarray] = {"luar_cos": luar_cos, "I_lr": i_lr, "I_cos": i_cos}
    model_info = {}
    for iname, s_i in (("I_lr", i_lr), ("I_cos", i_cos)):
        trm = within if iname == "I_lr" else tr  # I_lr: OOF scores exist only for within-half
        x = np.hstack([luar_feats, s_i[:, None]])
        ok = np.isfinite(s_i)  # cross-half train pairs have no OOF I_lr score
        scaler = StandardScaler().fit(x[trm])
        xs = scaler.transform(np.nan_to_num(x))
        target = y - s_i
        for rname, model in (
            (
                "mlp",
                MLPRegressor(
                    hidden_layer_sizes=(256,),
                    alpha=1e-3,
                    early_stopping=True,
                    validation_fraction=0.1,
                    max_iter=300,
                    random_state=0,
                ),
            ),
            ("ridge", Ridge(alpha=10.0)),
        ):
            model.fit(xs[trm], target[trm])
            r = np.where(ok, np.clip(model.predict(xs), -2.0, 2.0), np.nan)
            scores[f"S_{iname}_{rname}"] = s_i + r
            scores[f"R_{iname}_{rname}"] = r
            model_info[f"{iname}_{rname}"] = {
                "n_train_pairs": int(trm.sum()),
                "n_train_authors": len(set(aa[trm]) | set(ab[trm])),
                "train_mse": float(np.mean((r[trm] - target[trm]) ** 2)),
                "val_mse": float(np.mean((r[va] - target[va]) ** 2)),
                **({"n_iter": int(model.n_iter_)} if rname == "mlp" else {}),
            }

    df = pd.DataFrame(
        {
            k: z[k]
            for k in (
                "pair_id",
                "split",
                "stratum",
                "messages_per_side",
                "questioned_size",
                "label",
                "author_a",
                "author_b",
            )
        }
    )
    for k, v in scores.items():
        df[k] = v
    df.to_parquet(out / "scores.parquet", index=False)

    luar_check = None
    if args.luar_check_run is not None:
        p = pd.read_parquet(args.luar_check_run / "predictions.parquet")
        p = p[p.comparator == "E2"][["pair_id", "raw_score"]]
        mm = df[va].merge(p, on="pair_id")
        luar_check = {
            "run": args.luar_check_run.name,
            "n_matched": len(mm),
            "max_abs_diff_vs_run_raw_cosine": float(
                np.max(np.abs(mm["luar_cos"] - mm["raw_score"]))
            ),
        }

    v = df[va]
    gate = (v["questioned_size"] == -1) | (v["questioned_size"] >= 5)
    prim = v[gate & ((v["label"] == 1) | (v["stratum"] == "negative_same_topic"))]
    prim = prim.sort_values("pair_id").reset_index(drop=True)
    allneg = v[gate].sort_values("pair_id").reset_index(drop=True)
    pop = {
        "split": "val",
        "gate": "questioned>=5 (symmetric k or k vs 5)",
        "primary_pairs": len(prim),
        "primary_pos": int((prim.label == 1).sum()),
        "primary_neg_same_topic": int((prim.label == 0).sum()),
        "primary_distinct_authors": len(set(prim.author_a) | set(prim.author_b)),
        "all_neg_pairs": len(allneg),
        "train_pairs": int(tr.sum()),
        "train_distinct_authors": len(set(aa[tr]) | set(ab[tr])),
        "val_distinct_authors": len(set(aa[va]) | set(ab[va])),
    }

    def tpr5(p: PairSet) -> MetricRecord:
        return tpr_at_fpr(p, 0.05)

    def tpr1(p: PairSet) -> MetricRecord:
        return tpr_at_fpr(p, 0.01)

    score_cols = ["luar_cos", "I_lr", "I_cos"] + [c for c in scores if c.startswith("S_")]
    per_score = {}
    for c in score_cols:
        ps = pairset(prim, c, "primary")
        pa = pairset(allneg, c, "all_neg")
        per_score[c] = {
            "tpr_at_fpr_0p05": rec(bootstrap_ci(ps, tpr5, n_resamples=N_BOOT, seed=0)),
            "tpr_at_fpr_0p01_exploratory": rec(tpr1(ps)),
            "roc_auc_primary": rec(bootstrap_ci(ps, roc_auc, n_resamples=N_BOOT, seed=0)),
            "roc_auc_all_negatives": rec(roc_auc(pa)),
        }
    paired = {}
    lu = pairset(prim, "luar_cos", "primary")
    for c in [c for c in scores if c.startswith("S_")]:
        sp = pairset(prim, c, "primary")
        iname = c.split("_")[1] + "_" + c.split("_")[2]
        paired[c] = {
            "tpr5_minus_luar": rec(paired_bootstrap(sp, lu, tpr5, n_resamples=N_BOOT, seed=0)),
            "auc_minus_luar": rec(paired_bootstrap(sp, lu, roc_auc, n_resamples=N_BOOT, seed=0)),
            "tpr5_minus_interpretable": rec(
                paired_bootstrap(
                    sp, pairset(prim, iname, "primary"), tpr5, n_resamples=N_BOOT, seed=0
                )
            ),
        }

    explained = {}
    for c in [c for c in scores if c.startswith("S_")]:
        iname = "_".join(c.split("_")[1:3])
        s, si, r = prim[c].to_numpy(), prim[iname].to_numpy(), prim["R" + c[1:]].to_numpy()
        lab = prim["label"].to_numpy()
        t_s = threshold_at_fpr(s, lab, 0.05)
        t_i = threshold_at_fpr(si, lab, 0.05)
        dec_s = s >= t_s
        intconf = np.where(
            dec_s,
            (1 + si) / np.maximum(1 + si + np.abs(r), 1e-12),
            (1 - si) / np.maximum(1 - si + np.abs(r), 1e-12),
        )
        explained[c] = {
            "var_share_var_sI_over_var_s": float(np.var(si) / np.var(s)),
            "corr_sI_s_squared": float(np.corrcoef(si, s)[0, 1] ** 2),
            "mean_abs_sI": float(np.mean(np.abs(si))),
            "mean_abs_residual": float(np.mean(np.abs(r))),
            "intconf_mean": float(np.mean(intconf)),
            "intconf_share_above_0p5": float(np.mean(intconf > 0.5)),
            "decision_unchanged_same_threshold": float(np.mean(dec_s == (si >= t_s))),
            "decision_unchanged_own_thresholds": float(np.mean(dec_s == (si >= t_i))),
            "residual_flips_sign_of_sI": float(np.mean(np.sign(si) != np.sign(s))),
            "thresholds_note": "oracle 5%-FPR thresholds on the val primary population",
        }

    main_c = "S_I_lr_mlp"
    d = paired[main_c]["tpr5_minus_luar"]
    lo_ci = d.get("ci_lower")
    verdict = {
        "main_variant": main_c,
        "rule": "viable iff paired CI lower bound of TPR5(s)-TPR5(LUAR) > -0.05 and point >= -0.02",
        "point": d.get("value"),
        "ci_low": lo_ci,
        "viable": None
        if d.get("value") is None or lo_ci is None
        else bool(lo_ci > -0.05 and d["value"] >= -0.02),
    }

    res = {
        "analysis": "R5 residualized similarity",
        "paper": "arXiv 2510.05362",
        "input_meta": meta,
        "features_npz_sha256": sha256_file(args.features / "features.npz"),
        "population": pop,
        "luar_sanity_check": luar_check,
        "n_registry_stats_used": len(kept_stats),
        "I_lr_coefficients_most_negative": coefs[:10],
        "I_lr_coefficients_most_positive": coefs[-5:],
        "residual_models": model_info,
        "metrics": per_score,
        "paired_vs_luar": paired,
        "explained_share": explained,
        "verdict": verdict,
        "bootstrap": {
            "method": "author-grouped vertex bootstrap",
            "n_resamples": N_BOOT,
            "seed": 0,
            "ci_level": 0.95,
        },
    }
    write_json(out / "results.json", res)
    write_checksums(out)
    print(json.dumps({"population": pop, "verdict": verdict}, indent=1))
    for c in score_cols:
        m = per_score[c]
        print(c, m["tpr_at_fpr_0p05"], m["roc_auc_primary"].get("value"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
