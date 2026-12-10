"""Apply the frozen ASF panel, lock calibration cutoffs, and verify confirmation."""

import argparse
import json
from datetime import UTC, datetime

import numpy as np
import pandas as pd
from textstyle_core.encoders.pooling import cosine
from textstyle_eval.artifacts.io import check_checksums, sha256_file
from textstyle_eval.metrics import confusion_at_threshold, paired_bootstrap, roc_auc, tpr_at_fpr

from experiments.x23.analyze import as_pairs, distribution_features, key
from experiments.x23.diagnose import BASE
from experiments.x23.plda import score as plda_score
from experiments.x25.temporal_discordance import decision_pairs
from experiments.x25.temporal_score import (
    calibrate_negatives,
    checked_pickle,
    publish,
    rate_records,
)
from experiments.x26.asf_embed import model_input_key, required_collections, vectors_for
from experiments.x26.asf_materialize import (
    FREEZE,
    PAIRS,
    PLDA,
    PROTOCOL,
    X23,
    all_arms,
    data_for,
    directory,
    load,
    run_path,
    threshold_lock,
    x26_checkpoint,
)

BASIC = ("luar32", "luar128", "style128", "x23", "x26")
NEGATIVE = "negative_same_project"
SUBSETS = ("same_project", "mixed_with_project_overlap", "disjoint_projects", "all_positive")


def rows_for(data: dict) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                field: pair[field]
                for field in ("pair_id", "author_a", "author_b", "label", "stratum", "project")
            }
            for pair in data["pairs"]
        ]
    )


def basic_scores(phase: str, protocol: dict, frozen: dict, data: dict) -> pd.DataFrame:
    fit = protocol["fit"]
    assert frozen["feature_schema"] == [*BASE, "plda"]
    model23 = checked_pickle(str(X23), fit["x23_sha256"])["hdv_logistic"]
    checkpoint = checked_pickle(str(x26_checkpoint()), fit["x26_sha256"])
    assert checkpoint["feature_order"] == frozen["feature_schema"]
    model26 = checkpoint["hdv_logistic"]
    plda = checked_pickle(str(PLDA), fit["plda_sha256"])
    modes = BASIC[:3]
    caches = {mode: vectors_for(phase, mode, protocol) for mode in modes}
    text = data["messages"]
    style_by_side = {}
    for ids in required_collections(data["pairs"]):
        style_by_side[ids] = np.stack([caches["style128"][key(text[mid])] for mid in ids])
    point = {mode: [] for mode in modes}
    fx23, fx26 = [], []
    for pair in data["pairs"]:
        ids = (tuple(pair["ids_a"]), tuple(pair["ids_b"]))
        a, b = (style_by_side[side] for side in ids)
        d = distribution_features(a, b)
        point["style128"].append(d[0])
        random_effect = plda_score(a, b, plda, fit["plda_genre"])
        for mode, features in (("luar32", fx23), ("luar128", fx26)):
            raw = cosine(*(caches[mode][model_input_key(mode, side, text)] for side in ids))
            assert raw is not None
            point[mode].append(raw)
            features.append([*d, raw, raw * d[0], random_effect])
    rows = rows_for(data)
    for mode, values in point.items():
        rows[mode] = values
    rows["x23"] = model23.predict_proba(np.asarray(fx23))[:, 1]
    rows["x26"] = model26.predict_proba(np.asarray(fx26))[:, 1]
    assert rows.pair_id.is_unique and np.isfinite(rows[list(BASIC)]).all().all()
    return rows


