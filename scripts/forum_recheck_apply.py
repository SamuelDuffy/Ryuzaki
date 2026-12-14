"""Forum re-check: apply a FROZEN profile's forum route and report the predeclared metrics
(experiments/notes/forum-recheck-plan.md, sections 6-7). Nothing is fitted here.

    # fresh test run (SEALED_TEST): gated and scored exactly as scripts/w4a_sealed_apply.py
    uv run python scripts/forum_recheck_apply.py fresh_test --run artifacts/runs/<run> \
        --profile data/models/profile-luar-<h>.pkl --label <name> [--verdict]
    # validation: a reference fusion run's evaluation half (its own calibrated log10 LRs)
    uv run python scripts/forum_recheck_apply.py reference --run artifacts/runs/<fusion run> \
        --profile data/models/profile-luar-<h>.pkl --label <name>

Per known x questioned condition: same-author SUPPORTS (all positives and per positive
stratum) and false SUPPORTS (all different-author pairs and per negative stratum, including
negative_same_conversation), with pair and DISTINCT-AUTHOR denominators and the deployed
tables' own author-grouped bootstrap CIs (case_validation; Clopper-Pearson at 0/n and n/n).
The decision rule (plan section 7) is evaluated on every population; `--verdict` marks the one
it is judged on. Counts and metrics only -> artifacts/analyses/forum_recheck-<label>-<hash8>/.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import pickle
from pathlib import Path
from typing import Any

import pandas as pd
from textstyle_api.scoring_wiring import choose_route
from textstyle_eval.artifacts.io import sha256_file, write_checksums, write_json
from textstyle_eval.case_validation import _outcomes
from textstyle_eval.metrics import PairSet, author_grouped_bootstrap, roc_auc, tpr_at_fpr

REGISTER = "forum"
CONDITIONS = ((10, 5), (10, 10), (25, 5), (25, 25))
MAX_FALSE_SUPPORTS_UPPER = 0.05
MIN_AUTHORS = 30  # R7/T08 minimum; a cell below it cannot show the bound and fails
NEG_STRATA = (
    "negative_random",
    "negative_same_topic",
    "negative_length_matched",
    "negative_same_conversation",
)
POS_STRATA = ("positive_same_topic", "positive_cross_topic")


def _ps(df: pd.DataFrame, name: str) -> PairSet:
    return PairSet.from_arrays(
        df.llr.to_numpy(),
        df.label.to_numpy(),
        df.author_a.to_numpy(),
        df.author_b.to_numpy(),
        score_semantics="calibrated_log10_likelihood_ratio",
        slice=name,
    )


def _boot(df: pd.DataFrame, name: str, fn: Any) -> dict[str, Any]:
    if df.label.nunique() < 2:
        return {"value": None, "ci": [None, None], "status": "unavailable", "n_pairs": len(df)}
    p = _ps(df, name)
    r = author_grouped_bootstrap(p, fn, n_resamples=1000, seed=0)
    return {
        "value": r.value,
        "ci": [r.ci_lower, r.ci_upper],
        "status": r.result_status,
        "n_authors": p.n_authors,
        "n_pairs": p.n_pairs,
        "warnings": r.warnings,
    }


def _cell(df: pd.DataFrame, support: float, inconsistent: float, same: bool) -> dict[str, Any]:
    if df.empty:
        return {"n_pairs": 0, "n_authors": 0, "status": "no pairs"}
    out = _outcomes(df.assign(score=df.llr), support, inconsistent, same)
    out["status"] = "ok" if out["n_authors"] >= MIN_AUTHORS else "insufficient authors"
    return out


def _rule(cell: dict[str, Any]) -> dict[str, Any]:
    if cell.get("status") != "ok":
        return {"ci_upper": None, "passes": False, "reason": cell.get("status")}
    hi = cell["supports"]["ci_upper"]
    ok = hi is not None and hi <= MAX_FALSE_SUPPORTS_UPPER
    return {"ci_upper": hi, "passes": bool(ok), "reason": None if ok else "upper CI above 5%"}


def _fresh_frame(run: Path, pol: dict[str, Any]) -> pd.DataFrame:
    manifest = json.loads((run / "manifest.json").read_text())
    if manifest.get("run_category") != "SEALED_TEST":
        raise SystemExit("fresh_test needs a SEALED_TEST run")
    pred = pd.read_parquet(run / "predictions.parquet")
    if set(pred.split) != {"test"}:
        raise SystemExit("fresh_test run must hold test pairs only")
    df = pred[pred.comparator == "E2"].copy()
    df["k"] = df.messages_per_side.astype(int)
    df["q"] = df.questioned_size.fillna(df.messages_per_side).astype(int)
    # the route the API would take for a case of these sizes, kept only inside its calibrated
    # range (as scripts/w4a_sealed_apply.py)
    routes = [choose_route(pol, int(k), int(q)) for k, q in zip(df.k, df.q, strict=True)]
    if any(r["band"] is not None for r in routes):
        raise SystemExit("forum has no size bands; a band route here is unexpected")
    keep = []
    for r, k, q, s in zip(routes, df.k, df.q, df.raw_score, strict=True):
        (kmin, kmax), (_, qmax) = r["size_range"]["known"], r["size_range"]["questioned"]
        keep.append(
            q >= r["fitted"].policy.min_questioned_messages
            and kmin <= k <= kmax
            and q <= qmax
            and pd.notna(s)
        )
    gated = df[keep].copy()
    fitted = pol["fitted"]
    gated["llr"] = [
        fitted.log10_lr({"E2": float(s)}, int(k), int(q))
        for s, k, q in zip(gated.raw_score, gated.k, gated.q, strict=True)
    ]
    return gated


def _reference_frame(run: Path, pol: dict[str, Any]) -> pd.DataFrame:
    fusion = json.loads((run / "fusion.json").read_text())["thresholds"]
    policy = pol["fitted"].policy
    if abs(fusion["support_log10_lr"] - policy.support_log10_lr) > 1e-9 or (
        abs(fusion["inconsistent_log10_lr"] - policy.inconsistent_log10_lr) > 1e-9
    ):
        raise SystemExit(f"{run.name}: thresholds differ from the profile's forum route")
    pred = pd.read_parquet(run / "predictions.parquet")
    df = pred.assign(
        k=pred.messages_per_side.astype(int),
        q=pred.questioned_size.fillna(pred.messages_per_side).astype(int),
        llr=pred.score,
    )
    out: pd.DataFrame = df[df.q >= policy.min_questioned_messages].copy()
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("population", choices=["fresh_test", "reference"])
    ap.add_argument("--run", type=Path, required=True)
    ap.add_argument("--profile", type=Path, required=True)
    ap.add_argument("--label", required=True)
    ap.add_argument("--verdict", action="store_true", help="the plan's verdict population")
    ap.add_argument("--out", type=Path, default=Path("artifacts/analyses"))
    a = ap.parse_args()
    profile_sha = sha256_file(a.profile)
    meta_path = Path("artifacts/models") / a.profile.with_suffix(".json").name
    meta = json.loads(meta_path.read_text())
    if meta["bundle_sha256"] != profile_sha:
        raise SystemExit(f"{a.profile} does not match {meta_path}")
    with a.profile.open("rb") as f:
        bundle = pickle.load(f)  # our own profile artifact, hash-checked above
    pol = bundle["policies"][REGISTER]
    policy = pol["fitted"].policy
    support, inconsistent = policy.support_log10_lr, policy.inconsistent_log10_lr
    df = (_fresh_frame if a.population == "fresh_test" else _reference_frame)(a.run, pol)

    conditions: list[dict[str, Any]] = []
    rule_cells: list[dict[str, Any]] = []
    for k, q in CONDITIONS:
        g = df[(df.k == k) & (df.q == q)]
        pos, neg = g[g.label == 1], g[g.label == 0]
        row: dict[str, Any] = {
            "condition": f"{k}x{q}",
            "same_author": {
                "all": _cell(pos, support, inconsistent, True),
                **{
                    s: _cell(pos[pos.stratum == s], support, inconsistent, True) for s in POS_STRATA
                },
            },
            "different_author": {
                "all": _cell(neg, support, inconsistent, False),
                **{
                    s: _cell(neg[neg.stratum == s], support, inconsistent, False)
                    for s in NEG_STRATA
                },
            },
        }
        da = row["different_author"]
        row["rule"] = {
            "all_different_author": _rule(da["all"]),
            "negative_same_conversation": _rule(da["negative_same_conversation"]),
        }
        rule_cells += [
            {"condition": row["condition"], "cell": c, **r} for c, r in row["rule"].items()
        ]
        conditions.append(row)

    def hard(stratum: str) -> pd.DataFrame:
        return df[(df.label == 1) | (df.stratum == stratum)]

    report = {
        "analysis": "forum_recheck",
        "plan": "experiments/notes/forum-recheck-plan.md",
        "population": a.population,
        "label": a.label,
        "verdict_population": bool(a.verdict),
        "run": a.run.name,
        "predictions_sha256": sha256_file(a.run / "predictions.parquet"),
        "profile": a.profile.stem,
        "profile_bundle_sha256": profile_sha,
        "register": REGISTER,
        "thresholds": {
            "support_log10_lr": support,
            "inconsistent_log10_lr": inconsistent,
            "min_questioned_messages": policy.min_questioned_messages,
        },
        "calibration_population": policy.population,
        "score_semantics": "calibrated log10 LR (calibration population named above); "
        "decisions use the deployed rule with the gates off",
        "n_pairs": len(df),
        "n_authors": _ps(df, "all").n_authors,
        "conditions": conditions,
        "decision_rule": {
            "max_false_supports_upper_ci": MAX_FALSE_SUPPORTS_UPPER,
            "min_authors_per_cell": MIN_AUTHORS,
            "cells": rule_cells,
            "passes": all(c["passes"] for c in rule_cells),
        },
        "secondary": {
            "tpr_at_fpr_0p05_vs_same_topic": _boot(
                hard("negative_same_topic"), "same_topic", lambda p: tpr_at_fpr(p, 0.05)
            ),
            "tpr_at_fpr_0p01_vs_same_topic_exploratory": _boot(
                hard("negative_same_topic"), "same_topic", lambda p: tpr_at_fpr(p, 0.01)
            ),
            "tpr_at_fpr_0p05_vs_same_conversation_exploratory": _boot(
                hard("negative_same_conversation"),
                "same_conversation",
                lambda p: tpr_at_fpr(p, 0.05),
            ),
            "roc_auc_all": _boot(df, "all", roc_auc),
        },
        "labels": [
            "possible pretraining overlap (LUAR-MUD was trained on Reddit)",
            "accounts stand in for people",
        ],
    }
    h = hashlib.sha256(json.dumps(report, sort_keys=True, default=str).encode()).hexdigest()[:8]
    dest = a.out / f"forum_recheck-{a.label}-{h}"
    dest.mkdir(parents=True, exist_ok=True)
    write_json(dest / "report.json", report)
    write_checksums(dest)
    print(dest)
    print("decision rule passes:", report["decision_rule"]["passes"])
    for c in rule_cells:
        print(f"  {c['condition']} {c['cell']}: upper {c['ci_upper']} pass={c['passes']}")


if __name__ == "__main__":
    main()
