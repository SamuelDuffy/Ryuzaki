"""W3-A rule 8: paired author-grouped bootstrap of Cllr (default) or TPR at FPR <= 5%
(--metric tpr5, the predeclared primary metric's form), fused LR run A minus run B.

Both inputs are run_fusion.py outputs on the SAME val run (same eval-half pairs, comparator
"F" = calibrated log10 LR). Cllr is lower-is-better, so a CI entirely below 0 means A is better.
Writes artifacts/comparisons/w3a-cllr-<hash>/{comparison.json, checksums.sha256}.

uv run python scripts/w3a_paired_cllr.py RUN_A RUN_B
"""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

import numpy as np
import pandas as pd
from textstyle_core.calibration import cllr
from textstyle_core.schemas import MetricRecord
from textstyle_eval.artifacts.io import canonical_json, sha256_file, write_checksums, write_json
from textstyle_eval.metrics import PairSet, paired_bootstrap, tpr_at_fpr
from textstyle_eval.metrics._pairs import make_record


def cllr_metric(p: PairSet) -> MetricRecord:
    n_pos, n_neg = int(p.labels.sum()), int((~p.labels).sum())
    problems = [] if n_pos >= 2 and n_neg >= 2 else ["fewer than 2 pairs per class"]
    value = None if problems else cllr(p.scores, p.labels.astype(int))
    return make_record(
        p,
        metric_id="cllr",
        human_title="Cllr (log-likelihood-ratio cost, bits)",
        direction="lower_is_better",
        defined_at="w3a_paired_cllr.cllr_metric",
        value=value,
        problems=problems,
    )


def _pairset(df: pd.DataFrame, name: str) -> PairSet:
    return PairSet.from_arrays(
        df["score"].to_numpy(float),
        df["label"].to_numpy(int),
        df["author_a"].to_numpy(str),
        df["author_b"].to_numpy(str),
        score_semantics="calibrated_log10_likelihood_ratio",
        slice=name,
        pair_ids=df["pair_id"].to_numpy(str),
    )


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("run_a", type=Path)
    ap.add_argument("run_b", type=Path)
    ap.add_argument("--min-questioned", type=int, default=5)
    ap.add_argument("--n-resamples", type=int, default=1000)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--metric", choices=["cllr", "tpr5"], default="cllr")
    ap.add_argument("--artifacts", type=Path, default=Path("artifacts"))
    args = ap.parse_args()
    a, b = (
        pd.read_parquet(r / "predictions.parquet").sort_values("pair_id")
        for r in (args.run_a, args.run_b)
    )
    if not np.array_equal(a["pair_id"].to_numpy(), b["pair_id"].to_numpy()):
        raise ValueError("runs do not hold identical pairs")
    q = a["questioned_size"].fillna(a["messages_per_side"]).to_numpy()
    masks = {
        "all": np.ones(len(a), bool),
        f"questioned>={args.min_questioned}": q >= args.min_questioned,
    }
    spec = {
        "version": "1",
        "metric": args.metric,
        "inputs": [
            {"run_id": r.name, "predictions_sha256": sha256_file(r / "predictions.parquet")}
            for r in (args.run_a, args.run_b)
        ],
        "slices": sorted(masks),
        "n_resamples": args.n_resamples,
        "seed": args.seed,
    }
    metric_fn = cllr_metric if args.metric == "cllr" else (lambda p: tpr_at_fpr(p, 0.05))
    cid = f"w3a-{args.metric}-" + hashlib.sha256(canonical_json(spec).encode()).hexdigest()[:12]
    out = args.artifacts / "comparisons" / cid
    if out.exists():
        raise FileExistsError(f"{out} exists")
    rows = []
    for name, m in masks.items():
        pa, pb = _pairset(a[m], name), _pairset(b[m], name)
        rec = paired_bootstrap(pa, pb, metric_fn, n_resamples=args.n_resamples, seed=args.seed)
        va, vb = metric_fn(pa).value, metric_fn(pb).value
        rows.append(
            {
                "slice": name,
                f"{args.metric}_a": va,
                f"{args.metric}_b": vb,
                "record": rec.model_dump(),
            }
        )
        print(
            f"{name}: A {va:.3f} B {vb:.3f} "
            f"A-B {rec.value:+.4f} CI [{rec.ci_lower}, {rec.ci_upper}] authors {rec.n_authors} "
            f"{rec.warnings}"
        )
    out.mkdir(parents=True)
    write_json(out / "comparison.json", {"comparison_id": cid, "spec": spec, "results": rows})
    write_checksums(out)
    print(f"comparison: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
