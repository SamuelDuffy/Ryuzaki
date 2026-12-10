"""Freeze ASF evaluation inputs and materialize only the already selected text."""

import argparse
import gzip
import json
from datetime import UTC, datetime
from pathlib import Path

from textstyle_eval.artifacts.io import check_checksums, sha256_file
from textstyle_eval.datasets.audit import text_fingerprint

from experiments.x25.asf_fresh import MEMBERSHIP, clean_inputs, digest, source_inventory
from experiments.x26.asf_cross_audit import OUTPUT as CROSS_AUDIT
from experiments.x26.train import LOCAL, output_path

PROTOCOL = Path(__file__).with_name("asf_scoring_protocol.json")
FREEZE = Path(__file__).with_name("asf_scoring_freeze.json")
PADDING_CHECKS = Path(__file__).with_name("asf_padding_checks.json")
PAIRS = LOCAL / "asf_cross_pair_manifest.json"
COLLECTIONS = LOCAL / "asf_cross_collections.json"
PLDA = Path("data/derived/x23/plda-v1.pkl")
X23 = PLDA.with_name("x23_architecture_ablation-ea69d847.pkl")
PARTITIONS = ("calibration", "confirmation")


def tag() -> str:
    return sha256_file(PROTOCOL)[:8]


def directory() -> Path:
    return LOCAL / f"asf-scoring-{tag()}"


def run_path(phase: str) -> Path:
    return Path("artifacts/runs") / f"x26_asf_{phase}-{tag()}"


def encoder_path(spec: dict) -> Path:
    repository = "models--" + spec["repo"].replace("/", "--")
    return Path("data/hf_cache") / repository / "snapshots" / spec["revision"]


def x26_checkpoint() -> Path:
    fit_run = output_path()
    assert not check_checksums(fit_run)
    fit = json.loads((fit_run / "report.json").read_text())
    return Path(fit["checkpoint"])


def all_arms(protocol: dict) -> set[str]:
    return set(protocol["panel"]["primary"] + protocol["panel"]["descriptive"])


def freeze() -> None:
    protocol = json.loads(PROTOCOL.read_text())
    assert not run_path("threshold_lock").exists() and not run_path("confirmation").exists()
    assert sha256_file(PAIRS) == protocol["population"]["manifest_sha256"]
    assert sha256_file(COLLECTIONS) == protocol["population"]["collections_sha256"]
    audit = json.loads(CROSS_AUDIT.read_text())
    assert audit["revised_pairs_sha256"] == sha256_file(PAIRS)
    assert audit["revised_collections_sha256"] == sha256_file(COLLECTIONS)
    assert {
        "plda_sha256": sha256_file(PLDA),
        "x23_sha256": sha256_file(X23),
        "x26_sha256": sha256_file(x26_checkpoint()),
    } == {name: protocol["fit"][name] for name in ("plda_sha256", "x23_sha256", "x26_sha256")}
    paths = [
        PROTOCOL,
        PADDING_CHECKS,
        MEMBERSHIP,
        PAIRS,
        COLLECTIONS,
        CROSS_AUDIT,
        PLDA,
        X23,
        x26_checkpoint(),
    ]
    evidence = json.loads(PADDING_CHECKS.read_text())["native_token_checks"]
    for name in ("star512", "modern4096", "multilingual512"):
        supported = all(result["passed"] for result in evidence[name]["results"].values())
        assert protocol["encoders"][name]["padding"] == ("longest" if supported else "max_length")
    encoder_config = {}
    scanned = {}
    for name, spec in protocol["encoders"].items():
        path = encoder_path(spec)
        if path not in scanned:
            candidates = [
                path / filename
                for filename in (
                    "model.safetensors",
                    "pytorch_model.bin",
                    "config.json",
                    "tokenizer.json",
                    "tokenizer_config.json",
                    "special_tokens_map.json",
                    "vocab.json",
                    "merges.txt",
                    "sentencepiece.bpe.model",
                    "1_Pooling/config.json",
                    "sentence_bert_config.json",
                )
                if (path / filename).is_file()
            ]
            assert path.is_dir() and any(p.suffix in {".safetensors", ".bin"} for p in candidates)
            scanned[path] = {str(file): sha256_file(file) for file in candidates}
        encoder_config[name] = scanned[path]
    frozen = {
        "frozen_at": datetime.now(UTC).isoformat(),
        "inputs_sha256": {str(path): sha256_file(path) for path in paths},
        "encoder_files_sha256": encoder_config,
        "frozen_population": audit["revised_counts"],
    }
    schema = json.loads(Path("experiments/x26/training_freeze.json").read_text())["feature_order"]
    frozen["feature_schema"] = schema
    with FREEZE.open("x", encoding="utf-8") as stream:
        json.dump(frozen, stream, indent=2)
        stream.write("\n")
    print(FREEZE, sha256_file(FREEZE), flush=True)


