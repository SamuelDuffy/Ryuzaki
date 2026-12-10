"""Fit the one X26 development-only candidate with LUAR128 inputs."""

import argparse
import gzip
import hashlib
import json
import pickle
import sqlite3
import tempfile
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd
import torch
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from textstyle_core.encoders import LuarEncoder
from textstyle_core.encoders.pooling import cosine
from textstyle_core.schemas import Message, Window
from textstyle_eval.artifacts.io import check_checksums, sha256_file, write_checksums, write_json

from experiments.x23.analyze import ROOT, distribution_features, half, key
from experiments.x23.diagnose import BASE, STYLE
from experiments.x25.luar_context import cache_identity
from experiments.x25.temporal_embed import collection_id, write_vectors

PROTOCOL = Path(__file__).with_name("protocol.json")
FREEZE = Path(__file__).with_name("training_freeze.json")
LOCAL = Path("data/derived/x26")
NAMES = [*BASE, "plda"]
LUAR, INTERACTION = (NAMES.index(name) for name in NAMES[16:18])
FIXED = [index for index in range(len(NAMES)) if index not in (LUAR, INTERACTION)]


def source(protocol):
    return Path(protocol["training"]["source"])


def reference_model(protocol):
    return ROOT / f"{source(protocol).name}.pkl"


def style_path(genre):
    return ROOT / f"{genre}-style-b7df5f0b-128.npz"


def freeze() -> None:
    protocol = json.loads(PROTOCOL.read_text())
    training = protocol["training"]
    reference = source(protocol)
    assert not check_checksums(reference)
    report = json.loads((reference / "report.json").read_text())
    assert training["pairs"] == report["n_development_pairs"]
    assert training["authors"] == report["n_development_authors"]
    assert training["logistic"] == report["protocol"]["logistic"]
    assert training["genres"] == report["genres"]
    assert protocol["features"]["change"] == [NAMES[LUAR], NAMES[INTERACTION]]
    paths = [PROTOCOL, Path(__file__), reference / "predictions.parquet", reference_model(protocol)]
    assert sha256_file(paths[-1]) == training["reference_model_sha256"]
    plda = Path(training["plda"]["path"])
    assert sha256_file(plda) == training["plda"]["sha256"] == report["checkpoint_hashes"][plda.name]
    paths.append(plda)
    config = protocol["luar"]
    repository = "models--" + config["repo"].replace("/", "--")
    weights = (
        Path("data/hf_cache") / repository / "snapshots" / config["revision"] / "model.safetensors"
    )
    assert sha256_file(weights) == config["weight_sha256"]
    paths.append(weights)
    for genre in training["genres"]:
        corpus = ROOT / f"{genre}.json.gz"
        assert sha256_file(corpus) == report["input_hashes"][genre]
        paths.extend((corpus, style_path(genre), ROOT / f"{genre}-plda-v1.json"))
    locked = {
        "frozen_at": datetime.now(UTC).isoformat(),
        "input_sha256": {str(path): sha256_file(path) for path in paths},
        "feature_order": NAMES,
    }
    with FREEZE.open("x", encoding="utf-8") as stream:
        json.dump(locked, stream, indent=2)
        stream.write("\n")


def load() -> dict:
    locked = json.loads(FREEZE.read_text())
    assert locked["feature_order"] == NAMES
    for filename, expected in locked["input_sha256"].items():
        assert sha256_file(Path(filename)) == expected
    return json.loads(PROTOCOL.read_text())


def output_path() -> Path:
    return Path("artifacts/runs") / f"x26_development_fit-{sha256_file(PROTOCOL)[:8]}"


def reference_rows(protocol) -> pd.DataFrame:
    return pd.read_parquet(
        source(protocol) / "predictions.parquet", filters=[("half", "==", "development")]
    )


def get_inputs(protocol):
    originals = reference_rows(protocol)
    for genre in protocol["training"]["genres"]:
        with gzip.open(ROOT / f"{genre}.json.gz", "rt") as stream:
            population = json.load(stream)
        pairs = [
            pair
            for pair in population["pairs"]
            if all(half(genre, pair[f"author_{side}"]) == 0 for side in ("a", "b"))
        ]
        expected = originals[originals.genre == genre].reset_index(drop=True)
        assert [p["pair_id"] for p in pairs] == expected.pair_id.tolist()
        for side in ("a", "b"):
            assert [f"{genre}/{p[f'author_{side}']}" for p in pairs] == expected[
                f"author_{side}"
            ].tolist()
        assert [p["label"] for p in pairs] == expected.label.tolist()
        assert [p["raw_score"] for p in pairs] == expected.luar.tolist()
        text = population["messages"]
        windows = {tuple(p[f"ids_{side}"]) for p in pairs for side in ("a", "b")}
        members = {mid for ids in windows for mid in ids}
        yield genre, pairs, windows, {mid: text[mid] for mid in members}, expected