def add_baselines(phase: str, protocol: dict, data: dict, rows: pd.DataFrame) -> pd.DataFrame:
    out = rows.copy()
    text = data["messages"]
    collections = required_collections(data["pairs"])
    for mode in sorted(all_arms(protocol) - set(BASIC)):
        vecs = vectors_for(phase, mode, protocol)
        if mode == "modern4096":
            sides = {ids: vecs[model_input_key(mode, ids, text)] for ids in collections}
        else:
            sides = {
                ids: np.stack([vecs[key(text[mid])] for mid in ids]).mean(axis=0)
                for ids in collections
            }
        out[mode] = [
            cosine(sides[tuple(row["ids_a"])], sides[tuple(row["ids_b"])]) for row in data["pairs"]
        ]
    assert np.isfinite(out[sorted(all_arms(protocol))]).all().all()
    return out


def check_metadata(df: pd.DataFrame, data: dict) -> None:
    expected = rows_for(data)
    pd.testing.assert_frame_equal(df[expected.columns], expected, check_exact=True)


def calibrate_panel(df: pd.DataFrame, protocol: dict) -> dict:
    eligible = df[df.stratum == NEGATIVE]
    assert (eligible.label == 0).all()
    assert len(eligible) == protocol["population"]["primary_counts"]["calibration"][1]
    return {arm: calibrate_negatives(eligible[arm]) for arm in sorted(all_arms(protocol))}


def report_cell(df: pd.DataFrame, protocol: dict, fits: dict, *, bootstrap: bool, paired: bool):
    stats = protocol["analysis"]
    source = run_path("threshold_lock").name
    arms = {}
    for name in sorted(all_arms(protocol)):
        raw = as_pairs(df, name)
        cutoff = fits[name]["threshold"]
        arms[name] = {
            "oracle_tpr": tpr_at_fpr(raw, stats["oracle_fpr"]).model_dump(mode="json"),
            "roc_auc": roc_auc(raw).model_dump(mode="json"),
            "at_frozen_threshold": rate_records(
                df,
                name,
                cutoff,
                f"{source} calibration negatives, {name}",
                {**stats, "descriptive_ci": stats["ci_level"]},
                bootstrap,
            ),
        }
    out = {
        "n_positive": int((df.label == 1).sum()),
        "n_negative": int((df.label == 0).sum()),
        "n_authors": len(set(df.author_a) | set(df.author_b)),
        "arms": arms,
    }
    if paired:
        candidate, baseline = protocol["panel"]["primary"]

        def oriented(row):
            return tpr_at_fpr(row, stats["oracle_fpr"])

        params = {
            "seed": stats["seed"],
            "n_resamples": stats["resamples"],
            "ci_level": stats["ci_level"],
        }
        ca = as_pairs(df, candidate)
        base = as_pairs(df, baseline)
        fixed = {
            arm: decision_pairs(df, df[arm].to_numpy() >= fits[arm]["threshold"])
            for arm in (candidate, baseline)
        }
        differences = {
            "oracle_tpr": paired_bootstrap(ca, base, oriented, **params).model_dump(mode="json"),
        }
        for metric in ("tpr", "fpr"):

            def measure(pairs, endpoint=metric):
                result = confusion_at_threshold(
                    pairs, 0.5, threshold_source="separate frozen Q2-style ASF cutoffs"
                )
                return getattr(result, endpoint)

            differences[f"fixed_{metric}"] = paired_bootstrap(
                fixed[candidate], fixed[baseline], measure, **params
            ).model_dump(mode="json")
        out["paired_x26_minus_luar128"] = differences
    return out


def metrics(df: pd.DataFrame, protocol: dict, fits: dict, *, evaluation: bool) -> dict:
    negatives = df.stratum == NEGATIVE
    result = {}
    for name in SUBSETS:
        positives = df.label == 1 if name == "all_positive" else df.stratum == name
        result[name] = report_cell(
            df[negatives | positives],
            protocol,
            fits,
            bootstrap=evaluation,
            paired=evaluation and name == "same_project",
        )
    strict = df[negatives | (df.stratum == "same_project")]
    projects = {
        project: report_cell(cell, protocol, fits, bootstrap=False, paired=False)
        for project, cell in strict.groupby("project")
    }
    return {"cells": result, "strict_per_project_descriptive": projects}


