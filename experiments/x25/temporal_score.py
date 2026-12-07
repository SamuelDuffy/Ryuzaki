"""Score and verify the two frozen X25c heads and the shared LUAR baseline."""

import argparse
import json
import pickle
import tempfile
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd
from textstyle_core.encoders.pooling import cosine as luar_cosine
from textstyle_eval.artifacts.io import check_checksums, sha256_file, write_checksums, write_json
from textstyle_eval.metrics import (
    author_grouped_bootstrap,
    confusion_at_threshold,
    paired_bootstrap,
    roc_auc,
    tpr_at_fpr,
)
from textstyle_eval.runner.run import hash_author

from experiments.x23.analyze import as_pairs, cosine, distribution_features, key
from experiments.x23.diagnose import BASE, FEATURES
from experiments.x23.plda import score as plda_score
from experiments.x25.screen import SIZE
from experiments.x25.temporal_cohort import (
    FREEZE,
    PROTOCOL,
    TEMPORAL,
    load_freeze,
    thresholds_run,
    validate_threshold_lock,
)
from experiments.x25.temporal_embed import input_id, read_cohort, read_vectors

ARMS = ["luar", "x23", "x25"]
NEGATIVE = "negative_same_topic"
POSITIVES = ["all_positive", "positive_same_topic", "positive_cross_topic"]


def checked_pickle(path: str, digest: str):
    source = Path(path)
    assert sha256_file(source) == digest
    with source.open("rb") as stream:
        return pickle.load(stream)


def predictions_file(cohort: str, primary_only: bool) -> Path:
    suffix = "primary" if primary_only else "full"
    return TEMPORAL / f"{cohort}-{suffix}-scores.parquet"


def predictions(cohort: str, primary_only: bool, protocol: dict, freeze: dict) -> pd.DataFrame:
    data = read_cohort(cohort)
    messages = data["messages"]
    style = read_vectors(cohort, "style")
    luar = read_vectors(cohort, "luar")
    candidates = protocol["comparators"]
    x23 = candidates["x23"]
    model = checked_pickle(x23["checkpoint"], x23["sha256"])["hdv_logistic"]
    plda = checked_pickle(x23["plda"], x23["plda_sha256"])
    assert freeze["feature_schema"]["x23"] == [*BASE, "plda"]
    if not primary_only:
        modern = read_vectors(cohort, "modern")
        multi = read_vectors(cohort, "multi")
        x25 = candidates["x25"]
        challenger = checked_pickle(x25["checkpoint"], x25["sha256"])
        assert challenger["selected"] == x25["selection"]
        assert challenger["routing"][x25["route"]]["use_candidate"]
        assert challenger["genres"] == freeze["feature_schema"]["x25_genre_order"]
        assert challenger["feature_names"] == freeze["feature_schema"]["x25"]
        assert challenger["feature_names"] == [
            name
            for name in FEATURES["full"][:-1]
            if name not in {size.replace("style_", "multilingual_") for size in SIZE}
        ]
        scaler, head = challenger["fit"]
    rows = []
    x23_features, x25_features = [], []
    salt = sha256_file(FREEZE)
    for pair in data["pairs"]:
        ids = (pair["message_ids_a"], pair["message_ids_b"])
        vectors = [luar[input_id("luar", group, messages)] for group in ids]
        raw = luar_cosine(*vectors)
        assert raw is not None
        keys = [[key(messages[mid]) for mid in group] for group in ids]
        style_sides = [np.stack([style[digest] for digest in group]) for group in keys]
        distribution = distribution_features(*style_sides)
        common = [*distribution, raw, raw * distribution[0]]
        x23_features.append([*common, plda_score(*style_sides, plda, "forum")])
        if not primary_only:
            modern_score = cosine(*(modern[input_id("modern", group, messages)] for group in ids))
            multi_sides = [np.stack([multi[digest] for digest in group]) for group in keys]
            multilingual = distribution_features(*multi_sides)
            assert np.array_equal(distribution[-2:], multilingual[-2:])
            x25_features.append([*common, modern_score, raw * modern_score, *multilingual[:-2]])
        rows.append(
            {
                "pair_id": pair["pair_id"],
                "author_a": hash_author(pair["author_a"], salt),
                "author_b": hash_author(pair["author_b"], salt),
                "known": pair["messages_per_side"],
                "questioned": pair["questioned_size"] or pair["messages_per_side"],
                "stratum": pair["stratum"],
                "label": pair["label"],
                "luar": raw,
            }
        )
    out = pd.DataFrame(rows)
    out["x23"] = model.predict_proba(np.asarray(x23_features))[:, 1]
    if not primary_only:
        # The original X25 head scales the shared features before forming the
        # frozen, genre-ordered interaction blocks.
        standard = scaler.transform(pd.DataFrame(x25_features, columns=challenger["feature_names"]))
        identity = np.zeros((len(out), len(challenger["genres"])))
        identity[:, challenger["genres"].index(x25["route"])] = 1.0
        interactions = (identity[:, :, None] * standard[:, None, :]).reshape(len(out), -1)
        combined = np.concatenate((standard, identity, interactions), axis=1)
        assert combined.shape[1] == head.n_features_in_
        out["x25"] = head.predict_proba(combined)[:, 1]
    assert out.pair_id.is_unique and np.isfinite(out[ARMS[: 2 if primary_only else 3]]).all().all()
    return out


