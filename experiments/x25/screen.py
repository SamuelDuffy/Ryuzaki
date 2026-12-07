"""Compare genre conditioning with author-disjoint cross-validation on X23 development."""

import argparse
import hashlib
import json
import pickle
from itertools import product
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler
from textstyle_eval.artifacts.io import check_checksums, sha256_file, write_checksums, write_json
from textstyle_eval.metrics import paired_bootstrap, roc_auc, tpr_at_fpr

from experiments.x23.analyze import ROOT, as_pairs, key, make_features
from experiments.x23.diagnose import BASE, FEATURES, RUNS
from experiments.x23.hierarchy import load
from experiments.x23.plda import fit as fit_plda
from experiments.x23.plda import score as score_plda

PROTOCOL = Path(__file__).with_name("protocol.json")
SIZE = ["style_log_min_collection_size", "style_log_max_collection_size"]
CENTROID = [
    "luar",
    "style_centroid_cosine",
    "luar_times_style_centroid_cosine",
    "modern",
    "modern_times_luar",
    "multilingual_centroid_cosine",
    *SIZE,
]


def author_fold(author: str, n_folds: int) -> int:
    digest = hashlib.sha256(f"X25-v1/{author}".encode()).hexdigest()
    return int(digest, 16) % n_folds


def canonical_features(genres: list[str]) -> tuple[pd.DataFrame, pd.DataFrame]:
    rows, raw = make_features(genres, modern=True, multilingual=True)
    columns = FEATURES["full"][:-1]
    assert columns[: len(BASE)] == BASE
    features = pd.DataFrame(raw, columns=columns)
    shared = [name.replace("style_", "multilingual_") for name in SIZE]
    assert np.array_equal(features[SIZE].to_numpy(), features[shared].to_numpy())
    assert features.columns.is_unique and np.isfinite(features).all().all()
    return rows, features.drop(columns=shared)


def primary_cell(df: pd.DataFrame, genre: str, protocol: dict) -> pd.DataFrame:
    known, questioned = protocol["primary_cells"][genre]
    return df[
        (df.genre == genre)
        & (df.known == known)
        & (df.questioned == questioned)
        & ((df.label == 1) | (df.stratum == protocol["negative_strata"][genre]))
    ]


def fit_predict(
    values: pd.DataFrame,
    identities: np.ndarray,
    target: pd.Series,
    train: pd.Series,
    test: pd.Series,
    family: str,
    penalty: float,
    config: dict,
) -> tuple[np.ndarray, tuple]:
    scaler = StandardScaler().fit(values.loc[train])
    x = scaler.transform(values)
    if family == "genre_interaction":
        interactions = (identities[:, :, None] * x[:, None, :]).reshape(len(x), -1)
        x = np.concatenate((x, identities, interactions), axis=1)
    estimator = LogisticRegression(
        C=penalty, max_iter=config["maximum_iterations"], class_weight=config["class_weight"]
    ).fit(x[train.to_numpy()], target[train])
    return estimator.predict_proba(x[test.to_numpy()])[:, 1], (scaler, estimator)


def plda_for_split(rows, train_authors, genres, loaded):
    authors, data, caches = loaded
    training = {
        genre: {
            name: vectors
            for name, vectors in authors[genre].items()
            if f"{genre}/{name}" in train_authors
        }
        for genre in genres
    }
    assert all(training.values())
    params = fit_plda(training)
    scores = {}
    for genre in genres:
        messages = data[genre]["messages"]
        cache = caches[genre]
        needed = set(rows.loc[rows.genre == genre, "pair_id"])
        for pair in data[genre]["pairs"]:
            if pair["pair_id"] in needed:
                sides = [
                    np.stack([cache[key(messages[msg])] for msg in pair[f"ids_{side}"]])
                    for side in ("a", "b")
                ]
                scores[(genre, pair["pair_id"])] = score_plda(*sides, params, genre)
    values = pd.Series(
        [
            scores[(genre, pair_id)]
            for genre, pair_id in rows[["genre", "pair_id"]].itertuples(index=False)
        ],
        index=rows.index,
    )
    return values, params


def evaluate(df: pd.DataFrame, columns: list[str], genres: list[str], protocol: dict) -> dict:
    results = {}
    for genre in genres:
        cell = primary_cell(df, genre, protocol)
        results[genre] = {}
        for column in columns:
            if cell.empty:
                results[genre][column] = {"tpr": None, "auc": None, "pairs": 0, "negatives": 0}
                continue
            pairs = as_pairs(cell, column)
            result = tpr_at_fpr(pairs, protocol["cv"]["fpr"])
            results[genre][column] = {
                "tpr": result.value,
                "auc": roc_auc(pairs).value,
                "pairs": len(cell),
                "authors": pairs.n_authors,
                "negatives": int((cell.label == 0).sum()),
                "status": result.result_status,
            }
    return results


