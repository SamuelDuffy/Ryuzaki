"""X16: which readable style features can be shown to an examiner as explanation, per genre?

    uv run python scripts/x16_feature_explain.py [--registers sms email forum irc]

For each register, on the validated reference run's gated pairs (>= 5 questioned messages), each
of the 41 registry features (one statistic each: `pooled` where defined, else `median`) is
computed on both sides of every pair. Authors are split by hash into a SELECT half and a REPORT
half (pairs whose two authors fall in different halves are dropped):
- reliability: ROC-AUC of -|A - B| for same- vs different-author pairs. Features are SELECTED on
  the select half (AUC >= --min-auc, enough pairs); their AUC is REPORTED on the report half
  with an author-grouped bootstrap CI, so selection does not inflate the reported number;
- within-author variation: quantiles of |A - B| over same-author select-half pairs (what a
  normal difference within one writer looks like);
- reference population: quantiles of each feature over the select half's sides (how common a
  value is), for "shared unusual habit" statements.
Numbers only -> artifacts/analyses/x16_feature_explain-<hash8>/report.json.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from textstyle_core.features import FEATURES, REGISTRY_VERSION, aggregate_corpus
from textstyle_eval.artifacts.io import write_json
from textstyle_eval.metrics import PairSet, author_grouped_bootstrap, roc_auc
from textstyle_eval.pairs import materialize_pair
from textstyle_eval.runner.run import _build_dataset

_spec = importlib.util.spec_from_file_location(
    "acceptance_api", Path(__file__).with_name("acceptance_api.py")
)
assert _spec is not None and _spec.loader is not None
acc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(acc)

STATS = {
    f.name: f"{f.name}.{'pooled' if 'pooled' in f.aggregations else 'median'}" for f in FEATURES
}
GROUP = {f.name: f.group for f in FEATURES}
POP_Q = np.linspace(0, 1, 21).round(2).tolist()


def _half(author: str) -> int:
    return int(hashlib.sha256(f"x16\x1f{author}".encode()).hexdigest(), 16) % 2


def _features(register: str) -> tuple[pd.DataFrame, str]:
    cfg, run = acc.REGISTERS[register]
    adapter, built = _build_dataset(Path(cfg), Path("."))
    by = {m.message_id: m for m in built.messages}
    recs = {r.pair_id: r for r in built.pair_manifest.pairs}
    pred = pd.read_parquet(Path("artifacts/runs") / run / "predictions.parquet")
    pred = pred[pred.questioned_size.fillna(pred.messages_per_side) >= 5]
    rows = []
    for r in pred.itertuples():
        p = materialize_pair(recs[r.pair_id], by, adapter.dataset_id)
        fa, fb = aggregate_corpus(p.corpus_a).values, aggregate_corpus(p.corpus_b).values
        row: dict[str, Any] = {
            "label": int(r.label),  # type: ignore[arg-type]
            "author_a": r.author_a,
            "author_b": r.author_b,
        }
        for f, s in STATS.items():
            row[f"a:{f}"], row[f"b:{f}"] = fa.get(s), fb.get(s)
        rows.append(row)
    df = pd.DataFrame(rows)
    ha, hb = df.author_a.map(_half), df.author_b.map(_half)
    return df[ha == hb].assign(half=ha[ha == hb]), run


def _auc(d: pd.DataFrame, f: str, ci: bool) -> dict[str, Any]:
    ok = d[f"a:{f}"].notna() & d[f"b:{f}"].notna()
    x = d[ok]
    diff = -(x[f"a:{f}"].astype(float) - x[f"b:{f}"].astype(float)).abs()
    ps = PairSet.from_arrays(
        diff.to_numpy(),
        x.label.to_numpy(),
        x.author_a.to_numpy(),
        x.author_b.to_numpy(),
        score_semantics="uncalibrated_similarity",
        slice=f,
    )
    rec = author_grouped_bootstrap(ps, roc_auc, n_resamples=500, seed=0) if ci else roc_auc(ps)
    return {
        "auc": rec.value,
        "ci": [rec.ci_lower, rec.ci_upper] if ci else None,
        "n_pairs": int(ok.sum()),
        "n_same": int(x.label.sum()),
        "n_authors": ps.n_authors,
    }


def _fmt(x: float | None) -> str:
    return "  na" if x is None else f"{x:.2f}"


def _line(v: dict[str, Any]) -> str:
    r = v["report_half"]
    ci = r["ci"] or [None, None]
    return (
        f"select {_fmt(v['select_half']['auc'])}  report {_fmt(r['auc'])} "
        f"[{_fmt(ci[0])}, {_fmt(ci[1])}]  n={r['n_pairs']}"
    )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--registers", nargs="+", default=["sms", "email", "forum", "irc"])
    ap.add_argument("--min-auc", type=float, default=0.6)
    ap.add_argument("--min-pairs", type=int, default=40)
    ap.add_argument("--out", type=Path, default=Path("artifacts/analyses"))
    a = ap.parse_args()
    out: dict[str, Any] = {
        "registry_version": REGISTRY_VERSION,
        "statistics": STATS,
        "selection": {"min_auc_select_half": a.min_auc, "min_pairs": a.min_pairs},
        "registers": {},
    }
    for reg in a.registers:
        df, run = _features(reg)
        sel, rep = df[df.half == 0], df[df.half == 1]
        same_sel = sel[sel.label == 1]
        feats: dict[str, Any] = {}
        for f in STATS:
            s = _auc(sel, f, ci=False)
            selected = (
                s["auc"] is not None and s["auc"] >= a.min_auc and s["n_pairs"] >= a.min_pairs
            )
            r = _auc(rep, f, ci=True)
            pop = pd.concat([sel[f"a:{f}"], sel[f"b:{f}"]]).dropna().astype(float)
            within = (same_sel[f"a:{f}"] - same_sel[f"b:{f}"]).abs().dropna().astype(float)
            feats[f] = {
                "group": GROUP[f],
                "statistic": STATS[f],
                "select_half": s,
                "report_half": r,
                "selected": bool(selected),
                "population_quantiles": pop.quantile(POP_Q).round(6).tolist() if len(pop) else None,
                "population_n_sides": len(pop),
                "within_author_abs_diff_q50": float(within.quantile(0.5)) if len(within) else None,
                "within_author_abs_diff_q90": float(within.quantile(0.9)) if len(within) else None,
            }
        out["registers"][reg] = {
            "reference_run": run,
            "n_pairs_select": len(sel),
            "n_pairs_report": len(rep),
            "population_quantile_levels": POP_Q,
            "features": feats,
        }
        chosen = sorted(
            (f for f, v in feats.items() if v["selected"]),
            key=lambda f: -(feats[f]["report_half"]["auc"] or 0),
        )
        print(f"== {reg}: {len(chosen)} selected of {len(feats)}")
        for f in chosen:
            print(f"  {f:32s} {_line(feats[f])}")
    h = hashlib.sha256(json.dumps(out, sort_keys=True).encode()).hexdigest()[:8]
    dest = a.out / f"x16_feature_explain-{h}"
    dest.mkdir(parents=True, exist_ok=True)
    write_json(dest / "report.json", out)
    print(dest)


if __name__ == "__main__":
    main()
