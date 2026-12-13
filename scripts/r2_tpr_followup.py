"""R2 follow-up: paired author-grouped bootstrap of the project primary (TPR at FPR <= 5%) for
each calibrator minus (a) Platt, on the same cross-fitted validation LRs as
r2_calibration_compare.py. Negatives: same-topic different-author where the register has that
stratum (forum); elsewhere all different-author negatives (labelled exploratory: the
predeclared primary is unavailable there). Output: artifacts/analyses/r2_tpr-<hash>/.

OMP_NUM_THREADS=2 uv run python scripts/r2_tpr_followup.py
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from textstyle_eval.artifacts.compute import by_unit
from textstyle_eval.artifacts.io import canonical_json, write_checksums, write_json
from textstyle_eval.fusion_run import _features, _wide, fit_policy
from textstyle_eval.metrics import PairSet, paired_bootstrap, tpr_at_fpr

sys.path.insert(0, str(Path(__file__).parent))
from build_profile import POLICY_KW, REGISTERS
from r2_calibration_compare import MIN_Q, RUNS, SNORM_RUN, _cond, _fit_apply

B, SEED = 1000, 0


def main() -> int:
    spec: dict[str, Any] = {
        "version": "1",
        "B": B,
        "seed": SEED,
        "min_questioned": MIN_Q,
        "registers": sorted(REGISTERS),
        "metric": "tpr_at_fpr_0.05",
    }
    out_reg: dict[str, Any] = {}
    for reg, (train, val, population, _ref) in REGISTERS.items():
        fp = fit_policy(RUNS / train, RUNS / val, ["E2"], population=population, **POLICY_KW)
        halves = [fp.cal_half.copy(), fp.eval_half.copy()]
        snorm = reg in SNORM_RUN
        if snorm:
            sn = _wide(
                pd.read_parquet(RUNS / SNORM_RUN[reg] / "predictions.parquet"), ["E2", "E2sn"]
            )
            for h in halves:
                h["E2sn"] = sn.loc[h.index, "E2sn"].to_numpy()
        s = [fp.fusion.score(_features(h, ["E2"], True)[0]) for h in halves]
        parts = [
            (halves[j], _fit_apply(halves[i], s[i], halves[j], s[j], snorm))
            for i, j in ((0, 1), (1, 0))
        ]
        df = pd.concat([p[0] for p in parts])
        lrs = {m: np.concatenate([p[1][m] for p in parts]) for m in parts[0][1]}
        _, q = _cond(df)
        y = df["label"].to_numpy(int)
        st = df["stratum"].to_numpy(str)
        same_topic = bool((st == "negative_same_topic").any())
        keep = (q >= MIN_Q) & ((y == 1) | ((st == "negative_same_topic") if same_topic else True))
        u = by_unit(df)
        a, b = u["author_a"].to_numpy(str)[keep], u["author_b"].to_numpy(str)[keep]
        sl = "pos_vs_same_topic_neg" if same_topic else "pos_vs_all_neg_exploratory"
        ps = {
            m: PairSet.from_arrays(
                v[keep],
                y[keep],
                a,
                b,
                score_semantics="calibrated_log10_likelihood_ratio",
                slice=sl,
                pair_ids=df.index.to_numpy(str)[keep],
            )
            for m, v in lrs.items()
        }
        rows: dict[str, Any] = {
            "negatives": sl,
            "n_authors": ps["a_platt"].n_authors,
            "n_pos": ps["a_platt"].n_pos,
            "n_neg": ps["a_platt"].n_neg,
            "methods": {},
        }
        for m, p in ps.items():
            rows["methods"][m] = {"tpr": tpr_at_fpr(p, 0.05).value}
            if m != "a_platt":
                rec = paired_bootstrap(
                    p, ps["a_platt"], lambda x: tpr_at_fpr(x, 0.05), n_resamples=B, seed=SEED
                )
                rows["methods"][m]["diff_vs_a"] = {
                    "value": rec.value,
                    "ci_lower": rec.ci_lower,
                    "ci_upper": rec.ci_upper,
                    "status": rec.result_status,
                    "warnings": rec.warnings,
                }
        out_reg[reg] = rows
        print(
            reg,
            sl,
            {
                m: (
                    r["tpr"],
                    r.get("diff_vs_a", {}).get("ci_lower"),
                    r.get("diff_vs_a", {}).get("ci_upper"),
                )
                for m, r in rows["methods"].items()
            },
        )
    aid = "r2_tpr-" + hashlib.sha256(canonical_json(spec).encode()).hexdigest()[:8]
    out = Path("artifacts/analyses") / aid
    out.mkdir(parents=True, exist_ok=False)
    write_json(out / "report.json", {"analysis_id": aid, "spec": spec, "registers": out_reg})
    write_checksums(out)
    print("analysis:", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
