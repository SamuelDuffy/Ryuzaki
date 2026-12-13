"""I4 step 2: fused (LUAR + LambdaG) vs LUAR alone on the larger email set. Plan:
docs/notes/I4-plan.md (predeclared). Same fitting and metrics code as R6
(`scripts/r6_lambdag_analyze.py`): Platt for each system, logistic fusion + Platt, all fitted
on the CALIBRATION half; every number from the EVALUATION half; author-grouped (people)
bootstrap CIs, paired author-grouped bootstrap for fused - LUAR (1000 resamples, seed 0).

    uv run python scripts/i4_analyze.py artifacts/analyses/i4_scores-<h>
-> artifacts/analyses/i4_compare-<hash8>/{report.json, checksums.sha256}. No text.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pandas as pd
from textstyle_core.calibration import cllr_min
from textstyle_eval.artifacts.io import sha256_file, write_checksums, write_json
from textstyle_eval.metrics import author_grouped_bootstrap, paired_bootstrap, roc_auc, tpr_at_fpr

N_RES = 1000
SEED = 0
SYSTEMS = ("luar", "lambdag", "fused")
SEM = "calibrated_log10_likelihood_ratio"


def _r6() -> Any:
    path = Path(__file__).with_name("r6_lambdag_analyze.py")
    spec = importlib.util.spec_from_file_location("r6_lambdag_analyze", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["r6_lambdag_analyze"] = mod
    spec.loader.exec_module(mod)
    return mod


def _counts(d: pd.DataFrame) -> dict[str, int]:
    pos, neg = d[d.label == 1], d[d.label == 0]
    return {
        "n_pairs": len(d),
        "n_positive_pairs": len(pos),
        "n_negative_pairs": len(neg),
        "n_people": len(set(d.author_a) | set(d.author_b)),
        "n_people_in_positives": len(set(pos.author_a)),
        "n_people_in_negatives": len(set(neg.author_a) | set(neg.author_b)),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("score_dir", type=Path)
    ap.add_argument("--artifacts", type=Path, default=Path("artifacts"))
    args = ap.parse_args()
    r6 = _r6()
    df = pd.read_parquet(args.score_dir / "scores.parquet")
    if set(df.stratum) - {"positive_same_topic", "positive_cross_topic", "negative_same_topic"}:
        raise SystemExit("unexpected stratum")
    cal, ev = df[df.half == 0], df[df.half == 1]
    if (set(cal.author_a) | set(cal.author_b)) & (set(ev.author_a) | set(ev.author_b)):
        raise SystemExit("a person is in both halves")
    ev = r6._fit_cell(cal, ev, "asf (I4)")
    systems: dict[str, Any] = {}
    neg_people = _counts(ev)["n_people_in_negatives"]
    for s in SYSTEMS:
        p = r6._ps(ev, s, SEM, f"i4:25x5:same_project:{s}")
        ent: dict[str, Any] = {
            "roc_auc": r6._ci(author_grouped_bootstrap(p, roc_auc, n_resamples=N_RES, seed=SEED)),
            "tpr_at_fpr_0_05": r6._ci(
                author_grouped_bootstrap(p, r6.tpr5, n_resamples=N_RES, seed=SEED)
            ),
            "cllr": r6._ci(
                author_grouped_bootstrap(p, r6.cllr_metric, n_resamples=N_RES, seed=SEED)
            ),
            "cllr_min": cllr_min(p.scores, p.labels.astype(int)),
        }
        if neg_people >= 100:  # predeclared: exploratory only

            def tpr1(x: Any) -> Any:
                return tpr_at_fpr(x, 0.01)

            ent["tpr_at_fpr_0_01_exploratory"] = r6._ci(
                author_grouped_bootstrap(p, tpr1, n_resamples=N_RES, seed=SEED)
            )
        systems[s] = ent
    pf = r6._ps(ev, "fused", SEM, "fused")
    pl = r6._ps(ev, "luar", SEM, "luar")
    diff = {
        "tpr_at_fpr_0_05": r6._ci(paired_bootstrap(pf, pl, r6.tpr5, n_resamples=N_RES, seed=SEED)),
        "cllr": r6._ci(paired_bootstrap(pf, pl, r6.cllr_metric, n_resamples=N_RES, seed=SEED)),
    }
    d, c = diff["tpr_at_fpr_0_05"], diff["cllr"]
    beats = d["ci_lower"] is not None and d["ci_lower"] > 0
    cllr_worse = c["ci_lower"] is not None and c["ci_lower"] > 0
    decision = {
        "rule": "recommend fusion for technical email only if paired CI of fused - LUAR on TPR "
        "at FPR <= 5% has lower bound > 0 and the paired Cllr CI is not entirely above 0; "
        "otherwise keep LUAR alone (rule 8)",
        "fused_minus_luar_tpr5_ci_lower_above_0": beats,
        "fused_minus_luar_cllr_ci_entirely_above_0": cllr_worse,
        "recommend_fusion_for_email": bool(beats and not cllr_worse),
    }
    meta = json.loads((args.score_dir / "meta.json").read_text())
    report = {
        "plan": "docs/notes/I4-plan.md",
        "score_dir": args.score_dir.name,
        "scores_sha256": sha256_file(args.score_dir / "scores.parquet"),
        "cell": "25 known x 5 questioned messages; positives vs same-project negatives",
        "score_semantics": "every system calibrated to log10 LR on the calibration half; raw "
        "inputs are uncalibrated (LUAR cosine, lambdaG)",
        "calibration_half": _counts(cal),
        "evaluation_half": _counts(ev),
        "fusion_coefficients_standardized": ev.attrs["fusion_coefficients"],
        "spearman_luar_lambdag_eval": float(
            ev[["luar_raw", "lambdag_raw"]].rank().corr().iloc[0, 1]
        ),
        "median_questioned_tokens_posnoise": float(df.questioned_tokens.median()),
        "systems": systems,
        "fused_minus_luar": diff,
        "decision": decision,
        "lambdag_r": meta["spec"]["lambdag"]["r"],
        "lambdag_timing": meta["timing"],
        "n_resamples": N_RES,
        "seed": SEED,
    }
    h = hashlib.sha256(report["scores_sha256"].encode()).hexdigest()[:8]
    out = args.artifacts / "analyses" / f"i4_compare-{h}"
    out.mkdir(parents=True, exist_ok=True)
    write_json(out / "report.json", report)
    write_checksums(out)
    print(json.dumps({k: report[k] for k in ("evaluation_half", "fused_minus_luar", "decision")}))
    print(
        json.dumps({s: {k: v for k, v in e.items() if k != "cllr_min"} for s, e in systems.items()})
    )
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
