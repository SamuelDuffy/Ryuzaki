"""W3-A experiment: fuse components, calibrate to LRs, choose thresholds, evaluate. No test data.

Inputs: two runs scored with the SAME comparators on the same dataset config:
  train_run (eval_split=train): fusion weights are fit here (CLAUDE.md rule 2)
  val_run   (eval_split=val):   val AUTHORS are split in half by a salted hash:
      calibration half -> LR calibration + decision thresholds (validation-only, rule 2)
      evaluation half  -> reported Cllr, decisions, deployable error rates
Output: artifacts/runs/<id>/ with predictions (comparator "F" = fused log10 LR, eval-half pairs
only), so the standard metrics/verify machinery applies, plus fusion.json with weights,
calibration, thresholds, population, Cllr and the decision table.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from textstyle_core.calibration import ScoreCalibrator, cllr, cllr_min
from textstyle_core.decision import DecisionPolicy, choose_thresholds
from textstyle_core.fusion import LogisticFusion

from textstyle_eval.artifacts.compute import PREDICTION_COLUMNS, compute_all
from textstyle_eval.artifacts.io import sha256_file, write_checksums, write_json

FUSION_VERSION = "1"


def _wide(preds: pd.DataFrame, comps: Sequence[str]) -> pd.DataFrame:
    meta = preds.drop_duplicates("pair_id").set_index("pair_id")
    meta = meta[
        [
            c
            for c in PREDICTION_COLUMNS
            if c not in ("comparator", "pair_id", "raw_score", "score", "score_semantics")
        ]
    ]
    scores = preds.pivot(index="pair_id", columns="comparator", values="score")
    missing = [c for c in comps if c not in scores.columns]
    if missing:
        raise ValueError(f"comparators missing from run: {missing}")
    return meta.join(scores[list(comps)]).sort_index()


def _author_half(author: str, salt: str) -> int:
    return int(hashlib.sha256(f"{salt}\x1f{author}".encode()).hexdigest(), 16) % 2


def _split_val(wide: pd.DataFrame, salt: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Pairs whose two authors fall in different halves are dropped (author-disjoint halves)."""
    ha = wide["author_a"].map(lambda a: _author_half(a, salt))
    hb = wide["author_b"].map(lambda a: _author_half(a, salt))
    return wide[(ha == 0) & (hb == 0)], wide[(ha == 1) & (hb == 1)]


