"""Case-condition validation tables (schema 1.2 `CaseValidation`; 1.4 adds Cllr_min/Cllr_cal,
ELUB bounds and R7 mismatch cells).

For every (known messages, questioned messages) condition in a validated reference run, apply
the deployed decision thresholds to that run's calibrated log10 LRs and measure, separately for
same-author and different-author pairs: how often the method SUPPORTS, abstains, or says
INCONSISTENT, and how often the LR points the wrong way. Rates carry author-grouped bootstrap
CIs (CLAUDE.md rule 7). Built once by scripts/build_profile.py; looked up per case by
textstyle_api.scoring_wiring.lookup.

Schema 1.4 (I1): every table also carries `cllr_min` (exact PAV) and `cllr_cal`; `lr_bounds`
gives the ELUB range of the route's calibration-half LRs per condition; `mismatch_cells` turns
the R7 matrix's cell verdicts into schema-shaped cells for the per-case lookup.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, cast

import numpy as np
import pandas as pd
from textstyle_core.calibration import cllr, cllr_min_exact, elub
from textstyle_core.schemas import MetricRecord

from textstyle_eval.metrics import PairSet, author_grouped_bootstrap
from textstyle_eval.metrics._pairs import make_record

N_RESAMPLES = 1000
SEED = 0
CI_LEVEL = 0.95


def _rate_fn(hit: Callable[[np.ndarray], np.ndarray], name: str) -> Callable[[PairSet], Any]:
    def fn(p: PairSet) -> MetricRecord:
        n = p.n_pairs
        k = int(hit(p.scores).sum()) if n else 0
        return make_record(
            p,
            metric_id=f"rate_{name}",
            human_title=f"rate of {name}",
            direction="lower_is_better",
            defined_at="case_validation",
            value=k / n if n else None,
            problems=[] if n else ["no pairs"],
            numerator=k,
            denominator=n,
        )

    return fn


def _rate(p: PairSet, hit: Callable[[np.ndarray], np.ndarray], name: str) -> dict[str, Any]:
    rec = author_grouped_bootstrap(p, _rate_fn(hit, name), n_resamples=N_RESAMPLES, seed=SEED)
    k, n = int(hit(p.scores).sum()), p.n_pairs
    lo, hi = rec.ci_lower, rec.ci_upper
    # A bootstrap of 0/n (or n/n) collapses to [0, 0]: false certainty. Use the exact 95%
    # Clopper-Pearson bound with the AUTHOR count as n (pairs of one author are not independent).
    a = (1 - CI_LEVEL) / 2
    if n and k == 0:
        lo, hi = 0.0, 1.0 - a ** (1.0 / p.n_authors)
    elif n and k == n:
        lo, hi = a ** (1.0 / p.n_authors), 1.0
    return {"value": rec.value, "ci_lower": lo, "ci_upper": hi, "numerator": k, "denominator": n}


def _outcomes(df: pd.DataFrame, support: float, inconsistent: float, same: bool) -> dict[str, Any]:
    p = PairSet.from_arrays(
        df.score.to_numpy(),
        df.label.to_numpy(),
        df.author_a.to_numpy(),
        df.author_b.to_numpy(),
        score_semantics="calibrated_log10_likelihood_ratio",
        slice="same_author" if same else "different_author",
    )
    return {
        "n_authors": p.n_authors,
        "n_pairs": p.n_pairs,
        "supports": _rate(p, lambda s: s >= support, "supports"),
        "inconclusive": _rate(p, lambda s: (s < support) & (s > inconsistent), "inconclusive"),
        "inconsistent": _rate(p, lambda s: s <= inconsistent, "inconsistent"),
        "misleading_lr": _rate(
            p, (lambda s: s < 0) if same else (lambda s: s > 0), "misleading_lr"
        ),
    }


def condition_tables(
    predictions: pd.DataFrame,
    *,
    support_log10_lr: float,
    inconsistent_log10_lr: float,
    min_questioned_messages: int,
    register: str,
    population: str,
    run_id: str,
) -> list[dict[str, Any]]:
    """One CaseValidation-shaped dict (without the case_* fields and note) per condition with
    questioned messages >= the policy minimum (smaller ones are always INCONCLUSIVE)."""
    df = predictions.assign(
        q=predictions.questioned_size.fillna(predictions.messages_per_side).astype(int),
        k=predictions.messages_per_side.astype(int),
    )
    out: list[dict[str, Any]] = []
    for key, g in df.groupby(["k", "q"], sort=True):
        k, q = (int(x) for x in cast(tuple[int, int], key))
        if q < min_questioned_messages:
            continue
        pos, neg = g[g.label == 1], g[g.label == 0]
        both = len(pos) >= 2 and len(neg) >= 2
        c = float(cllr(g.score.to_numpy(), g.label.to_numpy())) if both else None
        c_min = float(cllr_min_exact(g.score.to_numpy(), g.label.to_numpy())) if both else None
        out.append(
            {
                "writing_register": register,
                "calibration_population": population,
                "validated_run": run_id,
                "condition_known_messages": int(k),
                "condition_questioned_messages": int(q),
                "same_author": _outcomes(pos, support_log10_lr, inconsistent_log10_lr, True),
                "different_author": _outcomes(neg, support_log10_lr, inconsistent_log10_lr, False),
                "cllr": c,
                "cllr_min": c_min,
                "cllr_cal": None if c is None or c_min is None else c - c_min,
            }
        )
    return out


def _bound(g: pd.DataFrame, run_id: str, k: int | None, q: int | None) -> dict[str, Any] | None:
    n_same, n_diff = int((g.label == 1).sum()), int((g.label == 0).sum())
    if n_same == 0 or n_diff == 0:
        return None
    lo, hi = elub(g.llr.to_numpy(dtype=float), g.label.to_numpy())
    return {
        "method": "elub",
        "lower": lo,
        "upper": hi,
        "source_run": run_id,
        "condition_known_messages": k,
        "condition_questioned_messages": q,
        "n_same_pairs": n_same,
        "n_diff_pairs": n_diff,
        "n_authors": len(set(g.author_a) | set(g.author_b)),
    }


def lr_bounds(
    cal_half: pd.DataFrame, *, min_questioned_messages: int, run_id: str
) -> dict[str, Any]:
    """ELUB bounds (schema 1.4 `LrBounds` dicts) from a route's CALIBRATION-half LRs: pooled over
    the served sizes (questioned >= the policy minimum) and per known x questioned condition.

    cal_half columns: llr (deployed log10 LR), label, author_a, author_b (split units), k, q.
    """
    g = cal_half[cal_half.q >= min_questioned_messages]
    pooled = _bound(g, run_id, None, None)
    if pooled is None:
        raise ValueError("ELUB needs same- and different-author calibration pairs")
    conds = []
    for key, cg in g.groupby(["k", "q"], sort=True):
        k, q = (int(x) for x in cast(tuple[int, int], key))
        b = _bound(cg, run_id, k, q)
        if b is not None:
            conds.append(b)
    return {"pooled": pooled, "conditions": conds}


# --- R7 mismatch cells (schema 1.4 MismatchCell dicts) ---------------------------------------

TIME_GAP_BINS: list[tuple[str, float | None, str]] = [
    # (R7 bin, upper edge in days or None, report wording); X21 edges: 7, 30, 182, 547 days
    ("<7d", 7.0, "under 7 days"),
    ("7-30d", 30.0, "7 to 30 days"),
    ("1-6mo", 182.0, "1 to 6 months"),
    ("6-18mo", 547.0, "6 to 18 months"),
    (">18mo", None, "more than 18 months"),
]
LONG_GAP_DAYS = 547.0
"""R7: beyond this gap (18 months) both validated registers failed on false eliminations."""


def _cell_dict(
    c: dict[str, Any], axis: str, name: str, register: str, source: str
) -> dict[str, Any]:
    """An R7 matrix cell as a schema-1.4 MismatchCell dict (validated / not_validated /
    no_data). Rates are copied, never recomputed."""
    base = {"axis": axis, "cell": name, "writing_register": register, "source_analysis": source}
    s, d = c.get("same_author"), c.get("different_author")
    status = c["status"]

    def rates(x: dict[str, Any] | None) -> dict[str, Any] | None:
        if not x:
            return None
        keys = ("n_authors", "n_pairs", "supports", "inconclusive", "inconsistent")
        return {k: x[k] for k in keys}

    if status == "validated":
        return {
            **base,
            "status": "validated",
            "same_author": rates(s),
            "different_author": rates(d),
        }
    if (
        status == "insufficient authors"
        and not (s and s["n_authors"])
        and not (d and d["n_authors"])
    ):
        return {**base, "status": "no_data"}
    if status in ("insufficient authors", "not validated"):
        reason = (
            "too_few_validation_authors"
            if status == "insufficient authors"
            else "error_rate_above_ceiling"
        )
        return {
            **base,
            "status": "not_validated",
            "reasons": [reason],
            "same_author": rates(s),
            "different_author": rates(d),
        }
    raise ValueError(f"no report cell for R7 status {status!r}")


def mismatch_cells(matrix: dict[str, Any], source: str, register: str) -> dict[str, Any]:
    """The R7 cells one route can fall in: its register baseline, the time-gap bins (the
    dedicated gap runs "B0".."B4" when the register has them, else the existing val pairs) and
    the 5-questioned-message cell. `register` is the R7 register name (irc_k100 for the IRC
    100-known band). Missing cells are no_data. time_gap is a list of {max_days, cell} in bin
    order (max_days None for the last, open bin)."""
    cells = [c for c in matrix["cells"] if c["register"] == register]

    def find(axis: str, name: str) -> dict[str, Any] | None:
        return next((c for c in cells if c["axis"] == axis and c["cell"] == name), None)

    def conv(c: dict[str, Any] | None, axis: str, name: str) -> dict[str, Any]:
        if c is None:
            return {
                "axis": axis,
                "cell": name,
                "writing_register": register,
                "source_analysis": source,
                "status": "no_data",
            }
        return _cell_dict(c, axis, name, register, source)

    dedicated = any(c["axis"] == "time_gap" and c["cell"].startswith("B") for c in cells)
    gap = []
    for i, (b, edge, words) in enumerate(TIME_GAP_BINS):
        c = find("time_gap", f"B{i} {b}") if dedicated else find("time_gap", b)
        gap.append({"max_days": edge, "cell": conv(c, "time_gap", words)})
    q5 = find("short_questioned", "q=5")
    short = None if q5 is None or q5["status"] == "abstains by design" else q5
    return {
        "register": conv(
            find("baseline", "all answered sizes"), "register", "this kind of writing"
        ),
        "time_gap": gap,
        "short_questioned": None
        if short is None
        else conv(short, "short_questioned", "5 to 9 questioned messages"),
    }


def language_cell(matrix: dict[str, Any], source: str) -> dict[str, Any]:
    """R7's non-English cell (no local data: every corpus is an English release)."""
    c = next((c for c in matrix["cells"] if c["axis"] == "non_english"), None)
    if c is None:
        raise ValueError("R7 matrix has no non_english cell")
    return _cell_dict(c, "language", "writing not in English", "any", source)


