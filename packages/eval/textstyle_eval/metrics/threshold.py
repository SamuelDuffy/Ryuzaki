"""Confusion counts and rates at a frozen threshold (outline 09A.2).

The threshold must come from validation (CLAUDE.md rule 2); ``threshold_source`` is
required so every record states where it came from. A pair is predicted positive when
``score >= threshold``. Abstention is ignored here; see ``selective``.
"""

from __future__ import annotations

from dataclasses import dataclass

from textstyle_core.schemas.provenance import MetricRecord

from textstyle_eval.metrics._pairs import DEFAULT_MIN_COUNTS, MinCounts, PairSet, make_record


@dataclass(frozen=True)
class ConfusionResult:
    tp: int
    fp: int
    tn: int
    fn: int
    tpr: MetricRecord
    fpr: MetricRecord
    tnr: MetricRecord
    fnr: MetricRecord
    precision: MetricRecord

    def records(self) -> list[MetricRecord]:
        return [self.tpr, self.fpr, self.tnr, self.fnr, self.precision]


def confusion_at_threshold(
    pairs: PairSet,
    threshold: float,
    *,
    threshold_source: str,
    min_counts: MinCounts = DEFAULT_MIN_COUNTS,
) -> ConfusionResult:
    if not threshold_source:
        raise ValueError("threshold_source is required")
    pred = pairs.scores >= threshold
    y = pairs.labels
    tp = int((pred & y).sum())
    fp = int((pred & ~y).sum())
    tn = int((~pred & ~y).sum())
    fn = int((~pred & y).sum())
    n_pos, n_neg = tp + fn, fp + tn
    mc = min_counts

    pos_problems = []
    if n_pos < mc.min_positive_pairs:
        pos_problems.append(f"positive pairs {n_pos} < min_positive_pairs {mc.min_positive_pairs}")
    pos_auth = pairs.authors_in(y)
    if pos_auth < mc.min_positive_authors:
        pos_problems.append(
            f"positive authors {pos_auth} < min_positive_authors {mc.min_positive_authors}"
        )
    neg_problems = []
    if n_neg < mc.min_negative_pairs:
        neg_problems.append(f"negative pairs {n_neg} < min_negative_pairs {mc.min_negative_pairs}")
    neg_auth = pairs.authors_in(~y)
    if neg_auth < mc.min_negative_authors:
        neg_problems.append(
            f"negative authors {neg_auth} < min_negative_authors {mc.min_negative_authors}"
        )
    pp = tp + fp
    prec_problems = []
    if pp < mc.min_predicted_positives:
        prec_problems.append(
            f"predicted positives {pp} < min_predicted_positives {mc.min_predicted_positives}"
        )

    def rec(
        mid: str, title: str, direction: str, num: int, den: int, problems: list[str]
    ) -> MetricRecord:
        return make_record(
            pairs,
            metric_id=mid,
            human_title=f"{title} at fixed threshold",
            direction="higher_is_better" if direction == "hi" else "lower_is_better",
            defined_at="threshold.confusion_at_threshold",
            value=num / den if den else None,
            problems=problems if den else [*problems, f"zero denominator for {mid}"],
            numerator=num,
            denominator=den,
            threshold_source=f"{threshold_source}; threshold={threshold!r}",
        )

    return ConfusionResult(
        tp=tp,
        fp=fp,
        tn=tn,
        fn=fn,
        tpr=rec("tpr_at_threshold", "TPR", "hi", tp, n_pos, pos_problems),
        fpr=rec("fpr_at_threshold", "FPR", "lo", fp, n_neg, neg_problems),
        tnr=rec("tnr_at_threshold", "TNR", "hi", tn, n_neg, neg_problems),
        fnr=rec("fnr_at_threshold", "FNR", "lo", fn, n_pos, pos_problems),
        precision=rec("precision_at_threshold", "Precision", "hi", tp, pp, prec_problems),
    )
