"""Readable style features compared per case (report schema 1.3; validation X16).

Shows only features confirmed on held-out validation authors for the case's genre. For each:
both sides' values, where each sits in the reference population, whether the difference is
normal within one writer, and the feature's validated reliability. This is an illustration
for the examiner. The likelihood ratio comes from the style model, not from these features.
"""

from __future__ import annotations

from typing import Any

import numpy as np
from textstyle_core.features import REGISTRY, aggregate_corpus
from textstyle_core.schemas import Corpus, StyleFeature, StyleFeatures

LABELS = {
    "apostrophe_omission": "writes contractions without the apostrophe (dont, im)",
    "initial_capital_message": "starts messages with a capital letter",
    "terminal_none": "ends messages with no punctuation",
    "terminal_period": "ends messages with a full stop",
    "lowercase_only_message": "writes messages entirely in lowercase",
    "ellipsis_rate": "uses ellipses (...)",
    "repeated_punct_rate": "repeats punctuation (!!, ?!)",
    "question_rate": "uses question marks",
    "exclamation_rate": "uses exclamation marks",
    "uppercase_ratio": "share of letters written in uppercase",
    "comma_rate": "uses commas",
}

NOTE = (
    "Each habit is weak evidence on its own (validated AUC shown; 0.5 = no information, 1 = "
    "perfect). They illustrate what kind of writing habits agree or differ. They are not what "
    "the likelihood ratio was computed from, and a court should not weigh them separately "
    "from it. Habits can be changed deliberately, and they also depend on device, platform "
    "and context."
)


def _percentile(v: float, quantiles: list[float], levels: list[float]) -> float:
    """Position of v in the reference population (0-100); ties take the middle of the tie."""
    q, lv = np.asarray(quantiles, dtype=float), np.asarray(levels, dtype=float)
    i, j = int(np.searchsorted(q, v, "left")), int(np.searchsorted(q, v, "right"))
    p = float((lv[i] + lv[j - 1]) / 2) if j > i else float(np.interp(v, q, lv))
    return round(100 * min(max(p, 0.0), 1.0), 1)


def compare_style(
    table: dict[str, Any] | None, register: str, known: Corpus, questioned: Corpus
) -> StyleFeatures | None:
    if not table or not table.get("features"):
        return None
    fa, fb = aggregate_corpus(known).values, aggregate_corpus(questioned).values
    levels = table["population_quantile_levels"]
    out: list[StyleFeature] = []
    for f in table["features"]:
        a, b = fa.get(f["statistic"]), fb.get(f["statistic"])
        if a is None or b is None:
            continue  # not applicable on one side (e.g. no contractions written)
        pa = _percentile(a, f["population_quantiles"], levels)
        pb = _percentile(b, f["population_quantiles"], levels)
        d = abs(a - b)
        diff = (
            "similar"
            if d <= f["within_q50"]
            else "within_normal_variation"
            if d <= f["within_q90"]
            else "unusually_different"
        )
        shared = diff != "unusually_different" and (
            (pa <= 10 and pb <= 10) or (pa >= 90 and pb >= 90)
        )
        out.append(
            StyleFeature(
                name=f["name"],
                label=LABELS.get(f["name"], f["name"].replace("_", " ")),
                units=REGISTRY[f["name"]].units,
                value_known=round(a, 4),
                value_questioned=round(b, 4),
                percentile_known=pa,
                percentile_questioned=pb,
                difference=diff,
                shared_unusual=shared,
                validated_auc=round(f["auc"], 3),
                validated_auc_ci_lower=round(f["auc_ci"][0], 3),
                validated_auc_ci_upper=round(f["auc_ci"][1], 3),
                validated_n_authors=f["n_authors"],
            )
        )
    if not out:
        return None
    return StyleFeatures(
        writing_register=register,
        source_analysis=table["source_analysis"],
        features=out,
        note=NOTE,
    )
