"""Summarize saved X23 scores and frozen features without fitting or remote inference."""

import argparse
import gzip
import json
import pickle
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd
from textstyle_eval.artifacts.io import check_checksums, sha256_file, write_json
from transformers import AutoTokenizer

if __package__:
    from .analyze import PROTOCOL, ROOT, half, make_features
    from .encode import MODELS
else:
    from analyze import PROTOCOL, ROOT, half, make_features
    from encode import MODELS

RUNS = {
    "ablation": "x23_architecture_ablation-ea69d847",
    "full": "x23_full-f70aec10",
}
DISTRIBUTION_FEATURES = [
    "centroid_cosine",
    "cross_message_cosine_mean",
    "within_collection_cosine_sum",
    "within_collection_cosine_absolute_difference",
    "negative_centroid_squared_distance",
    "negative_polynomial_kernel_mmd",
    "negative_uncertainty_scaled_centroid_distance",
    "negative_standard_deviation_squared_distance",
    "cross_message_cosine_q10",
    "cross_message_cosine_q50",
    "cross_message_cosine_q90",
    "matching_coverage_q10",
    "matching_coverage_q50",
    "matching_coverage_q90",
    "log_min_collection_size",
    "log_max_collection_size",
]
STYLE = [f"style_{name}" for name in DISTRIBUTION_FEATURES]
MULTILINGUAL = [f"multilingual_{name}" for name in DISTRIBUTION_FEATURES]
BASE = [*STYLE, "luar", "luar_times_style_centroid_cosine"]
FEATURES = {
    "ablation": [*BASE, "plda"],
    "full": [*BASE, "modern", "modern_times_luar", *MULTILINGUAL, "plda"],
}


def regression_rows(report: dict) -> list[dict]:
    """Preserve positive, negative, and insufficient results by size and genre."""
    rows = []
    for result in report["results"]:
        base = result["arms"]["luar"]
        for arm, scores in result["arms"].items():
            if arm == "luar":
                continue
            row = {key: value for key, value in result.items() if key != "arms"}
            row["arm"] = arm
            for metric in ("tpr_at_fpr_0_05", "roc_auc"):
                reference = base[metric]["value"]
                value = scores[metric]["value"]
                row[metric] = {
                    "luar": reference,
                    "arm": value,
                    "delta": value - reference
                    if value is not None and reference is not None
                    else None,
                    "status": scores[metric]["result_status"],
                }
            rows.append(row)
    return rows


def summarize_features(metadata: pd.DataFrame, values: pd.DataFrame) -> list[dict]:
    summaries = []
    for (genre, split, label), group in metadata.groupby(["genre", "half", "label"]):
        data = values.loc[group.index]
        statistics = pd.DataFrame(
            {
                "mean": data.mean(),
                "std": data.std(ddof=0),
                "p05": data.quantile(0.05),
                "median": data.median(),
                "p95": data.quantile(0.95),
            }
        )
        summaries.append(
            {
                "genre": genre,
                "half": split,
                "same_author": bool(label),
                "pairs": len(group),
                "features": statistics.to_dict(orient="index"),
            }
        )
    return summaries


def collection_token_lengths(tokenizer, texts: list[str]) -> list[int]:
    lengths = []
    for start in range(0, len(texts), 256):
        batch = tokenizer(texts[start : start + 256], truncation=False, verbose=False)
        lengths.extend(map(len, batch["input_ids"]))
    return lengths