def routes_for(name: str, folds: list[dict], genres: list[str], config: dict) -> dict:
    routes = {}
    for genre in genres:
        differences = []
        for fold in folds:
            baseline = fold[genre]["luar"]["tpr"]
            candidate = fold[genre][name]["tpr"]
            differences.append(
                candidate - baseline if baseline is not None and candidate is not None else None
            )
        valid = [value for value in differences if value is not None]
        mean = float(np.mean(valid)) if valid else None
        use_candidate = (
            len(valid) >= config["minimum_valid_folds_per_genre"]
            and mean is not None
            # Treat roundoff near the predeclared inclusive boundaries as equality.
            and mean + 1e-12 >= config["minimum_mean_tpr_gain"]
            and min(valid) + 1e-12 >= -config["maximum_fold_tpr_loss"]
        )
        routes[genre] = {
            "differences": differences,
            "mean": mean,
            "valid_folds": len(valid),
            "use_candidate": use_candidate,
        }
    return routes


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expanded", action="store_true")
    args = parser.parse_args()
    protocol = json.loads(PROTOCOL.read_text())
    freeze = json.loads(PROTOCOL.with_name("protocol-freeze.json").read_text())
    assert sha256_file(PROTOCOL) == freeze["protocol_sha256"]
    config = protocol["cv"]
    genres = list(protocol["primary_cells"])
    rows, features = canonical_features(genres)
    generated = {}
    expanded_protocol = None
    expanded_freeze = None
    if args.expanded:
        from experiments.x25.expand import SOURCES, expanded_features

        expanded_path = PROTOCOL.with_name("protocol-expanded.json")
        expanded_protocol = json.loads(expanded_path.read_text())
        expanded_freeze = json.loads(
            PROTOCOL.with_name("protocol-expanded-freeze.json").read_text()
        )
        assert all(
            sha256_file(PROTOCOL.with_name(filename)) == digest
            for filename, digest in expanded_freeze["protocol_sha256"].items()
        )
        extra_rows, extra_features, generated = expanded_features(
            lambda author: author_fold(author, config["folds"])
        )
        retained = ~((rows.half == "development") & rows.genre.isin(SOURCES) & (rows.label == 0))
        rows = pd.concat((rows[retained], extra_rows), ignore_index=True)
        features = pd.concat(
            (features[retained], extra_features[features.columns]), ignore_index=True
        )
    identities = np.column_stack([(rows.genre == genre).to_numpy() for genre in genres])
    group_a = rows.author_a.map(lambda name: author_fold(name, config["folds"]))
    group_b = rows.author_b.map(lambda name: author_fold(name, config["folds"]))
    development = rows.half == "development"
    partitioned = development & (group_a == group_b)
    families = {
        "centroid": CENTROID,
        "distribution": list(features.columns),
        "distribution_plda": [*features.columns, "plda"],
    }
    candidates = {
        f"{family}/{feature_set}/{penalty:g}": (family, feature_set, penalty)
        for family, feature_set, penalty in product(
            config["family"], config["features"], config["C"]
        )
    }
    loaded = load(genres)
    for genre, pairs in generated.items():
        loaded[1][genre]["pairs"].extend(pairs)
    folds, counts, fitted_plda = [], [], {}
    predictions = []
    for fold in range(config["folds"]):
        train = partitioned & (group_a != fold)
        test = partitioned & (group_a == fold)
        train_authors = set(rows.loc[train, "author_a"]) | set(rows.loc[train, "author_b"])
        test_authors = set(rows.loc[test, "author_a"]) | set(rows.loc[test, "author_b"])
        assert not train_authors & test_authors
        plda, fitted_plda[fold] = plda_for_split(rows[train | test], train_authors, genres, loaded)
        # Only training and validation rows participate in fitting and prediction.
        subset = train | test
        x = features.loc[subset].assign(plda=plda)
        result = rows[test].copy()
        for name, (family, feature_set, penalty) in candidates.items():
            result[name], _ = fit_predict(
                x[families[feature_set]],
                identities[subset.to_numpy()],
                rows.loc[subset, "label"],
                train[subset],
                test[subset],
                family,
                penalty,
                config,
            )
        folds.append(evaluate(result, ["luar", *candidates], genres, protocol))
        predictions.append(result.assign(fold=fold))
        counts.append(
            {
                "fit_authors": len(train_authors),
                "held_out_authors": len(test_authors),
                "fit_pairs": int(train.sum()),
                "held_out_pairs": int(test.sum()),
            }
        )
        print("Inner fold complete", fold, counts[-1], flush=True)

    routes = {name: routes_for(name, folds, genres, config) for name in candidates}
    macro = {}
    for name, routing in routes.items():
        values = [
            route["mean"] if route["use_candidate"] else 0.0
            for route in routing.values()
            if route["valid_folds"] >= config["minimum_valid_folds_per_genre"]
        ]
        macro[name] = float(np.mean(values)) if values else 0.0
    selected = min(
        candidates,
        key=lambda name: (
            -macro[name],
            len(families[candidates[name][1]]),
            candidates[name][0] != "global",
            candidates[name][2],
        ),
    )
    seen = rows[~development].copy()
    seen["selected"] = seen.luar
    fit_final = None
    if macro[selected] > 0:
        family, feature_set, penalty = candidates[selected]
        x = features.copy()
        if feature_set == "distribution_plda":
            train_authors = set(rows.loc[development, "author_a"]) | set(
                rows.loc[development, "author_b"]
            )
            x["plda"], fitted_plda["final"] = plda_for_split(rows, train_authors, genres, loaded)
        scores, fit_final = fit_predict(
            x[families[feature_set]],
            identities,
            rows.label,
            development,
            ~development,
            family,
            penalty,
            config,
        )
        use = seen.genre.map({g: r["use_candidate"] for g, r in routes[selected].items()})
        seen.loc[use, "selected"] = scores[use.to_numpy()]
    source = Path("artifacts/runs") / RUNS["ablation"]
    assert not check_checksums(source)
    old = pd.read_parquet(source / "predictions.parquet").set_index(["genre", "pair_id"])
    seen["frozen_x23_hdv"] = old.loc[
        pd.MultiIndex.from_frame(seen[["genre", "pair_id"]]), "hdv_logistic"
    ].to_numpy()
    report = {
        "protocol": protocol,
        "protocol_freeze": freeze,
        "program_sha256": sha256_file(Path(__file__)),
        "feature_sets": families,
        "fold_counts": counts,
        "fold_metrics": folds,
        "development_cross_fold_pairs_dropped": int((development & ~partitioned).sum()),
        "routes": routes,
        "macro_routed_gains": macro,
        "selected": selected if macro[selected] > 0 else "luar",
        "seen_exploratory_only": evaluate(
            seen, ["luar", "frozen_x23_hdv", "selected"], genres, protocol
        ),
    }
    if args.expanded:
        report["expanded_protocol"] = expanded_protocol
        report["expanded_freeze"] = expanded_freeze
        report["generated_negatives"] = {genre: len(pairs) for genre, pairs in generated.items()}
        report["selection_exploratory_intervals"] = []
        if macro[selected] > 0:
            for fold, predictions_in_fold in enumerate(predictions):
                for genre in genres:
                    if not routes[selected][genre]["use_candidate"]:
                        continue
                    cell = primary_cell(predictions_in_fold, genre, protocol)
                    if folds[fold][genre][selected]["tpr"] is None:
                        continue
                    interval = paired_bootstrap(
                        as_pairs(cell, selected),
                        as_pairs(cell, "luar"),
                        lambda pairs: tpr_at_fpr(pairs, config["fpr"]),
                        n_resamples=1000,
                        seed=2502,
                    )
                    report["selection_exploratory_intervals"].append(
                        {
                            "genre": genre,
                            "fold": fold,
                            "difference": interval.model_dump(mode="json"),
                        }
                    )
    digest = hashlib.sha256(json.dumps(report, sort_keys=True).encode()).hexdigest()[:8]
    name = "x25b_expanded_screen" if args.expanded else "x25_development_screen"
    destination = Path("artifacts/runs") / f"{name}-{digest}"
    destination.mkdir()
    write_json(destination / "report.json", report)
    if args.expanded:
        pd.concat(predictions).to_parquet(destination / "predictions.parquet", index=False)
    write_checksums(destination)
    local = ROOT.parent / "x25"
    local.mkdir(exist_ok=True)
    with (local / f"{destination.name}.pkl").open("wb") as stream:
        pickle.dump(
            {
                "fit": fit_final,
                "plda": fitted_plda,
                "genres": genres,
                "selected": report["selected"],
                "routing": routes[selected] if macro[selected] > 0 else {},
                "feature_names": [] if macro[selected] <= 0 else families[candidates[selected][1]],
            },
            stream,
        )
    print(destination, report["selected"], flush=True)


if __name__ == "__main__":
    main()
