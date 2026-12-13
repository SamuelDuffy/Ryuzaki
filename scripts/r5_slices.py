"""R5 per-size slices: within one (k, q) size cell raw LUAR cosine needs no size calibration,
so the residualized score vs LUAR comparison is fair there. VAL primary pairs only.
Writes artifacts/analyses/r5_residualized/<name>/slices.json.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd
from textstyle_core.schemas.provenance import MetricRecord
from textstyle_eval.artifacts.io import write_checksums, write_json
from textstyle_eval.metrics import PairSet, paired_bootstrap, tpr_at_fpr
from textstyle_eval.metrics.ranking import roc_auc

sys.path.insert(0, str(Path(__file__).parent))
from r5_residualized import N_BOOT, pairset, rec


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--name", required=True)
    ap.add_argument("--artifacts", type=Path, default=Path("artifacts"))
    args = ap.parse_args()
    out = args.artifacts / "analyses" / "r5_residualized" / args.name
    df = pd.read_parquet(out / "scores.parquet").merge(
        pd.read_parquet(out / "controls_scores.parquet"), on="pair_id"
    )
    v = df[df["split"] == "val"]
    v = v[
        ((v["questioned_size"] == -1) | (v["questioned_size"] >= 5))
        & ((v["label"] == 1) | (v["stratum"] == "negative_same_topic"))
    ]

    def tpr5(p: PairSet) -> MetricRecord:
        return tpr_at_fpr(p, 0.05)

    res = {}
    for (k, q), sub in v.groupby(["messages_per_side", "questioned_size"]):
        sub = sub.sort_values("pair_id").reset_index(drop=True)
        name = f"k{k}" + ("" if q == -1 else f"vs{q}")
        cell = {
            c: {
                "tpr5": rec(tpr5(pairset(sub, c, name))),
                "auc": rec(roc_auc(pairset(sub, c, name))),
            }
            for c in ("luar_cos", "I_lr", "S_I_lr_mlp", "C_luar_mlp")
        }
        cell["S_I_lr_mlp_minus_luar_cos_tpr5"] = rec(
            paired_bootstrap(
                pairset(sub, "S_I_lr_mlp", name),
                pairset(sub, "luar_cos", name),
                tpr5,
                n_resamples=N_BOOT,
                seed=0,
            )
        )
        res[name] = cell
        print(
            name,
            len(sub),
            {
                c: round(cell[c]["tpr5"]["value"] or -1, 3)
                for c in ("luar_cos", "I_lr", "S_I_lr_mlp", "C_luar_mlp")
            },
            {
                x: cell["S_I_lr_mlp_minus_luar_cos_tpr5"][x]
                for x in ("value", "ci_lower", "ci_upper")
            },
        )
    write_json(out / "slices.json", res)
    write_checksums(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