def truncation(genres: list[str], protocol: dict) -> dict:
    results = {}
    for model, (repository, revision, limit) in MODELS.items():
        path = Path("data/hf_cache") / ("models--" + repository.replace("/", "--")) / "snapshots"
        tokenizer = AutoTokenizer.from_pretrained(
            path / revision, local_files_only=True, trust_remote_code=False
        )
        rows = {}
        for genre in genres:
            with gzip.open(ROOT / f"{genre}.json.gz", "rt") as stream:
                data = json.load(stream)
            known, questioned = protocol["primary_cells"][genre]
            negative = protocol["negative_strata"][genre]
            primary_inputs: Counter[str] = Counter()
            unique = set() if model == "modern" else set(data["messages"].values())
            for pair in data["pairs"]:
                texts = [
                    [data["messages"][msg] for msg in pair[f"ids_{side}"]] for side in ("a", "b")
                ]
                inputs = (
                    ["\n\n\n".join(side) for side in texts]
                    if model == "modern"
                    else texts[0] + texts[1]
                )
                if model == "modern":
                    unique.update(inputs)
                if (
                    [len(side) for side in texts] == [known, questioned]
                    and (pair["label"] == 1 or pair["stratum"] == negative)
                    and all(half(genre, pair[f"author_{side}"]) == 1 for side in ("a", "b"))
                ):
                    primary_inputs.update(inputs)
            unique_texts = list(unique)
            lengths = collection_token_lengths(tokenizer, unique_texts)
            clipped = {
                text for text, length in zip(unique_texts, lengths, strict=True) if length > limit
            }
            rows[genre] = {
                "unique_inputs": len(unique),
                "unique_inputs_truncated": len(clipped),
                "unique_input_token_length_median": float(np.median(lengths)),
                "unique_input_token_length_p95": float(np.quantile(lengths, 0.95)),
                "primary_confirmation_input_occurrences": primary_inputs.total(),
                "primary_confirmation_input_occurrences_truncated": sum(
                    primary_inputs[text] for text in clipped
                ),
            }
        results[model] = {"local_revision": revision, "token_limit": limit, "genres": rows}
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    runs = Path("artifacts/runs")
    protocol = json.loads(PROTOCOL.read_text())
    genres = list(protocol["primary_cells"])
    df, array = make_features(genres, modern=True, hierarchy=True, multilingual=True, plda=True)
    values = pd.DataFrame(array, columns=FEATURES["full"])
    baseline = json.loads(Path(__file__).with_name("additional-confirmation.json").read_text())
    results = {}
    for flavor, run_name in RUNS.items():
        run = runs / run_name
        assert not check_checksums(run)
        checkpoint = ROOT / f"{run_name}.pkl"
        checkpoint_hash = sha256_file(checkpoint)
        if flavor == "ablation":
            assert checkpoint_hash == baseline["model_sha256"]
        with checkpoint.open("rb") as stream:
            model = pickle.load(stream)["hdv_logistic"]
        scaler, head = model
        names = FEATURES[flavor]
        x = values[names].to_numpy()
        predicted = model.predict_proba(x)[:, 1]
        saved = pd.read_parquet(run / "predictions.parquet").set_index(["genre", "pair_id"])
        keys = pd.MultiIndex.from_frame(df[["genre", "pair_id"]])
        max_error = float(np.max(np.abs(predicted - saved.loc[keys, "hdv_logistic"].to_numpy())))
        assert max_error < 1e-9
        report = json.loads((run / "report.json").read_text())
        results[flavor] = {
            "run": run_name,
            "checkpoint_sha256": checkpoint_hash,
            "score_max_abs_error": max_error,
            "intercept": float(head.intercept_[0]),
            "coefficients": [
                {
                    "feature": name,
                    "standardized_coefficient": float(coefficient),
                    "development_scaler_mean": float(mean),
                    "development_scaler_scale": float(scale),
                }
                for name, coefficient, mean, scale in zip(
                    names, head.coef_[0], scaler.mean_, scaler.scale_, strict=True
                )
            ],
            "size_regressions": regression_rows(report),
        }
    primary = df.apply(
        lambda row: (
            [row.known, row.questioned] == protocol["primary_cells"][row.genre]
            and (row.label == 1 or row.stratum == protocol["negative_strata"][row.genre])
        ),
        axis=1,
    )
    write_json(
        args.output,
        {
            "run_diagnostics": results,
            "all_pair_feature_distributions": summarize_features(df, values),
            "primary_hard_pair_feature_distributions": summarize_features(df[primary], values),
            "truncation": truncation(genres, protocol),
        },
    )


if __name__ == "__main__":
    main()
