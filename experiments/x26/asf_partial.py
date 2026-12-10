"""Verify and report the authorized primary/core results while the panel runs."""

from pathlib import Path

import pandas as pd
from textstyle_eval.artifacts.io import check_checksums, sha256_file, write_checksums, write_json

from experiments.x26.asf_materialize import (
    FREEZE,
    data_for,
    directory,
    load,
    run_path,
    tag,
    threshold_lock,
)
from experiments.x26.asf_score import BASIC, NEGATIVE, basic_scores, check_metadata, report_cell


def main() -> None:
    protocol, frozen = load()
    lock = threshold_lock(protocol)
    data = data_for("confirmation", protocol)
    saved = directory() / "confirmation-basic.parquet"
    scores = pd.read_parquet(saved)
    check_metadata(scores, data)
    verification = basic_scores("confirmation", protocol, frozen, data)
    pd.testing.assert_frame_equal(scores, verification, rtol=0, atol=1e-12)
    strict = scores[scores.stratum.isin(["same_project", NEGATIVE])]
    assert [int((strict.label == value).sum()) for value in (1, 0)] == (
        protocol["population"]["primary_counts"]["confirmation"]
    )
    core_protocol = {
        **protocol,
        "panel": {
            **protocol["panel"],
            "descriptive": [name for name in protocol["panel"]["descriptive"] if name in BASIC],
        },
    }
    report = {
        "status": "Primary and saved core scores verified. Full panel pending.",
        "scope": "Strict same-project 25/5 confirmation.",
        "freeze_sha256": sha256_file(FREEZE),
        "thresholds_sha256": sha256_file(run_path("threshold_lock") / "thresholds.json"),
        "core_predictions_sha256": sha256_file(saved),
        "results": report_cell(
            strict, core_protocol, lock["thresholds"], bootstrap=True, paired=True
        ),
    }
    target = Path("artifacts/analyses") / ("x26_asf_primary_partial-" + tag())
    target.mkdir(exist_ok=True)
    write_json(target / "report.json", report)
    write_checksums(target)
    assert not check_checksums(target)
    print(target)


if __name__ == "__main__":
    main()
