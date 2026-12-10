"""Exploratory paired analysis of saved X25c decisions at frozen thresholds."""

import json
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd
from textstyle_eval.artifacts.io import check_checksums, sha256_file, write_checksums, write_json
from textstyle_eval.metrics import PairSet, confusion_at_threshold, paired_bootstrap
from textstyle_eval.metrics.bootstrap import _author_sampler

from experiments.x25.temporal_cohort import PROTOCOL, thresholds_run
from experiments.x25.temporal_score import subset


def decision_pairs(cell: pd.DataFrame, decisions: np.ndarray) -> PairSet:
    return PairSet.from_arrays(
        decisions,
        cell.label,
        cell.author_a,
        cell.author_b,
        pair_ids=cell.pair_id,
        score_semantics="fixed_threshold_decision",
    )


def compare_decisions(cell: pd.DataFrame, threshold_rows: dict, stats: dict) -> dict:
    decisions = {
        arm: cell[arm].to_numpy(dtype=np.float64) >= row["threshold"]
        for arm, row in threshold_rows.items()
    }
    baseline = decisions["luar"]
    baseline_pairs = decision_pairs(cell, baseline)
    labels = cell.label.to_numpy(dtype=bool)
    comparison = {}
    for arm in ("x23", "x25"):
        candidate = decisions[arm]
        candidate_pairs = decision_pairs(cell, candidate)
        groups = {}
        for group, mask, rate in (("positive", labels, "tpr"), ("negative", ~labels, "fpr")):
            counts = {
                "both_support": int((mask & candidate & baseline).sum()),
                "candidate_only": int((mask & candidate & ~baseline).sum()),
                "luar_only": int((mask & ~candidate & baseline).sum()),
                "neither_support": int((mask & ~candidate & ~baseline).sum()),
            }

            def decision_rate(pairs, name=rate):
                confusion = confusion_at_threshold(
                    pairs, 0.5, threshold_source="X25c frozen Q2 decisions"
                )
                return getattr(confusion, name)

            estimate = paired_bootstrap(
                candidate_pairs,
                baseline_pairs,
                decision_rate,
                n_resamples=stats["resamples"],
                seed=stats["seed"],
                ci_level=stats["primary_comparison_ci"],
            )
            assert np.isclose(
                estimate.value, (counts["candidate_only"] - counts["luar_only"]) / mask.sum()
            )
            groups[group] = {"discordance": counts, "difference": estimate.model_dump(mode="json")}
        comparison[arm] = groups
    return comparison


def distribution(values) -> dict:
    numbers = np.asarray(list(values))
    lo, median, hi = np.quantile(numbers, [0.025, 0.5, 0.975])
    return {
        "min": int(numbers.min()),
        "p025": float(lo),
        "median": float(median),
        "p975": float(hi),
        "max": int(numbers.max()),
    }


def author_support(cell: pd.DataFrame, stats: dict) -> dict:
    positive = cell[cell.label == 1]
    negative = cell[cell.label == 0]
    positive_authors = Counter(positive.author_a)
    degrees = Counter([*negative.author_a, *negative.author_b])
    dyads = Counter(
        tuple(sorted(pair)) for pair in zip(negative.author_a, negative.author_b, strict=True)
    )
    samples = decision_pairs(cell, cell.luar.to_numpy())
    sampler = _author_sampler(samples)
    rng = np.random.default_rng(stats["seed"])
    unique_negatives, weighted_negatives, unique_authors = [], [], []
    for _ in range(stats["resamples"]):
        sampled = sampler(rng)
        valid = sampled[~samples.labels[sampled]]
        unique_negatives.append(len(np.unique(valid)))
        weighted_negatives.append(len(valid))
        unique_authors.append(len(set(samples.author_a[sampled]) | set(samples.author_b[sampled])))
    return {
        "positive_authors": len(positive_authors),
        "positive_author_pair_count_histogram": dict(
            sorted(Counter(positive_authors.values()).items())
        ),
        "negative_authors": len(degrees),
        "negative_author_degree_histogram": dict(sorted(Counter(degrees.values()).items())),
        "unique_unordered_negative_author_dyads": len(dyads),
        "negative_dyad_multiplicity_histogram": dict(sorted(Counter(dyads.values()).items())),
        "pair_supported_authors_per_resample": distribution(unique_authors),
        "distinct_original_negative_rows_per_resample": distribution(unique_negatives),
        "multiplicity_weighted_negative_rows_per_resample": distribution(weighted_negatives),
        "oracle_false_positive_budget_in_original_rows": len(negative) // 20,
    }


def main() -> None:
    protocol = json.loads(PROTOCOL.read_text())
    q2 = thresholds_run()
    q3 = q2.parent / f"x25c_q3_confirmation-{sha256_file(PROTOCOL)[:8]}"
    assert not check_checksums(q2) and not check_checksums(q3)
    report = json.loads((q3 / "report.json").read_text())
    thresholds_path = q2 / "thresholds.json"
    assert report["thresholds_sha256"] == sha256_file(thresholds_path)
    k, q = protocol["pair_cells"]["primary"]
    cell_name = f"{k}/{q}"
    locked = json.loads(thresholds_path.read_text())["thresholds"][cell_name]
    saved = q3 / "predictions.parquet"
    cell = subset(pd.read_parquet(saved), k, q, "all_positive")
    stats = protocol["metrics"]
    outcome = report["cells"][cell_name]["all_positive"]
    payload = {
        "status": "exploratory comparison of saved Q3 scores at the frozen Q2 thresholds",
        "cell": cell_name,
        "confirmation_predictions_sha256": sha256_file(saved),
        "thresholds_sha256": sha256_file(thresholds_path),
        "n_positive": outcome["n_positive"],
        "n_negative": outcome["n_negative"],
        "n_authors": outcome["n_authors"],
        "fixed_threshold_paired_comparisons": compare_decisions(cell, locked, stats),
        "author_support": author_support(cell, stats),
        "existing_oracle_bootstrap": {
            arm: outcome["arms"][arm]["paired_oracle_difference_vs_luar"] for arm in ("x23", "x25")
        },
    }
    destination = Path("artifacts/analyses") / f"x25c_fixed_threshold-{sha256_file(saved)[:8]}"
    destination.mkdir(exist_ok=True)
    path = destination / "report.json"
    if path.exists():
        assert json.loads(path.read_text()) == json.loads(json.dumps(payload)), (
            "saved analysis differs"
        )
    else:
        write_json(path, payload)
        write_checksums(destination)
    assert not check_checksums(destination)
    print(destination)


if __name__ == "__main__":
    main()