def long_gap_evidence(matrix: dict[str, Any]) -> list[dict[str, Any]]:
    """The measured > 18-month cells with same-author rates (the dedicated R7 gap runs), as
    {register, n_authors, numerator, denominator, value, ci_lower, ci_upper} of false
    INCONSISTENT: what the report cites when a long gap withholds an INCONSISTENT."""
    out = []
    for c in matrix["cells"]:
        if c["axis"] == "time_gap" and c["cell"] == "B4 >18mo" and c.get("same_author"):
            r = c["same_author"]["inconsistent"]
            out.append({"register": c["register"], "n_authors": c["same_author"]["n_authors"], **r})
    if not out:
        raise ValueError("R7 matrix has no measured > 18-month cell")
    return out


RULE_KEYS = (
    "min_distinct_authors_per_class",
    "false_supports_upper_ci_max",
    "false_inconsistent_upper_ci_max",
)


def decision_rule(matrix: dict[str, Any]) -> dict[str, Any]:
    """R7's predeclared cell rule, copied into the profile (T03) so the per-case eligibility
    check applies the same rule the cells were judged by."""
    rule = matrix.get("decision_rule") or {}
    missing = [k for k in RULE_KEYS if k not in rule]
    if missing:
        raise ValueError(f"R7 matrix decision_rule lacks {missing}")
    return {k: rule[k] for k in RULE_KEYS}
