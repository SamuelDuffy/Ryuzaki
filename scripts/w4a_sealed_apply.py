"""W4-A: apply the FROZEN deployed profile to a run's LUAR predictions and report the result.

    uv run python scripts/w4a_sealed_apply.py --register sms \
        --run artifacts/runs/w4a_sealed_sms-<id> --profile data/models/profile-luar-4ca64b1d.pkl

Uses exactly the deployed code path: the profile's fitted LR mapping
(FittedPolicy.log10_lr), its thresholds and minimum sizes, and the case-validation table
builder (textstyle_eval.case_validation). Nothing is fitted here. On a SEALED_TEST run this is
the final, one-time estimate; any change to the profile afterwards makes it stale.

Reported (gated pairs, >= the profile's minimum questioned messages):
- PRIMARY (CLAUDE.md, predeclared): TPR at FPR <= 5% of the calibrated LR against the hardest
  available different-author stratum (forum: same topic; email: same conversation; sms/irc:
  length-matched), all positives; author-grouped bootstrap CI. 1% as exploratory.
- ROC-AUC and Cllr over all gated pairs.
- Decision outcomes per known x questioned condition (SUPPORTS / no conclusion /
  INCONSISTENT, misleading LR), next to the profile's validation-half estimates.
`--allow-split val` permits a dry run on a validation run (pipeline check only).
Counts and metrics only -> artifacts/analyses/w4a_apply-<register>-<split>-<hash8>/report.json.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import pickle
from pathlib import Path
from typing import Any

import pandas as pd
from textstyle_core.calibration import cllr
from textstyle_eval.artifacts.io import write_json
from textstyle_eval.case_validation import condition_tables
from textstyle_eval.metrics import PairSet, author_grouped_bootstrap, roc_auc, tpr_at_fpr

HARDEST = {
    "forum": "negative_same_topic",
    "email": "negative_same_conversation",
    "sms": "negative_length_matched",
    "irc": "negative_length_matched",
}


def _ps(df: pd.DataFrame, name: str) -> PairSet:
    return PairSet.from_arrays(
        df.llr.to_numpy(),
        df.label.to_numpy(),
        df.author_a.to_numpy(),
        df.author_b.to_numpy(),
        score_semantics="calibrated_log10_likelihood_ratio",
        slice=name,
    )


def _boot(p: PairSet, fn: Any) -> dict[str, Any]:
    r = author_grouped_bootstrap(p, fn, n_resamples=1000, seed=0)
    return {
        "value": r.value,
        "ci": [r.ci_lower, r.ci_upper],
        "status": r.result_status,
        "n_authors": p.n_authors,
        "n_pairs": p.n_pairs,
        "warnings": r.warnings,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--register", required=True, choices=sorted(HARDEST))
    ap.add_argument("--run", type=Path, required=True)
    ap.add_argument("--profile", type=Path, required=True)
    ap.add_argument("--allow-split", default="test", choices=["test", "val"])
    ap.add_argument("--out", type=Path, default=Path("artifacts/analyses"))
    a = ap.parse_args()
    manifest = json.loads((a.run / "manifest.json").read_text())
    pred = pd.read_parquet(a.run / "predictions.parquet")
    split = str(pred.split.iloc[0])
    if set(pred.split) != {a.allow_split}:
        raise SystemExit(
            f"run has split(s) {sorted(set(pred.split))}; --allow-split {a.allow_split}"
        )
    if split == "test" and manifest.get("run_category") != "SEALED_TEST":
        raise SystemExit("test predictions outside a SEALED_TEST run")
    with a.profile.open("rb") as f:
        bundle = pickle.load(f)  # our own frozen artifact
    pol = bundle["policies"][a.register]
    fitted, policy = pol["fitted"], pol["fitted"].policy
    df = pred[pred.comparator == "E2"].copy()
    df["k"] = df.messages_per_side.astype(int)
    df["q"] = df.questioned_size.fillna(df.messages_per_side).astype(int)
    kmin, kmax = pol["size_range"]["known"]
    _, qmax = pol["size_range"]["questioned"]
    gated = df[
        (df.q >= policy.min_questioned_messages)
        & (df.k >= kmin)
        & (df.k <= kmax)
        & (df.q <= qmax)
        & df.raw_score.notna()
    ].copy()
    gated["llr"] = [
        fitted.log10_lr({"E2": float(s)}, int(k), int(q))
        for s, k, q in zip(gated.raw_score, gated.k, gated.q, strict=True)
    ]
    hard = gated[(gated.label == 1) | (gated.stratum == HARDEST[a.register])]
    primary = _ps(hard, f"primary:{HARDEST[a.register]}")
    allp = _ps(gated, "all_gated")
    tables = condition_tables(
        gated.assign(score=gated.llr),
        support_log10_lr=policy.support_log10_lr,
        inconsistent_log10_lr=policy.inconsistent_log10_lr,
        min_questioned_messages=policy.min_questioned_messages,
        register=a.register,
        population=policy.population,
        run_id=a.run.name,
    )
    val_tables = {
        (t["condition_known_messages"], t["condition_questioned_messages"]): t
        for t in pol.get("case_validation") or []
    }
    conditions: list[dict[str, Any]] = []
    for t in tables:
        key = (t["condition_known_messages"], t["condition_questioned_messages"])
        v = val_tables.get(key)
        conditions.append(
            {
                "condition": f"{key[0]}x{key[1]}",
                "this_run": {k: t[k] for k in ("same_author", "different_author", "cllr")},
                "validation_estimate": None
                if v is None
                else {k: v[k] for k in ("same_author", "different_author", "cllr")},
            }
        )
    y = gated.label.to_numpy()
    report = {
        "register": a.register,
        "run": a.run.name,
        "run_category": manifest.get("run_category"),
        "split": split,
        "profile": a.profile.name,
        "thresholds": {
            "support_log10_lr": policy.support_log10_lr,
            "inconsistent_log10_lr": policy.inconsistent_log10_lr,
            "min_questioned_messages": policy.min_questioned_messages,
        },
        "calibration_population": policy.population,
        "n_gated_pairs": len(gated),
        "n_gated_authors": allp.n_authors,
        "primary": {
            "metric": "TPR at FPR <= 5% of calibrated log10 LR",
            "negatives": HARDEST[a.register],
            "tpr_at_fpr_0p05": _boot(primary, lambda p: tpr_at_fpr(p, 0.05)),
            "tpr_at_fpr_0p01_exploratory": _boot(primary, lambda p: tpr_at_fpr(p, 0.01)),
        },
        "roc_auc_all_gated": _boot(allp, roc_auc),
        "cllr_all_gated": float(cllr(gated.llr.to_numpy(), y))
        if (y == 1).sum() >= 2 and (y == 0).sum() >= 2
        else None,
        "conditions": conditions,
    }
    h = hashlib.sha256(json.dumps(report, sort_keys=True, default=str).encode()).hexdigest()[:8]
    dest = a.out / f"w4a_apply-{a.register}-{split}-{h}"
    dest.mkdir(parents=True, exist_ok=True)
    write_json(dest / "report.json", report)
    print(dest)
    p = report["primary"]["tpr_at_fpr_0p05"]
    auc, c_llr = report["roc_auc_all_gated"]["value"], report["cllr_all_gated"]
    print(f"{a.register} [{split}] primary TPR@5% = {p['value']} CI {p['ci']}")
    print(f"  primary set: {p['n_authors']} authors, {p['n_pairs']} pairs")
    print(f"  all gated: {report['n_gated_pairs']} pairs; AUC {auc}; Cllr {c_llr}")

    def frac(r: dict[str, Any]) -> str:
        return f"{r['numerator']}/{r['denominator']}"

    for c in conditions:
        s, d = c["this_run"]["same_author"], c["this_run"]["different_author"]
        print(
            f"  {c['condition']:6s} false SUPPORTS {frac(d['supports'])}"
            f"  true SUPPORTS {frac(s['supports'])}"
            f"  false INCONSISTENT {frac(s['inconsistent'])}"
        )


if __name__ == "__main__":
    main()
