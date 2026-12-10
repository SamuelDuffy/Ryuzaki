import pandas as pd
import pytest

from experiments.x26 import asf_materialize
from experiments.x26.asf_embed import padded_batches
from experiments.x26.asf_score import calibrate_panel


def test_asf_padding_batches_respect_length_budget():
    ids = {name: [0] * length for name, length in (("a", 79), ("b", 1185), ("c", 4079), ("d", 81))}
    batches = list(padded_batches(ids, {"batch": 4, "max_padded_tokens": 4096}))
    assert batches == [["a", "d", "b"], ["c"]]
    assert all(len(batch) * max(len(ids[key]) for key in batch) <= 4096 for batch in batches)


def test_confirmation_input_is_blocked_without_the_full_threshold_lock(tmp_path, monkeypatch):
    monkeypatch.setattr(asf_materialize, "run_path", lambda _: tmp_path / "missing")
    with pytest.raises(AssertionError, match="requires every frozen calibration threshold"):
        asf_materialize.data_for("confirmation", {})


def test_asf_calibrates_every_arm_only_from_the_shared_negative_rows():
    frame = pd.DataFrame(
        {
            "label": [0] * 20 + [1],
            "stratum": ["negative_same_project"] * 20 + ["same_project"],
            "x26": [float(i) for i in range(20)] + [99.0],
            "luar128": [float(i) / 20 for i in range(20)] + [1.0],
        }
    )
    protocol = {
        "panel": {"primary": ["x26", "luar128"], "descriptive": []},
        "population": {"primary_counts": {"calibration": [1, 20]}},
    }
    thresholds = calibrate_panel(frame, protocol)
    assert thresholds["x26"]["highest_forbidden_score"] == 18
    assert thresholds["luar128"]["highest_forbidden_score"] == 0.9
    assert all(
        row["n_negatives"] == 20 and row["false_positives"] == 1 for row in thresholds.values()
    )
