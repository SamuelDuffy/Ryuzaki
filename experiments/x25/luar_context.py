"""Retrospective LUAR128 control using the original X25c primary pairs."""

import argparse
import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd
import torch
from textstyle_core.encoders import LuarEncoder
from textstyle_core.encoders.pooling import cosine
from textstyle_core.schemas import Message, Window
from textstyle_eval.artifacts.io import check_checksums, sha256_file
from textstyle_eval.metrics import confusion_at_threshold, paired_bootstrap, tpr_at_fpr

from experiments.x23.analyze import as_pairs, key
from experiments.x25.temporal_cohort import TEMPORAL
from experiments.x25.temporal_discordance import decision_pairs
from experiments.x25.temporal_embed import collection_id, read_cohort, write_vectors
from experiments.x25.temporal_score import calibrate_negatives, publish, rate_records

PROTOCOL = Path(__file__).with_name("luar_context_protocol.json")
FREEZE = Path(__file__).with_name("luar_context_freeze.json")
ARMS = ["luar", "x23", "x25", "luar128"]
COMPARISONS = ["luar", "x23"]


def cache_identity(revision: str, episode_policy: str, token_cap: int, cohort: str) -> str:
    return f"{revision}/{episode_policy}/tokens-{token_cap}/{cohort}"


def cache_path(identity: str) -> Path:
    return TEMPORAL / f"x25d-embeddings-{key(identity)[:16]}.sqlite"


def run_path(stage: str) -> Path:
    return Path("artifacts/runs") / f"x25d_{stage}-{sha256_file(PROTOCOL)[:8]}"


def original_path(protocol: dict, cohort: str) -> Path:
    early = "calibration" if cohort == "q2" else "evaluation"
    return Path("artifacts/runs") / protocol["populations"][early]


def weight_path(config: dict) -> Path:
    repository = "models--" + config["repo"].replace("/", "--")
    return (
        Path("data/hf_cache") / repository / "snapshots" / config["revision"] / "model.safetensors"
    )


def freeze() -> None:
    protocol = json.loads(PROTOCOL.read_text())
    checks = [PROTOCOL]
    for cohort in ("q2", "q3"):
        source = original_path(protocol, cohort)
        assert not check_checksums(source)
        checks += [TEMPORAL / f"{cohort}.json.gz", source / "predictions.parquet"]
    checks.append(original_path(protocol, "q2") / "thresholds.json")
    assert sha256_file(weight_path(protocol["luar"])) == protocol["luar"]["weights_sha256"]
    body = {
        "frozen_at": datetime.now(UTC).isoformat(),
        "inputs_sha256": {str(path): sha256_file(path) for path in checks},
        "encoder_weight_sha256": protocol["luar"]["weights_sha256"],
    }
    with FREEZE.open("x", encoding="utf-8") as stream:
        json.dump(body, stream, indent=2)
        stream.write("\n")


def load() -> dict:
    locked = json.loads(FREEZE.read_text())
    for file, digest in locked["inputs_sha256"].items():
        assert sha256_file(Path(file)) == digest
    return json.loads(PROTOCOL.read_text())


def is_primary(pair: dict) -> bool:
    return pair["messages_per_side"] == 25 and pair.get("questioned_size") == 5


def original_predictions(protocol: dict, cohort: str) -> pd.DataFrame:
    data = pd.read_parquet(original_path(protocol, cohort) / "predictions.parquet")
    return data[(data.known == 25) & (data.questioned == 5)].reset_index(drop=True)


def encode(protocol: dict, cohort: str, pairs: list[dict], texts: dict[str, str]) -> dict:
    config = protocol["luar"]
    cap = config["new_token_cap"]
    encoder = LuarEncoder(
        local_files_only=True, max_tokens_per_message=cap, device=config["device"]
    )
    assert encoder.revision == config["revision"]
    assert encoder.name.endswith(config["episode_policy"])
    torch.set_num_threads(config["torch_threads"])
    identity = cache_identity(encoder.revision, config["episode_policy"], cap, cohort)
    windows = {}
    for pair in pairs:
        for side in ("a", "b"):
            ids = pair[f"message_ids_{side}"]
            name = collection_id(ids)
            windows[name] = Window(
                window_id=name,
                corpus_id=name,
                message_ids=ids,
                n_tokens=sum(len(texts[mid].split()) for mid in ids),
            )
    needed = {mid for window in windows.values() for mid in window.message_ids}
    messages = {
        mid: Message(message_id=mid, author_id="account", platform="reddit", text=texts[mid])
        for mid in needed
    }
    with closing(sqlite3.connect(cache_path(identity))) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS provenance (identity TEXT, protocol_hash TEXT)")
        db.execute("CREATE TABLE IF NOT EXISTS embeddings (input TEXT PRIMARY KEY, vector BLOB)")
        desired = (identity, sha256_file(PROTOCOL))
        actual = db.execute("SELECT * FROM provenance").fetchone()
        if actual is None:
            db.execute("INSERT INTO provenance VALUES (?, ?)", desired)
        else:
            assert actual == desired
        cached = {row[0] for row in db.execute("SELECT input FROM embeddings")}
        assert cached <= windows.keys()
        pending = sorted(
            set(windows) - cached, key=lambda label: (len(windows[label].message_ids), label)
        )
        print(cohort, "primary collections", len(windows), "pending", len(pending), flush=True)
        for start in range(0, len(pending), 96):
            names = pending[start : start + 96]
            vectors = encoder.encode([windows[name] for name in names], messages)
            write_vectors(db, zip(names, vectors, strict=True))
            print(cohort, "completed", start + len(names), "/", len(pending), flush=True)
        return {
            name: np.frombuffer(data, dtype="<f4")
            for name, data in db.execute("SELECT input, vector FROM embeddings")
        }


