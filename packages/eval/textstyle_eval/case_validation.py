"""Case-condition validation tables (schema 1.2 `CaseValidation`).

For every (known messages, questioned messages) condition in a validated reference run, apply
the deployed decision thresholds to that run's calibrated log10 LRs and measure, separately for
same-author and different-author pairs: how often the method SUPPORTS, abstains, or says
INCONSISTENT, and how often the LR points the wrong way. Rates carry author-grouped bootstrap
CIs (CLAUDE.md rule 7). Built once by scripts/build_profile.py; looked up per case by
textstyle_api.scoring_wiring.lookup.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, cast

import numpy as np
import pandas as pd
from textstyle_core.calibration import cllr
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
        out.append(
            {
                "writing_register": register,
                "calibration_population": population,
                "validated_run": run_id,
                "condition_known_messages": int(k),
                "condition_questioned_messages": int(q),
                "same_author": _outcomes(pos, support_log10_lr, inconsistent_log10_lr, True),
                "different_author": _outcomes(neg, support_log10_lr, inconsistent_log10_lr, False),
                "cllr": float(cllr(g.score.to_numpy(), g.label.to_numpy()))
                if len(pos) >= 2 and len(neg) >= 2
                else None,
            }
        )
    return out
