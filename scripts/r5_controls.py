"""R5 controls: is the residualized score's gain over raw LUAR cosine due to the interpretable
part, or just to a supervised in-domain head on LUAR pair features?

Same inputs and TRAIN pairs as scripts/r5_residualized.py; adds (all fit on TRAIN only):
- C_luar_mlp / C_luar_ridge: predict y in {-1,+1} from LUAR pair features alone (no s_I);
- C_luar_size_lr: logistic regression on [cos, log k, log q, cos*log k, cos*log q]
  (a size-aware calibration of cosine, like the deployed per-size LR features);
- C_fuse_lr: logistic regression on [cos, I_lr] (simple 2-score fusion; I_lr cross-fitted).
Paired author-grouped bootstrap on the VAL primary population (questioned>=5, positives vs
same-topic negatives). Writes artifacts/analyses/r5_residualized/<name>/controls.json.
"""

from __future__ import annotations

import argparse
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
from textstyle_eval.metrics.bootstrap import author_grouped_bootstrap
from textstyle_eval.metrics.ranking import roc_auc

sys.path.insert(0, str(Path(__file__).parent))
from r5_residualized import N_BOOT, pairset, rec


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("features", type=Path)
    ap.add_argument("--name", required=True)
    ap.add_argument("--artifacts", type=Path, default=Path("artifacts"))
    args = ap.parse_args()
    out = args.artifacts / "analyses" / "r5_residualized" / args.name
    df = pd.read_parquet(out / "scores.parquet")
    z = np.load(args.features / "features.npz")
    assert (z["pair_id"] == df["pair_id"].to_numpy()).all()
    ea, eb = z["emb_a"].astype(np.float64), z["emb_b"].astype(np.float64)
    ea /= np.linalg.norm(ea, axis=1, keepdims=True)
    eb /= np.linalg.norm(eb, axis=1, keepdims=True)
    cos = np.sum(ea * eb, axis=1)
    lf = np.hstack([ea * eb, np.abs(ea - eb), cos[:, None]])
    y = np.where(df["label"].to_numpy() == 1, 1.0, -1.0)
    lab = df["label"].to_numpy()
    tr = (df["split"] == "train").to_numpy()
    k = np.log(df["messages_per_side"].to_numpy(float))
    qs = df["questioned_size"].to_numpy(float)
    q = np.log(np.where(qs < 0, df["messages_per_side"].to_numpy(float), qs))

    sc = StandardScaler().fit(lf[tr])
    xs = sc.transform(lf)
    for name, model in (
        (
            "C_luar_mlp",
            MLPRegressor(
                hidden_layer_sizes=(256,),
                alpha=1e-3,
                early_stopping=True,
                validation_fraction=0.1,
                max_iter=300,
                random_state=0,
            ),
        ),
        ("C_luar_ridge", Ridge(alpha=10.0)),
    ):
        model.fit(xs[tr], y[tr])
        df[name] = model.predict(xs)
    xsz = np.column_stack([cos, k, q, cos * k, cos * q])
    df["C_luar_size_lr"] = (
        LogisticRegression(max_iter=5000).fit(xsz[tr], lab[tr]).decision_function(xsz)
    )
    ilr = df["I_lr"].to_numpy()
    okf = tr & np.isfinite(ilr)
    xf = np.column_stack([cos, np.nan_to_num(ilr)])
    df["C_fuse_lr"] = LogisticRegression(max_iter=5000).fit(xf[okf], lab[okf]).decision_function(xf)

    v = df[df["split"] == "val"]
    gate = (v["questioned_size"] == -1) | (v["questioned_size"] >= 5)
    prim = v[gate & ((v["label"] == 1) | (v["stratum"] == "negative_same_topic"))]
    prim = prim.sort_values("pair_id").reset_index(drop=True)

    def tpr5(p: PairSet) -> MetricRecord:
        return tpr_at_fpr(p, 0.05)

    controls = ["C_luar_mlp", "C_luar_ridge", "C_luar_size_lr", "C_fuse_lr"]
    res: dict[str, Any] = {
        "scores_parquet_sha256": sha256_file(out / "scores.parquet"),
        "controls": {},
    }
    for c in controls:
        ps = pairset(prim, c, "primary")
        res["controls"][c] = {
            "tpr_at_fpr_0p05": rec(author_grouped_bootstrap(ps, tpr5, n_resamples=N_BOOT, seed=0)),
            "roc_auc_primary": rec(
                author_grouped_bootstrap(ps, roc_auc, n_resamples=N_BOOT, seed=0)
            ),
            "tpr5_minus_luar_cos": rec(
                paired_bootstrap(
                    ps, pairset(prim, "luar_cos", "primary"), tpr5, n_resamples=N_BOOT, seed=0
                )
            ),
        }
    res["residualized_minus_control"] = {}
    for s in ("S_I_lr_mlp", "S_I_lr_ridge", "S_I_cos_mlp"):
        for c in controls:
            r = paired_bootstrap(
                pairset(prim, s, "primary"),
                pairset(prim, c, "primary"),
                tpr5,
                n_resamples=N_BOOT,
                seed=0,
            )
            res["residualized_minus_control"][f"{s}-{c}"] = rec(r)
    write_json(out / "controls.json", res)
    df[["pair_id", *controls]].to_parquet(out / "controls_scores.parquet", index=False)
    write_checksums(out)
    for c in controls:
        m = res["controls"][c]
        print(
            c,
            round(m["tpr_at_fpr_0p05"]["value"], 3),
            m["tpr_at_fpr_0p05"]["ci_lower"],
            m["tpr_at_fpr_0p05"]["ci_upper"],
            "auc",
            round(m["roc_auc_primary"]["value"], 3),
        )
    for kk, r in res["residualized_minus_control"].items():
        print(kk, round(r["value"], 3), round(r["ci_lower"], 3), round(r["ci_upper"], 3))
    return 0


if __name__ == "__main__":
    sys.exit(main())
