"""R7: one mismatch-matrix cell from per-pair DEPLOYED decisions (plan: docs/notes/R7-plan.md).

Rates use `case_validation._rate`, the code that builds the deployed per-case tables
(author-grouped bootstrap; exact Clopper-Pearson with authors as n for 0/n and n/n).
Counts, rates and CIs only: no author IDs, no text.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd
from textstyle_core.calibration import cllr

from textstyle_eval.case_validation import _rate
from textstyle_eval.metrics import PairSet

MIN_AUTHORS = 30  # per class (plan)
CEILING = 0.10  # upper 95% CI for false SUPPORTS and for false INCONSISTENT (plan)
CODE = {"SUPPORTS": 1.0, "INCONCLUSIVE": 0.0, "INCONSISTENT": -1.0}


def _side(df: pd.DataFrame, same: bool) -> dict[str, Any] | None:
    if df.empty:
        return None
    p = PairSet.from_arrays(
        df.decision.map(CODE).to_numpy(),
        df.label.to_numpy(),
        df.author_a.to_numpy(),
        df.author_b.to_numpy(),
        score_semantics="deployed_decision_code",
        slice="same_author" if same else "different_author",
    )
    return {
        "n_authors": p.n_authors,
        "n_pairs": p.n_pairs,
        "supports": _rate(p, lambda s: s > 0.5, "supports"),
        "inconclusive": _rate(p, lambda s: np.abs(s) < 0.5, "inconclusive"),
        "inconsistent": _rate(p, lambda s: s < -0.5, "inconsistent"),
    }


def cell(df: pd.DataFrame, *, axis: str, name: str, register: str, source: str) -> dict[str, Any]:
    """df columns: label, author_a, author_b, decision, llr (NaN where the policy abstained
    before scoring)."""
    pos, neg = df[df.label == 1], df[df.label == 0]
    s, d = _side(pos, True), _side(neg, False)
    sc = df[np.isfinite(df.llr.astype(float))]
    c = (
        float(cllr(sc.llr.to_numpy(dtype=float), sc.label.to_numpy()))
        if (sc.label == 1).sum() >= 2 and (sc.label == 0).sum() >= 2
        else None
    )
    n_s = s["n_authors"] if s else 0
    n_d = d["n_authors"] if d else 0
    enough = n_s >= MIN_AUTHORS and n_d >= MIN_AUTHORS
    fs_hi = d["supports"]["ci_upper"] if d else None
    fi_hi = s["inconsistent"]["ci_upper"] if s else None
    answered = (s and s["inconclusive"]["value"] != 1.0) or (
        d and d["inconclusive"]["value"] != 1.0
    )
    supports_ok = bool(n_d >= MIN_AUTHORS and fs_hi is not None and fs_hi <= CEILING)
    elim_ok = bool(n_s >= MIN_AUTHORS and fi_hi is not None and fi_hi <= CEILING)
    if not answered and (s or d):
        status = "abstains by design"
    elif not enough:
        status = "insufficient authors"
    elif supports_ok and elim_ok:
        status = "validated"
    else:
        status = "not validated"
    return {
        "axis": axis,
        "cell": name,
        "register": register,
        "source": source,
        "same_author": s,
        "different_author": d,
        "cllr": c,
        "n_scored_pairs_for_cllr": len(sc),
        "supports_validated": supports_ok,
        "eliminations_validated": elim_ok,
        "status": status,
    }


def unavailable(axis: str, name: str, register: str, why: str) -> dict[str, Any]:
    return {
        "axis": axis,
        "cell": name,
        "register": register,
        "source": None,
        "same_author": None,
        "different_author": None,
        "cllr": None,
        "supports_validated": False,
        "eliminations_validated": False,
        "status": "insufficient authors",
        "why": why,
    }
