"""Recompute X23 ranking metrics and verify author separation and checksums."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd
from textstyle_eval.artifacts.io import check_checksums
from textstyle_eval.metrics import PairSet, roc_auc, tpr_at_fpr


def authors(df: pd.DataFrame) -> set[str]:
    return set(df.author_a) | set(df.author_b)


def verify_screen(df: pd.DataFrame, report: dict) -> None:
    dev = df[df.half == "development"]
    ev = df[df.half == "confirmation"]
    assert not authors(dev) & authors(ev)
    count = 0
    for row in report["results"]:
        cell = ev[
            (ev.genre == row["genre"])
            & (ev.known == row["known"])
            & (ev.questioned == row["questioned"])
        ]
        cell = cell[(cell.label == 1) | (cell.stratum == row["negative_stratum"])]
        assert len(cell) == row["n_pairs"]
        for col, stored in row["arms"].items():
            assert np.isfinite(cell[col]).all()
            p = PairSet.from_arrays(
                cell[col],
                cell.label,
                cell.author_a,
                cell.author_b,
                score_semantics="uncalibrated_similarity",
            )
            for metric, record in [
                ("tpr_at_fpr_0_05", tpr_at_fpr(p, 0.05)),
                ("roc_auc", roc_auc(p)),
            ]:
                assert record.value == stored[metric]["value"]
                assert record.result_status == stored[metric]["result_status"]
            count += 1
    print("OK checksums, author separation, finite predictions,", count, "cell/arm metric pairs")


def verify_confirmation(run: Path, df: pd.DataFrame, report: dict) -> None:
    ablation_dir = run.parent / report["ablation_run"]
    assert not check_checksums(ablation_dir)
    ablation = json.loads((ablation_dir / "report.json").read_text())
    assert report["plda_sha256"] == ablation["checkpoint_hashes"]["plda-v1.pkl"]
    assert not authors(df) & authors(pd.read_parquet(ablation_dir / "predictions.parquet"))
    cells = report["spec"]["primary_cells"]
    assert set(df.genre) == set(report["results"]) == set(report["inputs"]) == set(cells)
    for genre, cell in df.groupby("genre"):
        assert np.isfinite(cell[["luar", "hdv_logistic"]]).all().all()
        assert cell.pair_id.is_unique
        source = run.parent / report["inputs"][genre]["baseline_run"]
        original = pd.read_parquet(source / "predictions.parquet")
        known, questioned = cells[genre]
        negative = ablation["protocol"]["negative_strata"][genre]
        original = original[
            (original.comparator == "E2")
            & (original.split == "train")
            & (original.messages_per_side == known)
            & (original.questioned_size == questioned)
            & ((original.label == 1) | (original.stratum == negative))
        ].rename(columns={"raw_score": "luar"})
        for column in ("author_a", "author_b"):
            original[column] = genre + "/" + original[column]
        columns = ["author_a", "author_b", "label", "luar"]
        pd.testing.assert_frame_equal(
            cell.set_index("pair_id").sort_index()[columns],
            original.set_index("pair_id").sort_index()[columns],
            check_exact=True,
        )
        result = report["results"][genre]
        baseline_check = report["inputs"][genre]["baseline_reproduction"]
        assert len(cell) == result["n_pairs"] == baseline_check["pairs_checked"]
        assert baseline_check["cache_misses"] == 0 and baseline_check["max_abs_error"] < 1e-5
        assert len(authors(cell)) == result["n_authors"]
        for arm, prefix in (("luar", "luar"), ("hdv_logistic", "hdv")):
            pairs = PairSet.from_arrays(
                cell[arm],
                cell.label,
                cell.author_a,
                cell.author_b,
                pair_ids=cell.pair_id,
                score_semantics="uncalibrated_similarity",
            )
            assert tpr_at_fpr(pairs, 0.05).model_dump(mode="json") == result[f"{prefix}_tpr"]
            assert roc_auc(pairs).value == result[f"{prefix}_auc"]
        expected_difference = result["hdv_tpr"]["value"] - result["luar_tpr"]["value"]
        assert result["paired_difference"]["value"] == expected_difference
    print("OK checksums, author separation, original TRAIN baselines, and point metrics")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    args = parser.parse_args()
    assert not check_checksums(args.run)
    df = pd.read_parquet(args.run / "predictions.parquet")
    report = json.loads((args.run / "report.json").read_text())
    if "ablation_run" in report:
        verify_confirmation(args.run, df, report)
    else:
        verify_screen(df, report)


if __name__ == "__main__":
    main()