def _sizes(df: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    known = df["messages_per_side"].to_numpy(dtype=int)
    q = df["questioned_size"] if "questioned_size" in df else pd.Series(np.nan, index=df.index)
    questioned = np.where(q.isna(), known, q.fillna(0)).astype(int)
    return known, questioned


def _features(
    df: pd.DataFrame, comps: Sequence[str], size_features: bool
) -> tuple[np.ndarray, tuple[str, ...]]:
    """Component scores, optionally with evidence-quantity terms (quality-measure-dependent
    fusion): log known size, log questioned size, and score x log questioned size."""
    x = df[list(comps)].to_numpy(float)
    names = tuple(comps)
    if not size_features:
        return x, names
    known, questioned = _sizes(df)
    lk, lq = np.log(known.astype(float)), np.log(questioned.astype(float))
    inter = x * lq[:, None]
    x = np.c_[x, lk, lq, inter]
    names = (*names, "log_known", "log_questioned", *(f"{c}_x_log_questioned" for c in comps))
    return x, names


def run_fusion(
    train_run: Path,
    val_run: Path,
    comps: Sequence[str],
    out_root: Path,
    *,
    name: str,
    population: str,
    method: str = "platt",
    max_fpr: float = 0.05,
    max_fnr: float = 0.05,
    min_questioned: int = 1,
    min_known: int = 1,
    n_resamples: int = 1000,
    seed: int = 0,
    size_features: bool = False,
) -> Path:
    tr = pd.read_parquet(train_run / "predictions.parquet")
    va = pd.read_parquet(val_run / "predictions.parquet")
    if set(tr["split"]) != {"train"} or set(va["split"]) != {"val"}:
        raise ValueError("train_run must hold train-split pairs and val_run val-split pairs")
    salt = sha256_file(val_run / "predictions.parquet")
    wtr, wva = _wide(tr, comps), _wide(va, comps)

    x_tr, fnames = _features(wtr, comps, size_features)
    fus = LogisticFusion(fnames).fit(x_tr, wtr["label"])
    cal_half, eval_half = _split_val(wva, salt)
    s_cal = fus.score(_features(cal_half, comps, size_features)[0])
    cal = ScoreCalibrator(method, population=population).fit(s_cal, cal_half["label"])  # type: ignore[arg-type]
    llr_cal = cal.log10_lr(s_cal)
    sup, inc = choose_thresholds(llr_cal, cal_half["label"], max_fpr=max_fpr, max_fnr=max_fnr)
    policy = DecisionPolicy(sup, inc, min_questioned, min_known, max_fpr, max_fnr, population)

    llr_eval = cal.log10_lr(fus.score(_features(eval_half, comps, size_features)[0]))
    known, questioned = _sizes(eval_half)
    decisions = [
        policy.decide(float(v), int(q), int(k))
        for v, q, k in zip(llr_eval, questioned, known, strict=True)
    ]
    eval_df = eval_half.assign(
        llr=llr_eval,
        decision=[d for d, _ in decisions],
        reason=[r or "" for _, r in decisions],
    )

    def table(df: pd.DataFrame) -> dict[str, Any]:
        pos, neg = df[df.label == 1], df[df.label == 0]
        out: dict[str, Any] = {
            "n_pairs": len(df),
            "n_pos": len(pos),
            "n_neg": len(neg),
            "n_authors": len(set(df.author_a) | set(df.author_b)),
        }
        for d in ("SUPPORTS", "INCONSISTENT", "INCONCLUSIVE"):
            out[f"pos_{d}"] = int((pos.decision == d).sum())
            out[f"neg_{d}"] = int((neg.decision == d).sum())
        if len(pos) >= 2 and len(neg) >= 2:
            out["cllr"] = cllr(df.llr, df.label)
            out["cllr_min"] = cllr_min(df.llr, df.label)
        else:
            out["cllr"] = out["cllr_min"] = None
        return out

    groups: dict[str, dict[str, Any]] = {"all": table(eval_df)}
    qs = eval_df["questioned_size"].fillna(-1).astype(int)
    for k in sorted(eval_df["messages_per_side"].astype(int).unique()):
        for q in sorted(qs[eval_df["messages_per_side"] == k].unique()):
            g = eval_df[(eval_df["messages_per_side"] == k) & (qs == q)]
            groups[f"{k}" if q == -1 else f"{k}vs{q}"] = table(g)
    for neg in sorted(eval_df.loc[eval_df.label == 0, "stratum"].unique()):
        sub = eval_df[(eval_df.label == 1) | (eval_df.stratum == neg)]
        groups[f"neg={neg}"] = table(sub)

    spec = {
        "version": FUSION_VERSION,
        "train_run": train_run.name,
        "val_run": val_run.name,
        "comparators": list(comps),
        "method": method,
        "max_fpr": max_fpr,
        "max_fnr": max_fnr,
        "min_questioned": min_questioned,
        "min_known": min_known,
        "size_features": size_features,
    }
    rid = f"{name}-" + hashlib.sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest()[:8]
    out = out_root / "runs" / rid
    if out.exists():
        raise FileExistsError(f"run {rid} already exists")
    out.mkdir(parents=True)

    preds = eval_df.reset_index().assign(
        comparator="F",
        raw_score=llr_eval,
        score=llr_eval,
        score_semantics="calibrated_log10_likelihood_ratio",
    )[list(PREDICTION_COLUMNS)]
    preds.to_parquet(out / "predictions.parquet", index=False)
    metrics, curves, slices = compute_all(
        preds,
        max_fprs=(max_fpr, 0.01),
        n_resamples=n_resamples,
        seed=seed,
        ci_level=0.95,
        source_hash=sha256_file(out / "predictions.parquet"),
    )
    header = {"artifact_schema_version": "1", "run_id": rid}
    write_json(
        out / "metrics.json",
        {
            **header,
            "primary": {
                "note": "oracle-threshold ranking "
                "metrics on the eval half; deployable results are in fusion.json"
            },
            "records": metrics,
        },
    )
    write_json(out / "curves.json", {**header, "curves": curves})
    write_json(out / "slices.json", {**header, "slices": slices})
    write_json(
        out / "config.json",
        {
            "bootstrap": {"n_resamples": n_resamples, "seed": seed, "ci_level": 0.95},
            "max_fprs": [max_fpr, 0.01],
            **spec,
        },
    )
    train_manifest = json.loads((train_run / "manifest.json").read_text())
    val_manifest = json.loads((val_run / "manifest.json").read_text())
    manifest = {
        **val_manifest,
        "run_id": rid,
        "experiment_id": name,
        "run_category": "VALIDATE",
        "calibration_method": method,
        "calibration_population": population,
        "thresholds_and_selection_split": {
            "selection_split": "val",
            "half": "calibration (author hash 0)",
            "support_log10_lr": sup,
            "inconsistent_log10_lr": inc,
        },
        "code_artifact_hash": val_manifest.get("code_artifact_hash"),
    }
    write_json(out / "manifest.json", manifest)
    write_json(
        out / "fusion.json",
        {
            **header,
            "spec": spec,
            "inputs": {
                "train_predictions_sha256": sha256_file(train_run / "predictions.parquet"),
                "val_predictions_sha256": salt,
                "train_pair_manifest_hash": train_manifest["pair_manifest_hash"],
                "val_pair_manifest_hash": val_manifest["pair_manifest_hash"],
            },
            "fusion_coefficients": fus.coefficients(),
            "calibration": {
                "method": method,
                "population": population,
                "n_same": cal.n_same,
                "n_diff": cal.n_diff,
                "n_cal_authors": len(set(cal_half.author_a) | set(cal_half.author_b)),
            },
            "thresholds": {
                "support_log10_lr": sup,
                "inconsistent_log10_lr": inc,
                "targets": {"max_fpr": max_fpr, "max_fnr": max_fnr},
            },
            "evaluation_half": groups,
        },
    )
    write_checksums(out)
    return out
