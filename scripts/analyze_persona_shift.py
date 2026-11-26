"""X7 persona-shift analysis: per-POSITIVE-stratum metrics from a run's predictions.

The runner pools every positive stratum into each slice. This script splits positives into
cross-register (positive_cross_topic: article vs talk) and same-register (positive_same_topic,
further split into article-article and talk-talk), scores each against the SAME negatives,
and bootstraps the difference AUC(cross) - AUC(same) with author-grouped resampling.

    uv run python scripts/analyze_persona_shift.py artifacts/runs/<run_id> \
        --pairs data/derived/million_authors_corpus/seed-13/pair_manifest.json \
        --flags artifacts/analyses/x7_persona_shift/pairflags-<hash8>.json

Writes <out>/<run_id>.json (default out: artifacts/analyses/x7_persona_shift). Aggregates
only (no text, no author IDs). Every number derives from predictions.parquet, whose sha256 is
recorded.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from textstyle_core.schemas import MetricRecord
from textstyle_eval.artifacts.io import sha256_file
from textstyle_eval.metrics import PairSet, author_grouped_bootstrap, eer, roc_auc, tpr_at_fpr

NEGS = (
    "negative_same_topic",
    "negative_same_conversation",
    "negative_random",
    "negative_cross_register",
)
# negative_cross_register = the negative_random pairs whose one side is all article prose and
# the other all talk: different editors across the SAME register gap as the cross-register
# positives (register-matched control for them).
CROSS_REG = ("article|talk", "talk|article")


def _pairset(df: pd.DataFrame, name: str) -> PairSet:
    return PairSet.from_arrays(
        df["score"].to_numpy(float),
        df["label"].to_numpy(int),
        df["author_a"].to_numpy(str),
        df["author_b"].to_numpy(str),
        score_semantics=str(df["score_semantics"].iloc[0]),
        slice=name,
        pair_ids=df["pair_id"].to_numpy(str),
    )


def _diff_fn(cross_ids: set[str], same_ids: set[str]) -> Any:
    """AUC(cross positives vs negs) - AUC(same positives vs negs), on one resampled set."""

    def fn(p: PairSet) -> MetricRecord:
        assert p.pair_ids is not None
        neg = ~p.labels
        in_cross = np.isin(p.pair_ids, list(cross_ids))
        in_same = np.isin(p.pair_ids, list(same_ids))
        ra = roc_auc(p.take(np.flatnonzero(neg | in_cross)))
        rb = roc_auc(p.take(np.flatnonzero(neg | in_same)))
        val = None if ra.value is None or rb.value is None else ra.value - rb.value
        return MetricRecord.model_validate(
            {
                **ra.model_dump(),
                "metric_id": "roc_auc_cross_minus_same",
                "human_title": "ROC-AUC(cross-register pos) - ROC-AUC(same-register pos)",
                "value": val,
                "result_status": "ok" if val is not None else "insufficient",
                "n_pairs": p.n_pairs,
                "n_authors": p.n_authors,
                "slice": p.slice,
                "defined_at": "scripts/analyze_persona_shift.py",
            }
        )

    return fn


def _rec(r: MetricRecord) -> dict[str, Any]:
    return {
        "value": r.value,
        "ci": None if r.ci_lower is None else [r.ci_lower, r.ci_upper],
        "status": r.result_status,
        "n_pairs": r.n_pairs,
        "n_authors": r.n_authors,
        "warnings": list(r.warnings),
    }


def analyze(
    run_dir: Path, pairs_path: Path, flags_path: Path, n_resamples: int, seed: int
) -> dict[str, Any]:
    preds_path = run_dir / "predictions.parquet"
    preds = pd.read_parquet(preds_path)
    pm = json.loads(pairs_path.read_text())
    reg = {
        p["pair_id"]: "+".join(p["topics_a"]) + "|" + "+".join(p["topics_b"]) for p in pm["pairs"]
    }
    preds = preds[preds["questioned_size"].isna() & preds["score"].notna()].copy()
    preds["registers"] = preds["pair_id"].map(reg)
    flags = json.loads(flags_path.read_text())
    preds["shared_page"] = preds["pair_id"].map(lambda i: flags[i]["shared_page"])
    if preds["registers"].isna().any():
        raise ValueError("pair manifest does not cover the run's pairs (wrong manifest?)")
    pos_groups: dict[str, Callable[[pd.DataFrame], Any]] = {
        "cross_register": lambda d: d["stratum"] == "positive_cross_topic",
        "same_register": lambda d: d["stratum"] == "positive_same_topic",
        "same_article": lambda d: (
            (d["stratum"] == "positive_same_topic") & (d["registers"] == "article|article")
        ),
        "same_talk": lambda d: (
            (d["stratum"] == "positive_same_topic") & (d["registers"] == "talk|talk")
        ),
        # Topic control: positives whose two sides share no page title (article/talk family).
        "cross_register_page_disjoint": lambda d: (
            (d["stratum"] == "positive_cross_topic") & ~d["shared_page"].astype(bool)
        ),
        "same_register_page_disjoint": lambda d: (
            (d["stratum"] == "positive_same_topic") & ~d["shared_page"].astype(bool)
        ),
    }
    out: list[dict[str, Any]] = []
    for comp in sorted(preds["comparator"].unique()):
        cdf = preds[preds["comparator"] == comp]
        for k in sorted(cdf["messages_per_side"].unique()):
            kdf = cdf[cdf["messages_per_side"] == k]
            for neg in NEGS:
                if neg == "negative_cross_register":
                    negs = kdf[
                        (kdf["stratum"] == "negative_random") & kdf["registers"].isin(CROSS_REG)
                    ]
                else:
                    negs = kdf[kdf["stratum"] == neg]
                row: dict[str, Any] = {
                    "comparator": comp,
                    "k": int(k),
                    "negatives": neg,
                    "n_negative_pairs": len(negs),
                    "negative_score_mean": float(negs["score"].mean()) if len(negs) else None,
                }
                for g, sel in pos_groups.items():
                    pos = kdf[sel(kdf)]
                    ps = _pairset(pd.concat([pos, negs]), f"k={k}|pos={g}|neg={neg}")
                    row[g] = {
                        "n_positive_pairs": len(pos),
                        "positive_score_mean": float(pos["score"].mean()) if len(pos) else None,
                        "positive_score_median": float(pos["score"].median()) if len(pos) else None,
                        "roc_auc": _rec(
                            author_grouped_bootstrap(
                                ps, roc_auc, n_resamples=n_resamples, seed=seed
                            )
                        ),
                        "eer": _rec(eer(ps)),
                        "tpr_at_fpr_0p05": _rec(
                            author_grouped_bootstrap(
                                ps,
                                lambda p: tpr_at_fpr(p, 0.05),
                                n_resamples=n_resamples,
                                seed=seed,
                            )
                        ),
                    }
                cross = kdf[pos_groups["cross_register"](kdf)]
                same = kdf[pos_groups["same_register"](kdf)]
                both = _pairset(pd.concat([cross, same, negs]), f"k={k}|cross-same|neg={neg}")
                row["roc_auc_cross_minus_same"] = _rec(
                    author_grouped_bootstrap(
                        both,
                        _diff_fn(set(cross["pair_id"]), set(same["pair_id"])),
                        n_resamples=n_resamples,
                        seed=seed,
                    )
                )
                out.append(row)
    return {
        "analysis": "x7_persona_shift",
        "run_id": run_dir.name,
        "predictions_sha256": sha256_file(preds_path),
        "pair_manifest_hash": pm["manifest_hash"],
        "pair_flags_sha256": sha256_file(flags_path),
        "bootstrap": {"n_resamples": n_resamples, "seed": seed, "method": "author-grouped"},
        "note": "oracle thresholds on val (exploratory); scores are uncalibrated similarity",
        "rows": out,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("run_dir", type=Path)
    ap.add_argument("--pairs", type=Path, required=True)
    ap.add_argument("--flags", type=Path, required=True, help="pairflags-*.json (x7_confounds)")
    ap.add_argument("--out", type=Path, default=Path("artifacts/analyses/x7_persona_shift"))
    ap.add_argument("--n-resamples", type=int, default=1000)
    ap.add_argument("--seed", type=int, default=0)
    args = ap.parse_args()
    res = analyze(args.run_dir, args.pairs, args.flags, args.n_resamples, args.seed)
    args.out.mkdir(parents=True, exist_ok=True)
    path = args.out / f"{args.run_dir.name}.json"
    path.write_text(json.dumps(res, indent=1, sort_keys=True) + "\n")
    print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