def check_fresh_authors(calibration: pd.DataFrame, confirmation: pd.DataFrame) -> None:
    prior = set(calibration.author_a) | set(calibration.author_b)
    newer = set(confirmation.author_a) | set(confirmation.author_b)
    assert not prior & newer


def write_scored(phase: str, protocol: dict, frozen: dict, *, basic_only: bool) -> None:
    data = data_for(phase, protocol)
    stage_cache = directory() / f"{phase}-basic.parquet"
    if stage_cache.is_file():
        basic = pd.read_parquet(stage_cache)
        check_metadata(basic, data)
    else:
        basic = basic_scores(phase, protocol, frozen, data)
        temp = stage_cache.with_suffix(".tmp")
        basic.to_parquet(temp, index=False)
        temp.replace(stage_cache)
    if basic_only:
        print(phase, "core arms scored on", len(basic), "pairs", flush=True)
        return
    evaluate = phase == "confirmation"
    output = run_path(phase if evaluate else "threshold_lock")
    if output.is_dir():
        assert not check_checksums(output)
        return
    rows = add_baselines(phase, protocol, data, basic)
    if evaluate:
        lock = threshold_lock(protocol)
        early = run_path("threshold_lock")
        check_fresh_authors(pd.read_parquet(early / "predictions.parquet"), rows)
        publish(
            output,
            rows,
            report={
                "status": "Prospective distinct-corpus ASF confirmation",
                "thresholds_sha256": sha256_file(early / "thresholds.json"),
                "freeze_sha256": sha256_file(FREEZE),
                "protocol_sha256": sha256_file(PROTOCOL),
                "scope": protocol["limits"],
                **metrics(rows, protocol, lock["thresholds"], evaluation=True),
            },
        )
    else:
        fits = calibrate_panel(rows, protocol)
        publish(
            output,
            rows,
            thresholds={
                "frozen_at": datetime.now(UTC).isoformat(),
                "freeze_sha256": sha256_file(FREEZE),
                "protocol_sha256": sha256_file(PROTOCOL),
                "pair_manifest_sha256": sha256_file(PAIRS),
                "thresholds": fits,
            },
            report={
                "status": "Calibration population summary",
                **metrics(rows, protocol, fits, evaluation=False),
            },
        )
        threshold_lock(protocol)
    print(output, flush=True)


def verify(protocol: dict, *, calibration_only: bool) -> None:
    lock = threshold_lock(protocol)
    early = run_path("threshold_lock")
    q2 = pd.read_parquet(early / "predictions.parquet")
    check_metadata(q2, data_for("calibration", protocol))
    assert calibrate_panel(q2, protocol) == lock["thresholds"]
    recorded = json.loads((early / "report.json").read_text())
    expected = metrics(q2, protocol, lock["thresholds"], evaluation=False)
    assert all(recorded[name] == record for name, record in expected.items())
    if not calibration_only:
        final = run_path("confirmation")
        assert not check_checksums(final)
        report = json.loads((final / "report.json").read_text())
        assert report["thresholds_sha256"] == sha256_file(early / "thresholds.json")
        got = pd.read_parquet(final / "predictions.parquet")
        check_metadata(got, data_for("confirmation", protocol))
        check_fresh_authors(q2, got)
        expected = metrics(got, protocol, lock["thresholds"], evaluation=True)
        assert all(report[name] == record for name, record in expected.items())
    print(
        "OK ASF pairing, author separation, frozen calibration, and metric recomputation",
        flush=True,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=["calibration", "confirmation", "verify"])
    parser.add_argument("--basic-only", action="store_true")
    parser.add_argument("--calibration-only", action="store_true")
    args = parser.parse_args()
    protocol, frozen = load()
    if args.stage == "verify":
        verify(protocol, calibration_only=args.calibration_only)
    else:
        write_scored(args.stage, protocol, frozen, basic_only=args.basic_only)


if __name__ == "__main__":
    main()
