"""Metrics and statistics library (W1-E). Every scalar output is a MetricRecord."""

from textstyle_eval.metrics._pairs import DEFAULT_MIN_COUNTS, MinCounts, PairSet
from textstyle_eval.metrics.bootstrap import (
    author_grouped_bootstrap,
    iid_pair_bootstrap,
    paired_bootstrap,
)
from textstyle_eval.metrics.calibration import (
    CalibrationBin,
    CalibrationResult,
    adaptive_ece,
    brier,
    ece,
    log_loss,
)
from textstyle_eval.metrics.ranking import (
    Curve,
    ThresholdSelection,
    base_rate,
    eer,
    pr_auc,
    pr_curve,
    roc_auc,
    roc_curve,
    select_threshold_at_fpr,
    tpr_at_fpr,
)
from textstyle_eval.metrics.selective import SelectiveResult, selective_metrics
from textstyle_eval.metrics.threshold import ConfusionResult, confusion_at_threshold

__all__ = [
    "DEFAULT_MIN_COUNTS",
    "CalibrationBin",
    "CalibrationResult",
    "ConfusionResult",
    "Curve",
    "MinCounts",
    "PairSet",
    "SelectiveResult",
    "ThresholdSelection",
    "adaptive_ece",
    "author_grouped_bootstrap",
    "base_rate",
    "brier",
    "confusion_at_threshold",
    "ece",
    "eer",
    "iid_pair_bootstrap",
    "log_loss",
    "paired_bootstrap",
    "pr_auc",
    "pr_curve",
    "roc_auc",
    "roc_curve",
    "select_threshold_at_fpr",
    "selective_metrics",
    "tpr_at_fpr",
]