def score(protocol: dict, cohort: str) -> pd.DataFrame:
    payload = read_cohort(cohort)
    pairs = [pair for pair in payload["pairs"] if is_primary(pair)]
    original = original_predictions(protocol, cohort)
    assert [pair["pair_id"] for pair in pairs] == original.pair_id.tolist()
    assert [pair["label"] for pair in pairs] == original.label.tolist()
    vectors = encode(protocol, cohort, pairs, payload["messages"])
    original["luar128"] = [
        cosine(*(vectors[collection_id(pair[f"message_ids_{side}"])] for side in ("a", "b")))
        for pair in pairs
    ]
    assert np.isfinite(original.luar128).all()
    return original


def locked_128() -> dict:
    location = run_path("q2_context_threshold")
    assert not check_checksums(location), "LUAR128 calibration must have been frozen"
    lock = json.loads((location / "thresholds.json").read_text())
    assert lock["protocol_sha256"] == sha256_file(PROTOCOL)
    return lock


def calibrate(df: pd.DataFrame) -> None:
    fit = calibrate_negatives(df.loc[df.label == 0, "luar128"])
    publish(
        run_path("q2_context_threshold"),
        df,
        thresholds={
            "frozen_at": datetime.now(UTC).isoformat(),
            "protocol_sha256": sha256_file(PROTOCOL),
            "luar128": fit,
        },
    )


def evaluate(protocol: dict, df: pd.DataFrame) -> dict:
    source = original_path(protocol, "q2") / "thresholds.json"
    thresholds = json.loads(source.read_text())["thresholds"]["25/5"]
    lock = locked_128()
    thresholds["luar128"] = lock["luar128"]
    stats = {"seed": 2503, "resamples": 2000, "descriptive_ci": 0.95}
    sampling = {"n_resamples": stats["resamples"], "seed": stats["seed"], "ci_level": 0.975}
    point = {}
    for arm in ARMS:
        pairs = as_pairs(df, arm)
        point[arm] = {
            "oracle": tpr_at_fpr(pairs, 0.05).model_dump(mode="json"),
            "at_frozen_q2_threshold": rate_records(
                df,
                arm,
                thresholds[arm]["threshold"],
                "own frozen Q2 25/5 threshold",
                stats,
                True,
            ),
        }
    comparisons = {}
    new_rank = as_pairs(df, "luar128")
    new_decisions = decision_pairs(df, df.luar128.to_numpy() >= thresholds["luar128"]["threshold"])
    for reference in COMPARISONS:
        old_rank = as_pairs(df, reference)
        old_decisions = decision_pairs(
            df, df[reference].to_numpy() >= thresholds[reference]["threshold"]
        )
        comparisons[reference] = {
            "oracle_tpr": paired_bootstrap(
                new_rank,
                old_rank,
                lambda pairs: tpr_at_fpr(pairs, 0.05),
                **sampling,
            ).model_dump(mode="json")
        }
        for rate in ("tpr", "fpr"):

            def metric(p, endpoint=rate):
                return getattr(
                    confusion_at_threshold(p, 0.5, threshold_source="own frozen Q2 threshold"),
                    endpoint,
                )

            comparisons[reference][f"fixed_{rate}"] = paired_bootstrap(
                new_decisions,
                old_decisions,
                metric,
                **sampling,
            ).model_dump(mode="json")
    return {
        "status": protocol["status"],
        "protocol_sha256": sha256_file(PROTOCOL),
        "n_positive": int((df.label == 1).sum()),
        "n_negative": int((df.label == 0).sum()),
        "n_authors": new_rank.n_authors,
        "point_estimates": point,
        "luar128_minus_reference": comparisons,
    }


def verify(protocol: dict) -> None:
    lock = locked_128()
    early = run_path("q2_context_threshold")
    final = run_path("luar_context_control")
    assert not check_checksums(final)
    for cohort, location in (("q2", early), ("q3", final)):
        df = pd.read_parquet(location / "predictions.parquet")
        pd.testing.assert_frame_equal(
            df.drop(columns="luar128"), original_predictions(protocol, cohort)
        )
        if cohort == "q2":
            assert lock["luar128"] == calibrate_negatives(df.loc[df.label == 0, "luar128"])
        else:
            assert json.loads((location / "report.json").read_text()) == evaluate(protocol, df)
    print("OK unchanged prior scores, length-specific cache, threshold, intervals, and checksums")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=["freeze", "q2", "q3", "verify"])
    stage = parser.parse_args().stage
    if stage == "freeze":
        freeze()
        return
    protocol = load()
    if stage == "verify":
        verify(protocol)
    elif stage == "q2":
        if run_path("q2_context_threshold").is_dir():
            locked_128()
        else:
            calibrate(score(protocol, "q2"))
    else:
        locked_128()
        output = run_path("luar_context_control")
        if not output.is_dir():
            df = score(protocol, "q3")
            publish(output, df, report=evaluate(protocol, df))
        print(output, flush=True)


if __name__ == "__main__":
    main()