def window_cache(genre: str, config: dict) -> tuple[Path, str]:
    identity = cache_identity(
        config["revision"],
        config["episode_policy"],
        config["new_document_token_cap"],
        f"x26-dev-{genre}",
    )
    return LOCAL / f"luar-embeddings-{key(identity)[:16]}.sqlite", identity


def encode(protocol) -> None:
    config = protocol["luar"]
    encoder = LuarEncoder(
        device=config["device"],
        local_files_only=True,
        max_tokens_per_message=config["new_document_token_cap"],
    )
    assert encoder.revision == config["revision"] and encoder.name.endswith(
        config["episode_policy"]
    )
    torch.set_num_threads(config["threads"])
    LOCAL.mkdir(parents=True, exist_ok=True)
    total = 0
    for genre, _, ordered_collections, text, _ in get_inputs(protocol):
        windows = {}
        for ids in ordered_collections:
            name = collection_id(ids)
            windows[name] = Window(
                window_id=name,
                corpus_id=name,
                message_ids=ids,
                n_tokens=sum(len(text[mid].split()) for mid in ids),
            )
        messages = {
            mid: Message(message_id=mid, author_id="account", platform=genre, text=msg)
            for mid, msg in text.items()
        }
        total += len(windows)
        path, identity = window_cache(genre, config)
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS provenance (identity TEXT, frozen_sha TEXT)")
            db.execute(
                "CREATE TABLE IF NOT EXISTS embeddings (input TEXT PRIMARY KEY, vector BLOB)"
            )
            frozen = (identity, sha256_file(FREEZE))
            existing = db.execute("SELECT * FROM provenance").fetchone()
            if existing is None:
                db.execute("INSERT INTO provenance VALUES (?, ?)", frozen)
            else:
                assert existing == frozen
            cached = {row[0] for row in db.execute("SELECT input FROM embeddings")}
            assert cached <= windows.keys()
            pending = sorted(
                set(windows) - cached, key=lambda name: (len(windows[name].message_ids), name)
            )
            print(
                genre, len(windows), "development collections", len(pending), "pending", flush=True
            )
            for start in range(0, len(pending), 192):
                names = pending[start : start + 192]
                vectors = encoder.encode([windows[name] for name in names], messages)
                write_vectors(db, zip(names, vectors, strict=True))
                print(genre, min(start + len(names), len(pending)), "/", len(pending), flush=True)
    assert total == protocol["training"]["collections"]


def read_vectors(genre, config):
    path, identity = window_cache(genre, config)
    with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as db:
        assert db.execute("SELECT * FROM provenance").fetchone() == (identity, sha256_file(FREEZE))
        return {
            digest: np.frombuffer(vector, dtype="<f4")
            for digest, vector in db.execute("SELECT input, vector FROM embeddings")
        }


def substitute(reference: np.ndarray, luar128: np.ndarray) -> np.ndarray:
    assert reference.shape == (len(luar128), len(NAMES))
    result = reference.copy()
    result[:, LUAR], result[:, INTERACTION] = luar128, luar128 * reference[:, 0]
    np.testing.assert_array_equal(reference[:, FIXED], result[:, FIXED])
    return result


def reconstruct(protocol):
    training = protocol["training"]
    all_old, all_scores, membership = [], [], []
    training_counts = {}
    for genre, pairs, collections, text, expected in get_inputs(protocol):
        vectors = read_vectors(genre, protocol["luar"])
        assert vectors.keys() == {collection_id(ids) for ids in collections}
        plda = json.loads((ROOT / f"{genre}-plda-v1.json").read_text())
        with np.load(style_path(genre)) as archive:
            needed = {key(value) for value in text.values()}
            style = {digest: archive[digest] for digest in needed}
        for pair in pairs:
            ids = (pair["ids_a"], pair["ids_b"])
            arrays = [np.stack([style[key(text[mid])] for mid in side]) for side in ids]
            distribution = distribution_features(*arrays)
            old = float(pair["raw_score"])
            all_old.append([*distribution, old, old * distribution[0], plda[pair["pair_id"]]])
            score = cosine(*(vectors[collection_id(side)] for side in ids))
            assert score is not None
            all_scores.append(score)
        membership.append(expected)
        authors = set(expected.author_a) | set(expected.author_b)
        training_counts[genre] = {
            "pairs": len(pairs),
            "authors": len(authors),
            "collections": len(collections),
        }
    rows = pd.concat(membership, ignore_index=True)
    old = np.asarray(all_old)
    assert len(rows) == training["pairs"]
    assert len(set(rows.author_a) | set(rows.author_b)) == training["authors"]
    assert sum(row["collections"] for row in training_counts.values()) == training["collections"]
    np.testing.assert_array_equal(old[:, NAMES.index("plda")], rows.plda.to_numpy())
    np.testing.assert_array_equal(old[:, 0], rows.style_mean.to_numpy())
    with reference_model(protocol).open("rb") as stream:
        earlier = pickle.load(stream)["hdv_logistic"]
    new = substitute(old, np.asarray(all_scores))
    replay = earlier.predict_proba(old)[:, 1]
    np.testing.assert_allclose(replay, rows.hdv_logistic, atol=1e-12, rtol=0)
    return rows, old, new, training_counts, float(np.max(np.abs(replay - rows.hdv_logistic)))