def load() -> tuple[dict, dict]:
    frozen = json.loads(FREEZE.read_text())
    for filename, sha in frozen["inputs_sha256"].items():
        assert sha256_file(Path(filename)) == sha, f"frozen input changed: {filename}"
    return json.loads(PROTOCOL.read_text()), frozen


def threshold_lock(protocol: dict) -> dict:
    run = run_path("threshold_lock")
    assert not check_checksums(run), "confirmation requires every frozen calibration threshold"
    locked = json.loads((run / "thresholds.json").read_text())
    assert locked["freeze_sha256"] == sha256_file(FREEZE)
    assert locked["protocol_sha256"] == sha256_file(PROTOCOL)
    assert set(locked["thresholds"]) == all_arms(protocol)
    return locked


def pack_rows(partition: dict, by_unit: dict) -> list[dict]:
    records = []
    for unit, label in partition["positive_units"].items():
        row = by_unit[unit]
        assert row["positive_class"] == label
        records.append(
            {
                "pair_id": f"positive/{unit}",
                "author_a": unit,
                "author_b": unit,
                "label": 1,
                "stratum": label,
                "project": row["known_projects"][0] if label == "same_project" else None,
                "ids_a": row["known_message_ids"],
                "ids_b": row["questioned_message_ids"],
            }
        )
    for a, b, project in partition["negative_units_and_projects"]:
        left, right = by_unit[a], by_unit[b]
        assert a != b and left["known_projects"] == right["questioned_projects"] == [project]
        records.append(
            {
                "pair_id": f"negative/{a}/{b}",
                "author_a": a,
                "author_b": b,
                "label": 0,
                "stratum": "negative_same_project",
                "project": project,
                "ids_a": left["known_message_ids"],
                "ids_b": right["questioned_message_ids"],
            }
        )
    assert len({row["pair_id"] for row in records}) == len(records)
    assert all(not set(row["ids_a"]) & set(row["ids_b"]) for row in records)
    return records


def materialize() -> None:
    protocol, _ = load()
    root = directory()
    root.mkdir(parents=True, exist_ok=True)
    if all((root / f"{part}.json.gz").is_file() for part in PARTITIONS):
        return
    membership = json.loads(MEMBERSHIP.read_text())
    assert source_inventory() == membership["source_inventory"]
    permitted = membership["raw_addresses"]
    messages, _, _ = clean_inputs(set(permitted))
    by_id = {message.message_id: message for message in messages}
    by_unit = {r["unit_hash"]: r for r in json.loads(COLLECTIONS.read_text())}
    pair_manifest = json.loads(PAIRS.read_text())["pairs"]
    identities = [set(pair_manifest[phase]["positive_units"]) for phase in PARTITIONS]
    assert not identities[0] & identities[1]
    assert identities[0] | identities[1] == by_unit.keys()
    fingerprints = set()
    for phase in PARTITIONS:
        rows = pack_rows(pair_manifest[phase], by_unit)
        counts = [
            sum(row["stratum"] == "same_project" for row in rows),
            sum(row["label"] == 0 for row in rows),
        ]
        assert counts == protocol["population"]["primary_counts"][phase]
        ids = {mid for row in rows for side in ("a", "b") for mid in row[f"ids_{side}"]}
        texts = {mid: by_id[mid].text for mid in sorted(ids)}
        for indexed in pair_manifest[phase]["positive_units"]:
            author = by_unit[indexed]
            for field in ("known", "questioned"):
                chosen = [by_id[mid] for mid in author[f"{field}_message_ids"]]
                assert {digest(m.author_id) for m in chosen} == {author["address_hash"]}
                assert sorted({m.topic for m in chosen}) == author[f"{field}_projects"]
                assert all(m.timestamp_utc is not None for m in chosen)
                assert [m.timestamp_utc for m in chosen] == sorted(m.timestamp_utc for m in chosen)
        current = {text_fingerprint(text) for text in texts.values()}
        assert len(current) == len(texts) and not current & fingerprints
        fingerprints.update(current)
        destination = root / f"{phase}.json.gz"
        scratch = destination.with_suffix(".tmp")
        with gzip.open(scratch, "wt") as stream:
            json.dump(
                {
                    "freeze_sha256": sha256_file(FREEZE),
                    "pair_manifest_sha256": sha256_file(PAIRS),
                    "pairs": rows,
                    "messages": texts,
                },
                stream,
            )
        scratch.replace(destination)
        print(phase, len(rows), "pairs and", len(texts), "audited messages", flush=True)


def data_for(phase: str, protocol: dict) -> dict:
    if phase == "confirmation":
        threshold_lock(protocol)
    with gzip.open(directory() / f"{phase}.json.gz", "rt") as stream:
        data = json.load(stream)
    assert data["freeze_sha256"] == sha256_file(FREEZE)
    assert data["pair_manifest_sha256"] == sha256_file(PAIRS)
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=["freeze", "materialize"])
    if parser.parse_args().stage == "freeze":
        freeze()
    else:
        materialize()
