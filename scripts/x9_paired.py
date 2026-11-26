"""X9 rule-8 check: paired bootstrap of top-1 (trained fusion minus STAR, and any pair) per cell.

    uv run python scripts/x9_paired.py artifacts/analyses/x9_closed_set-<hash> [--a A --b B]

Writes <dir>/paired_<a>_vs_<b>.json from episodes.parquet (one episode per target editor, so
resampling episodes is author-grouped by target).
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from textstyle_eval.artifacts.io import sha256_file, write_json


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("dir", type=Path)
    ap.add_argument("--a", default="fusion_lr")
    ap.add_argument("--b", default="E3")
    ap.add_argument("--n", type=int, default=2000)
    args = ap.parse_args()
    src = args.dir / "episodes.parquet"
    ep = pd.read_parquet(src)
    ep = ep[ep.split == "val"]
    rng = np.random.default_rng(0)
    rows: list[dict[str, Any]] = []
    for (q, dk, cond), g in ep.groupby(["q", "distractors", "condition"]):
        a = (g[f"rank_{args.a}"] == 1).to_numpy(float)
        b = (g[f"rank_{args.b}"] == 1).to_numpy(float)
        d: np.ndarray[Any, Any] = a - b
        boot: np.ndarray[Any, Any] = d[rng.integers(0, len(d), (args.n, len(d)))].mean(axis=1)
        rows.append(
            {
                "q": int(str(q)),
                "distractors": dk,
                "condition": cond,
                "n_targets": len(d),
                f"top1_{args.a}": float(a.mean()),
                f"top1_{args.b}": float(b.mean()),
                "diff": float(d.mean()),
                "diff_ci95": [float(np.quantile(boot, 0.025)), float(np.quantile(boot, 0.975))],
            }
        )
    out = args.dir / f"paired_{args.a}_vs_{args.b}.json"
    write_json(
        out,
        {
            "source": str(src),
            "source_sha256": sha256_file(src),
            "method": f"paired episode bootstrap, B={args.n}, seed 0, percentile 95%",
            "rows": rows,
        },
    )
    print(out)


if __name__ == "__main__":
    main()
