"""Rule 8: paired comparison of two comparators on IDENTICAL pairs, as a verifiable artifact.

Layout: artifacts/comparisons/<comparison_id>/{comparison.json, checksums.sha256}.
Inputs are run directories. Every run must share the same pair manifest hash (identical
pairs). Each slice is restricted to pairs scored by BOTH comparators, so the two PairSets
are aligned pair-for-pair. The difference CI comes from the paired author-grouped bootstrap;
a CI that includes 0 means "inconclusive" (keep the simpler model).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import pandas as pd
from textstyle_core.schemas import MetricRecord

from textstyle_eval.metrics import PairSet, paired_bootstrap, roc_auc, tpr_at_fpr

from .compute import _slices
from .io import canonical_json, check_checksums, sha256_file, write_checksums, write_json

COMPARISON_VERSION = "1"
METRICS: dict[str, Callable[[PairSet], MetricRecord]] = {
    "tpr_at_fpr_0p05": lambda p: tpr_at_fpr(p, 0.05),
    "roc_auc": roc_auc,
}


def _load_runs(run_dirs: Sequence[Path]) -> tuple[pd.DataFrame, list[dict[str, Any]]]:
    frames, inputs, hashes = [], [], set()
    for d in run_dirs:
        problems = check_checksums(d)
        if problems:
            raise ValueError(f"run {d.name} fails checksums: {problems[:3]}")
        man = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
        hashes.add(man["pair_manifest_hash"])
        preds = pd.read_parquet(d / "predictions.parquet")
        frames.append(preds)
        inputs.append(
            {
                "run_id": man["run_id"],
                "pair_manifest_hash": man["pair_manifest_hash"],
                "predictions_sha256": sha256_file(d / "predictions.parquet"),
                "comparators": sorted(preds["comparator"].unique()),
            }
        )
    if len(hashes) != 1:
        raise ValueError(f"runs do not share one pair manifest ({len(hashes)} distinct hashes)")
    df = pd.concat(frames, ignore_index=True)
    if df.duplicated(["comparator", "pair_id"]).any():
        raise ValueError("a comparator id appears in more than one run")
    return df, inputs


def _aligned(sub_a: pd.DataFrame, sub_b: pd.DataFrame, name: str) -> tuple[PairSet, PairSet, int]:
    a = sub_a.set_index("pair_id")
    b = sub_b.set_index("pair_id")
    both = sorted(set(a.index[a["score"].notna()]) & set(b.index[b["score"].notna()]))
    dropped = len(set(a.index) | set(b.index)) - len(both)

    def ps(x: pd.DataFrame) -> PairSet:
        x = x.loc[both]
        return PairSet.from_arrays(
            x["score"].to_numpy(dtype=float),
            x["label"].to_numpy(dtype=int),
            x["author_a"].to_numpy(dtype=str),
            x["author_b"].to_numpy(dtype=str),
            score_semantics=str(x["score_semantics"].iloc[0]) if len(x) else "unknown",
            slice=name,
            pair_ids=list(both),
        )

    return ps(a), ps(b), dropped


def compute_comparison(
    df: pd.DataFrame,
    pairs: Sequence[tuple[str, str]],
    *,
    n_resamples: int,
    seed: int,
    ci_level: float = 0.95,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for comp_a, comp_b in pairs:
        da = df[df["comparator"] == comp_a]
        db = df[df["comparator"] == comp_b]
        if da.empty or db.empty:
            raise ValueError(f"unknown comparator in pair ({comp_a}, {comp_b})")
        slices_b = dict(_slices(db))
        for name, sub_a in _slices(da):
            pa, pb, dropped = _aligned(sub_a, slices_b[name], name)
            for key, fn in METRICS.items():
                rec = paired_bootstrap(
                    pa, pb, fn, n_resamples=n_resamples, seed=seed, ci_level=ci_level
                )
                if dropped:
                    rec = MetricRecord.model_validate(
                        {
                            **rec.model_dump(),
                            "warnings": [
                                *rec.warnings,
                                f"{dropped} pair(s) not scored by both; excluded",
                            ],
                        }
                    )
                ci_lo, ci_hi = rec.ci_lower, rec.ci_upper
                verdict = (
                    "insufficient"
                    if rec.value is None
                    else "no_ci"
                    if ci_lo is None or ci_hi is None
                    else "A_better"
                    if ci_lo > 0
                    else "B_better"
                    if ci_hi < 0
                    else "inconclusive"
                )
                rows.append(
                    {
                        "a": comp_a,
                        "b": comp_b,
                        "key": key,
                        "verdict": verdict,
                        "record": rec.model_dump(),
                    }
                )
    return rows


def write_comparison(
    run_dirs: Sequence[Path],
    pairs: Sequence[tuple[str, str]],
    out_root: Path,
    *,
    n_resamples: int = 1000,
    seed: int = 0,
    ci_level: float = 0.95,
) -> Path:
    df, inputs = _load_runs(run_dirs)
    spec = {
        "version": COMPARISON_VERSION,
        "inputs": inputs,
        "pairs": [list(p) for p in pairs],
        "n_resamples": n_resamples,
        "seed": seed,
        "ci_level": ci_level,
    }
    cid = "cmp-" + hashlib.sha256(canonical_json(spec).encode()).hexdigest()[:12]
    out = out_root / "comparisons" / cid
    if out.exists():
        raise FileExistsError(f"comparison {cid} already exists")
    rows = compute_comparison(df, pairs, n_resamples=n_resamples, seed=seed, ci_level=ci_level)
    out.mkdir(parents=True)
    write_json(out / "comparison.json", {"comparison_id": cid, "spec": spec, "results": rows})
    write_checksums(out)
    return out


def verify_comparison(comp_dir: Path, runs_root: Path) -> list[str]:
    problems = check_checksums(comp_dir)
    body = json.loads((comp_dir / "comparison.json").read_text(encoding="utf-8"))
    spec = body["spec"]
    run_dirs = [runs_root / i["run_id"] for i in spec["inputs"]]
    for d, i in zip(run_dirs, spec["inputs"], strict=True):
        if sha256_file(d / "predictions.parquet") != i["predictions_sha256"]:
            problems.append(f"predictions changed for {i['run_id']}")
    df, _ = _load_runs(run_dirs)
    fresh = compute_comparison(
        df,
        [tuple(p) for p in spec["pairs"]],
        n_resamples=spec["n_resamples"],
        seed=spec["seed"],
        ci_level=spec["ci_level"],
    )
    if canonical_json(json.loads(canonical_json(fresh))) != canonical_json(body["results"]):
        problems.append("comparison.json does not match values recomputed from predictions")
    return problems