def calibrate_negatives(scores) -> dict:
    negative = np.asarray(scores, dtype=np.float64)
    assert negative.ndim == 1 and np.isfinite(negative).all()
    count = len(negative)
    budget = count // 20
    if budget < 1:
        raise ValueError("fewer than 20 Q2 negatives for a 5% threshold")
    forbidden = float(np.sort(negative)[::-1][budget])
    threshold = float(np.nextafter(forbidden, np.inf))
    fp = int(np.count_nonzero(negative >= threshold))
    assert fp <= budget
    return {
        "threshold": threshold,
        "highest_forbidden_score": forbidden,
        "n_negatives": count,
        "allowed_false_positives": budget,
        "false_positives": fp,
        "empirical_fpr": fp / count,
    }


def pair_cells(protocol: dict) -> list[tuple[int, int]]:
    c = protocol["pair_cells"]
    return [(k, q) for k, q in [c["primary"], *c["secondary"]]]


def subset(df: pd.DataFrame, k: int, q: int, positive: str) -> pd.DataFrame:
    size = (df.known == k) & (df.questioned == q)
    allowed = df.label == 1 if positive == "all_positive" else df.stratum == positive
    return df[size & (allowed | (df.stratum == NEGATIVE))]


def threshold_table(df: pd.DataFrame, protocol: dict, arms: list[str]) -> dict:
    table = {}
    for k, q in pair_cells(protocol):
        negative = df[(df.known == k) & (df.questioned == q) & (df.stratum == NEGATIVE)]
        assert (negative.label == 0).all()
        table[f"{k}/{q}"] = {arm: calibrate_negatives(negative[arm]) for arm in arms}
    return table


def rate_records(df, arm, threshold, threshold_source, stats, bootstraps: bool) -> dict:
    pairs = as_pairs(df, arm)

    def confusion(p):
        return confusion_at_threshold(p, threshold, threshold_source=threshold_source)

    counts = confusion(pairs)
    rates = {"tpr": counts.tpr, "fpr": counts.fpr}
    if bootstraps:
        for rate in rates:
            rates[rate] = author_grouped_bootstrap(
                pairs,
                lambda p, name=rate: getattr(confusion(p), name),
                n_resamples=stats["resamples"],
                seed=stats["seed"],
                ci_level=stats["descriptive_ci"],
            )
    return {
        "counts": {rate: getattr(counts, rate) for rate in ("tp", "fp", "tn", "fn")},
        **{name: record.model_dump(mode="json") for name, record in rates.items()},
    }


def report_metrics(df, protocol, thresholds, arms, *, confirmation) -> dict:
    stats = protocol["metrics"]
    result = {}
    for k, q in pair_cells(protocol):
        cell_name = f"{k}/{q}"
        cells = {}
        for positive in POSITIVES:
            cell = subset(df, k, q, positive)
            cell_stats = {}
            for arm in arms:
                pairs = as_pairs(cell, arm)
                fit = thresholds[cell_name][arm]
                rank = tpr_at_fpr(pairs, stats["oracle_fpr"])
                fixed = rate_records(
                    cell,
                    arm,
                    fit["threshold"],
                    f"{thresholds_run().name}, Q2 {cell_name}, {arm}",
                    stats,
                    confirmation,
                )
                cell_stats[arm] = {
                    "tpr_at_oracle_fpr5": rank.model_dump(mode="json"),
                    "roc_auc": roc_auc(pairs).model_dump(mode="json"),
                    "at_frozen_q2_threshold": fixed,
                }
                if confirmation and arm != "luar":
                    primary = [k, q] == protocol["pair_cells"][
                        "primary"
                    ] and positive == "all_positive"
                    delta = paired_bootstrap(
                        pairs,
                        as_pairs(cell, "luar"),
                        lambda pair_set: tpr_at_fpr(pair_set, stats["oracle_fpr"]),
                        n_resamples=stats["resamples"],
                        seed=stats["seed"],
                        ci_level=stats["primary_comparison_ci" if primary else "descriptive_ci"],
                    ).model_dump(mode="json")
                    cell_stats[arm]["paired_oracle_difference_vs_luar"] = delta
            cells[positive] = {
                "n_pairs": len(cell),
                "n_positive": int((cell.label == 1).sum()),
                "n_negative": int((cell.label == 0).sum()),
                "n_authors": len(set(cell.author_a) | set(cell.author_b)),
                "arms": cell_stats,
            }
        result[cell_name] = cells
    return result


