"""Metrics, curves and slices computed from a predictions table.

Used by both the runner and scripts/verify_artifacts.py, so every number in metrics.json
and curves.json is recomputable from predictions.parquet alone (outline 22A.4: plotted
curve points derive from the exact same predictions as the KPIs).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

import numpy as np
import pandas as pd
from textstyle_core.schemas import MetricRecord

from textstyle_eval.metrics import (
    PairSet,
    author_grouped_bootstrap,
    base_rate,
    eer,
    pr_auc,
    pr_curve,
    roc_auc,
    roc_curve,
    tpr_at_fpr,
)

METRIC_DEFINITION_VERSION = "w2a-1"
PREDICTION_COLUMNS = (
    "comparator",
    "pair_id",
    "split",
    "stratum",
    "difficulty",
    "messages_per_side",
    "questioned_size",
    "label",
    "author_a",
    "author_b",
    "raw_score",
    "score",
    "score_semantics",
)
NEGATIVE_SLICES = (
    "all",
    "negative_same_topic",
    "negative_same_conversation",
    "negative_random",
    "negative_length_matched",
)
PRIMARY = {
    "metric_id_prefix": "tpr_at_fpr_0p05",
    "negatives": "negative_same_topic",
    "definition": "TPR at FPR <= 5% on same-topic different-author pairs (CLAUDE.md)",
}


def slice_name(mps: int | str, neg: str) -> str:
    return f"mps={mps}|neg={neg}"


LEGACY_PREDICTION_COLUMNS = tuple(c for c in PREDICTION_COLUMNS if c != "questioned_size")
# Optional, only for datasets whose split manifest groups authors into split units (one
# person's several addresses; ASF, audit 2026-12-01): pseudonymous unit IDs, which are the
# independent sampling units for author counts, bootstrap and the fusion half split.
UNIT_COLUMNS = ("unit_a", "unit_b")
UNIT_PREDICTION_COLUMNS = (*PREDICTION_COLUMNS, *UNIT_COLUMNS)


def by_unit(df: pd.DataFrame) -> pd.DataFrame:
    """The frame with author_a/author_b replaced by split-unit IDs when recorded (else as is),
    so author counts and author-grouped bootstrap count PEOPLE, not addresses."""
    if "unit_a" not in df.columns:
        return df
    # rows without a unit (e.g. extra calibration pairs from a run without units) keep their
    # author ID, which is its own unit
    return df.assign(
        author_a=df["unit_a"].fillna(df["author_a"]), author_b=df["unit_b"].fillna(df["author_b"])
    )


def _size_label(k: int, q: Any) -> str:
    return str(k) if q is None or pd.isna(q) else f"{k}vs{int(q)}"


def _slices(df: pd.DataFrame) -> list[tuple[str, pd.DataFrame]]:
    """Slices by size (k, or k-known vs q-questioned) x negative stratum.

    "all" pools only SYMMETRIC pairs, so pre-existing runs keep identical slices.
    """
    out: list[tuple[str, pd.DataFrame]] = []
    if "questioned_size" not in df.columns:
        df = df.assign(questioned_size=None)
    q = df["questioned_size"]
    sym = df[q.isna()]
    labels = sorted(
        {(int(k), None) for k in sym["messages_per_side"].unique()}
        | {
            (int(k), int(v))
            for k, v in df.loc[q.notna(), ["messages_per_side", "questioned_size"]].itertuples(
                index=False
            )
        },
        key=lambda t: (t[0], -1 if t[1] is None else t[1]),
    )
    groups: list[tuple[str, pd.DataFrame]] = [("all", sym)]
    for k, qq in labels:
        mask = (df["messages_per_side"] == k) & (q.isna() if qq is None else q == qq)
        groups.append((_size_label(k, qq), df[mask]))
    for mps, sub in groups:
        pos = sub[sub["label"] == 1]
        for neg in NEGATIVE_SLICES:
            negs = sub[sub["label"] == 0]
            if neg != "all":
                negs = negs[negs["stratum"] == neg]
            out.append((slice_name(mps, neg), pd.concat([pos, negs]).sort_values("pair_id")))
    return out


def _pairset(sub: pd.DataFrame, name: str, semantics: str) -> PairSet:
    scored = sub[sub["score"].notna()]
    return PairSet.from_arrays(
        scored["score"].to_numpy(dtype=float),
        scored["label"].to_numpy(dtype=int),
        scored["author_a"].to_numpy(dtype=str),
        scored["author_b"].to_numpy(dtype=str),
        score_semantics=semantics,
        slice=name,
        pair_ids=scored["pair_id"].to_numpy(dtype=str),
    )


def _fpr_id(f: float) -> str:
    return f"{f:.2f}".replace(".", "p")


def _tpr_fn(max_fpr: float) -> Callable[[PairSet], MetricRecord]:
    def fn(p: PairSet) -> MetricRecord:
        return tpr_at_fpr(p, max_fpr)

    return fn


def _with(rec: MetricRecord, **update: Any) -> MetricRecord:
    return MetricRecord.model_validate({**rec.model_dump(), **update})


def compute_all(
    predictions: pd.DataFrame,
    *,
    max_fprs: Sequence[float],
    n_resamples: int,
    seed: int,
    ci_level: float,
    source_hash: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Return (metric rows, curve rows, slice rows), each sorted deterministically."""
    metrics: list[dict[str, Any]] = []
    curves: list[dict[str, Any]] = []
    slices: list[dict[str, Any]] = []
    predictions = by_unit(predictions)
    for comp in sorted(predictions["comparator"].unique()):
        cdf = predictions[predictions["comparator"] == comp]
        semantics = str(cdf["score_semantics"].iloc[0])
        for name, sub in _slices(cdf):
            ps = _pairset(sub, name, semantics)
            n_unscored = int(sub["score"].isna().sum())
            slices.append(
                {
                    "comparator": comp,
                    "slice": name,
                    "n_pairs": len(sub),
                    "n_scored": int(len(sub) - n_unscored),
                    "n_unscored": n_unscored,
                    "n_positive": int((sub["label"] == 1).sum()),
                    "n_negative": int((sub["label"] == 0).sum()),
                    "n_authors": len(set(sub["author_a"]) | set(sub["author_b"])),
                }
            )
            fns: list[tuple[str, Callable[[PairSet], MetricRecord], bool]] = [
                ("base_rate", base_rate, False),
                ("roc_auc", roc_auc, True),
                ("pr_auc", pr_auc, False),
                ("eer", eer, False),
            ]
            for f in max_fprs:
                fns.append((f"tpr_at_fpr_{_fpr_id(f)}", _tpr_fn(f), f == 0.05))
            for mid, fn, with_ci in fns:
                if with_ci:
                    rec = author_grouped_bootstrap(
                        ps, fn, n_resamples=n_resamples, seed=seed, ci_level=ci_level
                    )
                else:
                    rec = fn(ps)
                rec = _with(rec, source_artifact_hash=source_hash)
                if n_unscored:
                    rec = _with(rec, warnings=[*rec.warnings, f"{n_unscored} unscored pair(s)"])
                metrics.append({"comparator": comp, "key": mid, "record": rec.model_dump()})
            for kind, cfn in (("roc", roc_curve), ("pr", pr_curve)):
                c = cfn(ps)
                curves.append(
                    {
                        "comparator": comp,
                        "slice": name,
                        "kind": kind,
                        "status": c.status,
                        "n_authors": c.n_authors,
                        "n_pairs": c.n_pairs,
                        "x": [float(v) for v in c.x],
                        "y": [float(v) for v in c.y],
                        "thresholds": [float(v) if np.isfinite(v) else None for v in c.thresholds],
                        "warnings": list(c.warnings),
                    }
                )
    return metrics, curves, slices
