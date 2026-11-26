"""X8: per-disguise-stratum metrics for an rj_adversarial benchmark run, plus the W3-A
Reddit fusion policy applied to it (read-only reuse of the W3-A runs).

uv run python scripts/x8_strata.py artifacts/runs/<x8 run> \
    --w3a-train artifacts/runs/w3a_reddit_train-833970de-728df6a3 \
    --w3a-val artifacts/runs/w3a_reddit_val-6999bac0-728df6a3 \
    --w3a-fusion artifacts/runs/w3a_reddit_fusion_sized_q5-f20c65b4

Writes artifacts/analyses/x8_strata-<hash>/x8_strata.json (+ checksums). IDs, counts and
scores only; no text. For each comparator x (k known, q questioned) x positive stratum:
ROC-AUC (author-grouped CI), EER, TPR at FPR <= 5% (CI) against (a) all negatives and (b)
negatives whose questioned essay has the same task; plus the score distribution of each
stratum. W3-A part: the Reddit size-conditioned fusion is refit from its own component runs
(same code path as textstyle_eval.fusion_run, checked against its fusion.json), then its LR
and decision policy are applied UNCHANGED to these pairs.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from textstyle_core.calibration import ScoreCalibrator
from textstyle_core.decision import DecisionPolicy, choose_thresholds
from textstyle_core.fusion import LogisticFusion
from textstyle_eval.artifacts.io import sha256_file, write_checksums, write_json
from textstyle_eval.fusion_run import _features, _sizes, _split_val, _wide
from textstyle_eval.metrics import PairSet, author_grouped_bootstrap, eer, roc_auc, tpr_at_fpr

TASKS = ("control", "obfuscation", "imitation")


def _key(key: Any) -> tuple[Any, ...]:
    return tuple(key)


def _rec(r: Any) -> dict[str, Any]:
    return {
        "value": r.value,
        "ci_lower": r.ci_lower,
        "ci_upper": r.ci_upper,
        "status": r.result_status,
        "n_authors": r.n_authors,
        "n_pairs": r.n_pairs,
    }


def _ps(df: pd.DataFrame, name: str) -> PairSet:
    d = df[df["score"].notna()]
    return PairSet.from_arrays(
        d["score"].to_numpy(float),
        d["label"].to_numpy(int),
        d["author_a"].to_numpy(str),
        d["author_b"].to_numpy(str),
        score_semantics=str(d["score_semantics"].iloc[0]),
        slice=name,
        pair_ids=d["pair_id"].to_numpy(str),
    )


def _desc(s: pd.Series) -> dict[str, Any]:
    s = s.dropna()
    q = s.quantile([0.05, 0.25, 0.5, 0.75, 0.95]) if len(s) else None
    return {
        "n": len(s),
        "mean": float(s.mean()) if len(s) else None,
        "sd": float(s.std()) if len(s) > 1 else None,
        "q05_q25_q50_q75_q95": [float(v) for v in q] if q is not None else None,
    }


def stratum_metrics(
    preds: pd.DataFrame, n_resamples: int, tasks: tuple[str, ...] = TASKS
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for key, g in preds.groupby(["comparator", "messages_per_side", "questioned_size"]):
        comp, k, q = _key(key)
        negs = g[g.label == 0]
        for task in tasks:
            pos = g[g.stratum == f"positive_{task}"]
            for neg_name, nsub in (
                ("all_negatives", negs),
                (f"negative_{task}", negs[negs.stratum == f"negative_{task}"]),
            ):
                sub = pd.concat([pos, nsub])
                name = f"{comp}|{k}vs{int(q)}|pos={task}|neg={neg_name}"
                ps = _ps(sub, name)
                out.append(
                    {
                        "comparator": comp,
                        "k": int(k),
                        "q": int(q),
                        "positive": task,
                        "negatives": neg_name,
                        "n_pos_authors": int(pos.author_a.nunique()),
                        "n_neg_pairs": len(nsub),
                        "roc_auc": _rec(
                            author_grouped_bootstrap(ps, roc_auc, n_resamples=n_resamples, seed=0)
                        ),
                        "eer": _rec(eer(ps)),
                        "tpr_at_fpr_0p05": _rec(
                            author_grouped_bootstrap(
                                ps,
                                lambda p: tpr_at_fpr(p, 0.05),
                                n_resamples=n_resamples,
                                seed=0,
                            )
                        ),
                    }
                )
    return out


def score_distributions(preds: pd.DataFrame) -> list[dict[str, Any]]:
    out = []
    for key, g in preds.groupby(["comparator", "messages_per_side", "questioned_size", "stratum"]):
        comp, k, q, st = _key(key)
        out.append(
            {"comparator": comp, "k": int(k), "q": int(q), "stratum": st, **_desc(g["score"])}
        )
    return out


def positive_shift(
    preds: pd.DataFrame, n_resamples: int, tasks: tuple[str, ...] = TASKS
) -> list[dict[str, Any]]:
    """Mean positive score of a disguise task minus control, with a bootstrap CI over
    positive authors (each positive author contributes one pair per k, q)."""
    rng = np.random.default_rng(0)
    out = []
    for key, g in preds.groupby(["comparator", "messages_per_side", "questioned_size"]):
        comp, k, q = _key(key)
        ctrl = g[g.stratum == "positive_control"]["score"].dropna().to_numpy()
        for task in (t for t in tasks if t != "control"):
            x = g[g.stratum == f"positive_{task}"]["score"].dropna().to_numpy()
            if len(x) < 2 or len(ctrl) < 2:
                continue
            boots = [
                rng.choice(x, len(x)).mean() - rng.choice(ctrl, len(ctrl)).mean()
                for _ in range(n_resamples)
            ]
            out.append(
                {
                    "comparator": comp,
                    "k": int(k),
                    "q": int(q),
                    "task": task,
                    "diff_mean_vs_control": float(x.mean() - ctrl.mean()),
                    "ci95": [float(np.quantile(boots, 0.025)), float(np.quantile(boots, 0.975))],
                    "n_task": len(x),
                    "n_control": len(ctrl),
                }
            )
    return out


def apply_w3a(
    preds: pd.DataFrame, train_run: Path, val_run: Path, fusion_run: Path
) -> dict[str, Any]:
    ref = json.loads((fusion_run / "fusion.json").read_text())
    spec = ref["spec"]
    comps = spec["comparators"]
    tr = pd.read_parquet(train_run / "predictions.parquet")
    va = pd.read_parquet(val_run / "predictions.parquet")
    salt = sha256_file(val_run / "predictions.parquet")
    sf = bool(spec["size_features"])
    wtr, wva = _wide(tr, comps), _wide(va, comps)
    x_tr, fnames = _features(wtr, comps, sf)
    fus = LogisticFusion(fnames).fit(x_tr, wtr["label"])
    cal_half, _ = _split_val(wva, salt)
    s_cal = fus.score(_features(cal_half, comps, sf)[0])
    cal = ScoreCalibrator(spec["method"], population=ref["calibration"]["population"]).fit(
        s_cal, cal_half["label"]
    )
    sup, inc = choose_thresholds(
        cal.log10_lr(s_cal), cal_half["label"], max_fpr=spec["max_fpr"], max_fnr=spec["max_fnr"]
    )
    coef = fus.coefficients()
    reproduced = bool(
        np.allclose(
            [coef[c] for c in sorted(ref["fusion_coefficients"])],
            [ref["fusion_coefficients"][c] for c in sorted(ref["fusion_coefficients"])],
        )
        and np.isclose(sup, ref["thresholds"]["support_log10_lr"])
        and np.isclose(inc, ref["thresholds"]["inconsistent_log10_lr"])
    )
    policy = DecisionPolicy(
        sup,
        inc,
        spec["min_questioned"],
        spec["min_known"],
        spec["max_fpr"],
        spec["max_fnr"],
        ref["calibration"]["population"],
    )
    w = _wide(preds, comps)
    llr = cal.log10_lr(fus.score(_features(w, comps, sf)[0]))
    known, questioned = _sizes(w)
    dec = [
        policy.decide(float(v), int(qq), int(kk))
        for v, qq, kk in zip(llr, questioned, known, strict=True)
    ]
    w = w.assign(llr=llr, decision=[d for d, _ in dec])
    rows = []
    for key, g in w.groupby(["messages_per_side", "questioned_size", "stratum"]):
        k, q, st = _key(key)
        rows.append(
            {
                "k": int(k),
                "q": int(q),
                "stratum": st,
                "n_pairs": len(g),
                "n_authors": len(set(g.author_a) | set(g.author_b)),
                "SUPPORTS": int((g.decision == "SUPPORTS").sum()),
                "INCONCLUSIVE": int((g.decision == "INCONCLUSIVE").sum()),
                "INCONSISTENT": int((g.decision == "INCONSISTENT").sum()),
                "median_log10_lr": float(np.median(g.llr)),
                "n_distinct_false_support_author_pairs": int(
                    g[g.decision == "SUPPORTS"][["author_a", "author_b"]].drop_duplicates().shape[0]
                )
                if st.startswith("negative_")
                else None,
            }
        )
    return {
        "fusion_reference_run": fusion_run.name,
        "train_run": train_run.name,
        "val_run": val_run.name,
        "reproduced_reference_coefficients_and_thresholds": reproduced,
        "support_log10_lr": sup,
        "inconsistent_log10_lr": inc,
        "calibration_population": ref["calibration"]["population"],
        "min_questioned": spec["min_questioned"],
        "note": "LR calibrated on Reddit val calibration-half authors; applied out of domain "
        "(formal essays chunked into <=24-word pieces). Not calibrated for this population.",
        "decisions": rows,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("run", type=Path)
    ap.add_argument("--w3a-train", type=Path)
    ap.add_argument("--w3a-val", type=Path)
    ap.add_argument("--w3a-fusion", type=Path)
    ap.add_argument("--n-resamples", type=int, default=1000)
    ap.add_argument("--artifacts", type=Path, default=Path("artifacts"))
    ap.add_argument("--tasks", default=",".join(TASKS), help="comma-separated essay tasks")
    args = ap.parse_args()
    tasks = tuple(args.tasks.split(","))
    preds = pd.read_parquet(args.run / "predictions.parquet")
    body: dict[str, Any] = {
        "source_run": args.run.name,
        "source_predictions_sha256": sha256_file(args.run / "predictions.parquet"),
        "bootstrap": {"method": "author-grouped vertex bootstrap", "n": args.n_resamples},
        "stratum_metrics": stratum_metrics(preds, args.n_resamples, tasks),
        "score_distributions": score_distributions(preds),
        "positive_shift_vs_control": positive_shift(preds, args.n_resamples, tasks),
    }
    if args.w3a_fusion:
        body["w3a_policy"] = apply_w3a(preds, args.w3a_train, args.w3a_val, args.w3a_fusion)
    h = hashlib.sha256(
        (
            body["source_predictions_sha256"]
            + str(args.w3a_fusion)
            + ("" if tasks == TASKS else ",".join(tasks))
        ).encode()
    ).hexdigest()[:8]
    out = args.artifacts / "analyses" / f"x8_strata-{h}"
    out.mkdir(parents=True, exist_ok=False)
    write_json(out / "x8_strata.json", body)
    write_checksums(out)
    print(f"out_dir: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
