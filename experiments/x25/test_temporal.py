import numpy as np
import pandas as pd
import pytest

from experiments.x25.temporal_score import calibrate_negatives, subset, threshold_table


def test_negative_cutoff_uses_next_float_beyond_highest_forbidden():
    negatives = [0.99, 0.9, *([0.3] * 18)]
    fit = calibrate_negatives(negatives)

    assert fit["threshold"] == np.nextafter(0.9, np.inf)
    assert fit["allowed_false_positives"] == fit["false_positives"] == 1


def test_cutoff_tie_uses_less_than_the_false_positive_budget():
    fit = calibrate_negatives([0.99, 0.99, *([0.3] * 18)])

    assert fit["threshold"] > 0.99
    assert fit["false_positives"] == 0


def test_threshold_requires_an_estimable_five_percent_tail():
    with pytest.raises(ValueError, match="fewer than 20"):
        calibrate_negatives([0.2] * 19)


def test_threshold_table_excludes_positive_scores_from_the_order_statistic():
    rows = pd.DataFrame(
        [
            {"known": 25, "questioned": 5, "stratum": "negative_same_topic", "label": 0, "luar": i}
            for i in range(20)
        ]
        + [
            {
                "known": 25,
                "questioned": 5,
                "stratum": "positive_same_topic",
                "label": 1,
                "luar": 99,
            },
            {
                "known": 25,
                "questioned": 5,
                "stratum": "positive_cross_topic",
                "label": 1,
                "luar": 99,
            },
        ]
    )
    protocol = {"pair_cells": {"primary": [25, 5], "secondary": []}}
    cutoff = threshold_table(rows, protocol, ["luar"])["25/5"]["luar"]

    assert cutoff["highest_forbidden_score"] == 18
    assert len(subset(rows, 25, 5, "positive_cross_topic")) == 21
    assert len(subset(rows, 25, 5, "all_positive")) == 22