def make_head(protocol):
    return make_pipeline(StandardScaler(), LogisticRegression(**protocol["training"]["logistic"]))


def commit_fit(protocol) -> None:
    output = output_path()
    if output.is_dir():
        verify(protocol)
        return
    rows, old, new, counts, replay = reconstruct(protocol)
    model = make_head(protocol).fit(new, rows.label)
    scores = model.predict_proba(new)[:, 1]
    assert np.isfinite(scores).all()
    checkpoint = LOCAL / f"{output.name}.pkl"
    temporary = checkpoint.with_suffix(".tmp")
    with temporary.open("wb") as stream:
        pickle.dump(
            {
                "hdv_logistic": model,
                "feature_order": NAMES,
                "protocol_sha256": sha256_file(PROTOCOL),
            },
            stream,
        )
    temporary.replace(checkpoint)
    report = {
        "status": protocol["status"],
        "fitted_at": datetime.now(UTC).isoformat(),
        "protocol_sha256": sha256_file(PROTOCOL),
        "freeze_sha256": sha256_file(FREEZE),
        "checkpoint": str(checkpoint),
        "checkpoint_sha256": sha256_file(checkpoint),
        "plda_sha256": protocol["training"]["plda"]["sha256"],
        "training": counts,
        "non_luar_features_sha256": hashlib.sha256(old[:, FIXED].tobytes()).hexdigest(),
        "training_matrix_sha256": hashlib.sha256(new.tobytes()).hexdigest(),
        "x23_replay_max_score_error": replay,
        "changed_feature_names": [NAMES[LUAR], NAMES[INTERACTION]],
        "unchanged_feature_names": [*STYLE, "plda"],
        "fit_converged_iterations": int(model[-1].n_iter_[0]),
    }
    with tempfile.TemporaryDirectory(dir=output.parent, prefix=".x26-") as temp:
        stage = Path(temp) / output.name
        stage.mkdir()
        write_json(stage / "report.json", report)
        write_checksums(stage)
        stage.rename(output)
    print(output, report["checkpoint_sha256"], flush=True)


def verify(protocol) -> None:
    output = output_path()
    assert not check_checksums(output)
    state = json.loads((output / "report.json").read_text())
    rows, old, updated, counts, _ = reconstruct(protocol)
    assert state["training"] == counts
    assert state["freeze_sha256"] == sha256_file(FREEZE)
    assert state["non_luar_features_sha256"] == hashlib.sha256(old[:, FIXED].tobytes()).hexdigest()
    assert state["training_matrix_sha256"] == hashlib.sha256(updated.tobytes()).hexdigest()
    path = Path(state["checkpoint"])
    assert state["checkpoint_sha256"] == sha256_file(path)
    with path.open("rb") as stream:
        fitted = pickle.load(stream)
    assert fitted["protocol_sha256"] == sha256_file(PROTOCOL) and fitted["feature_order"] == NAMES
    rerun = make_head(protocol).fit(updated, rows.label)
    saved = fitted["hdv_logistic"]
    np.testing.assert_allclose(rerun[0].mean_, saved[0].mean_, rtol=0, atol=1e-12)
    np.testing.assert_allclose(rerun[-1].coef_, saved[-1].coef_, rtol=0, atol=1e-12)
    np.testing.assert_allclose(
        rerun.predict_proba(updated), saved.predict_proba(updated), rtol=0, atol=1e-12
    )
    print("OK frozen members, unchanged features, verified checkpoint, and reproducible fit")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=["freeze", "encode", "fit", "verify"])
    stage = parser.parse_args().stage
    if stage == "freeze":
        freeze()
    else:
        {"encode": encode, "fit": commit_fit, "verify": verify}[stage](load())
