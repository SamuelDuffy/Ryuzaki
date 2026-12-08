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
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from textstyle_core.calibration import ScoreCalibrator, cllr, cllr_min
from textstyle_core.decision import (
    DecisionPolicy,
    RankRule,
    choose_thresholds,
    choose_thresholds_by_slice,
)
from textstyle_core.fusion import LogisticFusion

from textstyle_eval.artifacts.compute import (
    PREDICTION_COLUMNS,
    UNIT_COLUMNS,
    by_unit,
    compute_all,
)
from textstyle_eval.artifacts.io import sha256_file, write_checksums, write_json

FUSION_VERSION = "1"


def _wide(preds: pd.DataFrame, comps: Sequence[str]) -> pd.DataFrame:
    meta = preds.drop_duplicates("pair_id").set_index("pair_id")
    meta = meta[
        [
            c
            for c in (*PREDICTION_COLUMNS, *(u for u in UNIT_COLUMNS if u in meta.columns))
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
    """Pairs whose two authors fall in different halves are dropped (author-disjoint halves).
    With split units (one person's several addresses) the unit is hashed, so a person's
    addresses all land in the same half (audit 2026-12-01)."""
    units = by_unit(wide)
    ha = units["author_a"].map(lambda a: _author_half(a, salt))
    hb = units["author_b"].map(lambda a: _author_half(a, salt))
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


@dataclass(frozen=True)
class FittedPolicy:
    """Everything needed to score a new pair the way a validated run did (W3-F deployment)."""

    comparators: tuple[str, ...]
    size_features: bool
    fusion: LogisticFusion
    calibrator: ScoreCalibrator
    policy: DecisionPolicy
    floor: tuple[float, float]
    cal_slices: dict[str, Any] | None
    cal_half: pd.DataFrame
    eval_half: pd.DataFrame
    salt: str

    def log10_lr(self, scores: dict[str, float], n_known: int, n_questioned: int) -> float:
        row = pd.DataFrame(
            [{**scores, "messages_per_side": n_known, "questioned_size": n_questioned}]
        )
        x, _ = _features(row, self.comparators, self.size_features)
        return float(self.calibrator.log10_lr(self.fusion.score(x))[0])


def fit_policy(
    train_run: Path,
    val_run: Path,
    comps: Sequence[str],
    *,
    population: str,
    method: str = "platt",
    max_fpr: float = 0.05,
    max_fnr: float = 0.05,
    min_questioned: int = 1,
    min_known: int = 1,
    size_features: bool = False,
    threshold_mode: str = "pooled",
    threshold_rank: RankRule = "empirical",
    min_slice_neg: int = 20,
    min_slice_pos: int = 20,
    salt_override: str | None = None,
    extra_cal_runs: Sequence[Path] = (),
    known_sizes: Sequence[int] = (),
) -> FittedPolicy:
    """Fit fusion (train pairs), calibration and thresholds (val calibration half). Shared by
    run_fusion (validation) and the deployable profile, so deployment cannot drift."""
    if threshold_mode not in ("pooled", "slice_max"):
        raise ValueError(f"unknown threshold_mode {threshold_mode!r}")
    tr = pd.read_parquet(train_run / "predictions.parquet")
    va = pd.read_parquet(val_run / "predictions.parquet")
    if set(tr["split"]) != {"train"} or set(va["split"]) != {"val"}:
        raise ValueError("train_run must hold train-split pairs and val_run val-split pairs")
    # Default: salt = hash of the val predictions (all recorded runs use this). Tests may fix
    # it, because predictions differ in the last float bits across CPUs and tiny synthetic
    # fixtures then get a different (possibly too small) calibration half.
    salt = salt_override or sha256_file(val_run / "predictions.parquet")
    if known_sizes:
        # a size band with its own calibration (W5). Filtered AFTER the salt is taken from the
        # full val predictions, so the calibration/evaluation author halves are unchanged.
        tr = tr[tr["messages_per_side"].astype(int).isin(known_sizes)]
        va = va[va["messages_per_side"].astype(int).isin(known_sizes)]
    wtr, wva = _wide(tr, comps), _wide(va, comps)

    x_tr, fnames = _features(wtr, comps, size_features)
    fus = LogisticFusion(fnames).fit(x_tr, wtr["label"])
    cal_half, eval_half = _split_val(wva, salt)
    if extra_cal_runs:
        # Extra calibration pairs from other non-test runs (e.g. the target genre's TRAIN
        # authors when fusion is fitted on another dataset). Their authors must never appear
        # in the evaluation half (author-disjoint splits guarantee it; checked here).
        ev_units = by_unit(eval_half)
        ev_authors = set(ev_units["author_a"]) | set(ev_units["author_b"])
        extra = []
        for run in extra_cal_runs:
            ex = pd.read_parquet(run / "predictions.parquet")
            if "test" in set(ex["split"]):
                raise ValueError(f"{run.name}: extra calibration runs must not hold test pairs")
            if known_sizes:
                ex = ex[ex["messages_per_side"].astype(int).isin(known_sizes)]
            wex = _wide(ex, comps)
            ux = by_unit(wex)
            if (set(ux["author_a"]) | set(ux["author_b"])) & ev_authors:
                raise ValueError(f"{run.name}: shares authors with the evaluation half")
            extra.append(wex)
        cal_half = pd.concat([cal_half, *extra])
    s_cal = fus.score(_features(cal_half, comps, size_features)[0])
    cal = ScoreCalibrator(method, population=population).fit(s_cal, cal_half["label"])  # type: ignore[arg-type]
    llr_cal = cal.log10_lr(s_cal)
    cal_slices: dict[str, Any] | None = None
    # authors only for the author-counted rule, so earlier runs stay byte-identical
    cal_units = by_unit(cal_half)  # people, not addresses, when split units are recorded
    cal_authors = (
        (cal_units["author_a"].to_numpy(), cal_units["author_b"].to_numpy())
        if threshold_rank == "conformal_authors"
        else None
    )
    sup, inc = choose_thresholds(
        llr_cal,
        cal_half["label"],
        max_fpr=max_fpr,
        max_fnr=max_fnr,
        rank=threshold_rank,
        authors=cal_authors,
    )
    floor_sup, floor_inc = sup, inc
    if threshold_mode == "slice_max":
        # gated-in pairs only, but never less conservative than the pooled all-pairs thresholds
        # (dropping gated short-text negatives alone would LOWER the support threshold)
        k_cal, q_cal = _sizes(cal_half)
        ok = (q_cal >= min_questioned) & (k_cal >= min_known)
        sup, inc, cal_slices = choose_thresholds_by_slice(
            llr_cal[ok],
            cal_half["label"].to_numpy()[ok],
            [f"{k}vs{q}" for k, q in zip(k_cal[ok], q_cal[ok], strict=True)],
            max_fpr=max_fpr,
            max_fnr=max_fnr,
            min_slice_neg=min_slice_neg,
            min_slice_pos=min_slice_pos,
            rank=threshold_rank,
            floor=(sup, inc),
            authors=None if cal_authors is None else (cal_authors[0][ok], cal_authors[1][ok]),
        )
    policy = DecisionPolicy(sup, inc, min_questioned, min_known, max_fpr, max_fnr, population)

    return FittedPolicy(
        tuple(comps),
        size_features,
        fus,
        cal,
        policy,
        (floor_sup, floor_inc),
        cal_slices,
        cal_half,
        eval_half,
        salt,
    )


def _decision_table(df: pd.DataFrame) -> dict[str, Any]:
    """Pairs, distinct authors, decisions by label, and Cllr (when both labels have 2+ pairs)."""
    pos, neg = df[df.label == 1], df[df.label == 0]
    units = by_unit(df)
    out: dict[str, Any] = {
        "n_pairs": len(df),
        "n_pos": len(pos),
        "n_neg": len(neg),
        "n_authors": len(set(units.author_a) | set(units.author_b)),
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


def _decision_groups(eval_df: pd.DataFrame) -> dict[str, dict[str, Any]]:
    """The decision table for all pairs, each (known x questioned) size, and each negative
    stratum (with every positive)."""
    groups: dict[str, dict[str, Any]] = {"all": _decision_table(eval_df)}
    qs = eval_df["questioned_size"].fillna(-1).astype(int)
    for k in sorted(eval_df["messages_per_side"].astype(int).unique()):
        for q in sorted(qs[eval_df["messages_per_side"] == k].unique()):
            g = eval_df[(eval_df["messages_per_side"] == k) & (qs == q)]
            groups[f"{k}" if q == -1 else f"{k}vs{q}"] = _decision_table(g)
    for neg in sorted(eval_df.loc[eval_df.label == 0, "stratum"].unique()):
        sub = eval_df[(eval_df.label == 1) | (eval_df.stratum == neg)]
        groups[f"neg={neg}"] = _decision_table(sub)
    return groups


def _fusion_spec(
    runs: tuple[Path, Path, Sequence[str]],
    fit: dict[str, object],
    *,
    known_sizes: Sequence[int],
    threshold_rank: RankRule,
    threshold_mode: str,
    min_slices: tuple[int, int],
    extra_cal_runs: Sequence[Path],
) -> dict[str, object]:
    """What the run id hashes. Non-default threshold options only, so default run ids and
    bytes match earlier runs. `min_slices`: (min negatives, min positives) per slice."""
    train_run, val_run, comps = runs
    spec: dict[str, object] = {
        "version": FUSION_VERSION,
        "train_run": train_run.name,
        "val_run": val_run.name,
        "comparators": list(comps),
        **fit,
    }
    if known_sizes:
        spec["known_sizes"] = sorted(int(k) for k in known_sizes)
    if threshold_rank != "empirical":
        spec["threshold_rank"] = threshold_rank
    if threshold_mode != "pooled":
        spec |= {
            "threshold_mode": threshold_mode,
            "min_slice_neg": min_slices[0],
            "min_slice_pos": min_slices[1],
        }
    if extra_cal_runs:
        spec["extra_cal_runs"] = [r.name for r in extra_cal_runs]
    return spec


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
    threshold_mode: str = "pooled",
    threshold_rank: RankRule = "empirical",
    min_slice_neg: int = 20,
    min_slice_pos: int = 20,
    salt_override: str | None = None,
    extra_cal_runs: Sequence[Path] = (),
    known_sizes: Sequence[int] = (),
) -> Path:
    """threshold_mode:
    pooled    (default, runs 1-4): thresholds from ALL calibration-half pairs, gated or not.
    slice_max: one threshold pair, the most conservative of (a) the pooled all-pairs thresholds,
               (b) pooled over gated-in pairs, (c) each gated-in (known x questioned) cell with
               enough pairs (see choose_thresholds_by_slice): meets the targets in every cell.
    threshold_rank: "empirical" (calibration error rate <= target) or "conformal" (expected
    error rate on new pairs <= target; see textstyle_core.decision._allowed_errors).
    """
    if threshold_mode not in ("pooled", "slice_max"):
        raise ValueError(f"unknown threshold_mode {threshold_mode!r}")
    fitted = fit_policy(
        train_run,
        val_run,
        comps,
        population=population,
        method=method,
        max_fpr=max_fpr,
        max_fnr=max_fnr,
        min_questioned=min_questioned,
        min_known=min_known,
        size_features=size_features,
        threshold_mode=threshold_mode,
        threshold_rank=threshold_rank,
        min_slice_neg=min_slice_neg,
        min_slice_pos=min_slice_pos,
        salt_override=salt_override,
        extra_cal_runs=extra_cal_runs,
        known_sizes=known_sizes,
    )
    fus, cal, policy = fitted.fusion, fitted.calibrator, fitted.policy
    cal_half, eval_half, salt = fitted.cal_half, fitted.eval_half, fitted.salt
    sup, inc, floor_sup, floor_inc = (
        policy.support_log10_lr,
        policy.inconsistent_log10_lr,
        *fitted.floor,
    )
    cal_slices = fitted.cal_slices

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

    groups = _decision_groups(eval_df)

    spec = _fusion_spec(
        (train_run, val_run, comps),
        {
            "method": method,
            "max_fpr": max_fpr,
            "max_fnr": max_fnr,
            "min_questioned": min_questioned,
            "min_known": min_known,
            "size_features": size_features,
        },
        known_sizes=known_sizes,
        threshold_rank=threshold_rank,
        threshold_mode=threshold_mode,
        min_slices=(min_slice_neg, min_slice_pos),
        extra_cal_runs=extra_cal_runs,
    )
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
    )[[*PREDICTION_COLUMNS, *(c for c in UNIT_COLUMNS if c in eval_df.columns)]]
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
                "n_cal_authors": len(
                    set(by_unit(cal_half).author_a) | set(by_unit(cal_half).author_b)
                ),
            },
            "thresholds": {
                "support_log10_lr": sup,
                "inconsistent_log10_lr": inc,
                "targets": {"max_fpr": max_fpr, "max_fnr": max_fnr},
                **(
                    {}
                    if cal_slices is None
                    else {
                        "pooled_all_pairs_floor": {
                            "support_log10_lr": floor_sup,
                            "inconsistent_log10_lr": floor_inc,
                        },
                        "calibration_half_slices": cal_slices,
                    }
                ),
            },
            "evaluation_half": groups,
        },
    )
    write_checksums(out)
    return out