def q2_thresholds(df: pd.DataFrame, protocol: dict) -> None:
    output = thresholds_run()
    if output.is_dir():
        verify()
        return
    thresholds = threshold_table(df, protocol, ARMS)
    data = read_cohort("q2")
    publish(
        output,
        df,
        thresholds={
            "frozen_at": datetime.now(UTC).isoformat(),
            "protocol_sha256": sha256_file(PROTOCOL),
            "freeze_sha256": sha256_file(FREEZE),
            "pair_manifest_hash": data["manifest_hash"],
            "thresholds": thresholds,
        },
        report={
            "audit": data["summary"],
            "cells": report_metrics(
                df,
                protocol,
                thresholds,
                ARMS,
                confirmation=False,
            ),
        },
    )
    validate_threshold_lock(protocol)
    print(output, "all Q2 thresholds frozen", flush=True)


def q3_report(df: pd.DataFrame, protocol: dict) -> None:
    validate_threshold_lock(protocol)
    output = Path("artifacts/runs") / f"x25c_q3_confirmation-{sha256_file(PROTOCOL)[:8]}"
    if output.is_dir():
        verify(output)
        return
    lock_dir = thresholds_run()
    q2 = pd.read_parquet(lock_dir / "predictions.parquet")
    assert not (set(df.author_a) | set(df.author_b)) & (set(q2.author_a) | set(q2.author_b))
    lock = json.loads((lock_dir / "thresholds.json").read_text())
    data = read_cohort("q3")
    report = {
        "audit": data["summary"],
        "pair_manifest_hash": data["manifest_hash"],
        "thresholds_run": lock_dir.name,
        "thresholds_sha256": sha256_file(lock_dir / "thresholds.json"),
        "protocol_sha256": sha256_file(PROTOCOL),
        "cells": report_metrics(df, protocol, lock["thresholds"], ARMS, confirmation=True),
    }
    publish(output, df, report=report)
    print(output, "complete", flush=True)


def publish(output: Path, predictions: pd.DataFrame, **documents: dict) -> None:
    with tempfile.TemporaryDirectory(dir=output.parent, prefix=f".{output.name}-") as scratch:
        stage = Path(scratch) / output.name
        stage.mkdir()
        predictions.to_parquet(stage / "predictions.parquet", index=False)
        for name, body in documents.items():
            write_json(stage / f"{name}.json", body)
        write_checksums(stage)
        stage.rename(output)


def verify(q3: Path | None = None) -> None:
    protocol, _ = load_freeze()
    validate_threshold_lock(protocol)
    run = thresholds_run()
    lock = json.loads((run / "thresholds.json").read_text())
    q2 = pd.read_parquet(run / "predictions.parquet")
    verify_population("q2", q2, lock["pair_manifest_hash"])
    assert threshold_table(q2, protocol, ARMS) == lock["thresholds"]
    assert json.loads((run / "report.json").read_text())["cells"] == report_metrics(
        q2,
        protocol,
        lock["thresholds"],
        ARMS,
        confirmation=False,
    )
    if q3 is not None:
        assert not check_checksums(q3)
        source = json.loads((q3 / "report.json").read_text())
        assert source["protocol_sha256"] == sha256_file(PROTOCOL)
        assert source["thresholds_sha256"] == sha256_file(run / "thresholds.json")
        final = pd.read_parquet(q3 / "predictions.parquet")
        verify_population("q3", final, source["pair_manifest_hash"])
        assert not (set(q2.author_a) | set(q2.author_b)) & (
            set(final.author_a) | set(final.author_b)
        )
        assert source["cells"] == report_metrics(
            final,
            protocol,
            lock["thresholds"],
            ARMS,
            confirmation=True,
        )
    print("OK checksums, populations, frozen thresholds, point metrics, and bootstrap intervals")


def verify_population(cohort: str, scores: pd.DataFrame, manifest_hash: str) -> None:
    data = read_cohort(cohort)
    assert data["manifest_hash"] == manifest_hash
    salt = sha256_file(FREEZE)
    expected = pd.DataFrame(
        [
            {
                "pair_id": pair["pair_id"],
                "author_a": hash_author(pair["author_a"], salt),
                "author_b": hash_author(pair["author_b"], salt),
                "known": pair["messages_per_side"],
                "questioned": pair["questioned_size"] or pair["messages_per_side"],
                "stratum": pair["stratum"],
                "label": pair["label"],
            }
            for pair in data["pairs"]
        ]
    )
    pd.testing.assert_frame_equal(expected, scores[expected.columns], check_exact=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=["q2", "q3", "verify"])
    parser.add_argument("--primary-only", action="store_true")
    parser.add_argument("--run", type=Path)
    args = parser.parse_args()
    if args.stage == "verify":
        verify(args.run)
        return
    protocol, freeze = load_freeze()
    if args.stage == "q3":
        validate_threshold_lock(protocol)
    output = predictions_file(args.stage, args.primary_only)
    if output.exists():
        df = pd.read_parquet(output)
    else:
        df = predictions(args.stage, args.primary_only, protocol, freeze)
        temporary = output.with_suffix(".tmp")
        df.to_parquet(temporary, index=False)
        temporary.replace(output)
    if args.primary_only:
        print(args.stage, "primary scores saved;", len(df), "aligned pairs", flush=True)
    elif args.stage == "q2":
        q2_thresholds(df, protocol)
    else:
        q3_report(df, protocol)


if __name__ == "__main__":
    main()
