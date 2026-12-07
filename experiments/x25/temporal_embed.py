"""Resume local, deduplicated embedding of the frozen temporal collections."""

import argparse
import gzip
import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path

import numpy as np
import torch
from textstyle_core.encoders import LuarEncoder
from textstyle_core.schemas import Message, Window
from textstyle_eval.artifacts.io import sha256_file
from transformers import AutoModel, AutoTokenizer

from experiments.x23.analyze import key
from experiments.x23.encode import MODELS
from experiments.x25.expand import cached_id
from experiments.x25.temporal_cohort import PROTOCOL, TEMPORAL, load_freeze, validate_threshold_lock


def read_cohort(cohort: str) -> dict:
    with gzip.open(TEMPORAL / f"{cohort}.json.gz", "rt") as stream:
        data = json.load(stream)
    assert data["protocol_sha256"] == sha256_file(PROTOCOL)
    return data


def collection_id(ids: list[str]) -> str:
    return key("\x1f".join(ids))


def input_id(model: str, ids: list[str], messages: dict[str, str]) -> str:
    if model == "luar":
        return collection_id(ids)
    if model == "modern":
        return key("\n\n\n".join(messages[mid] for mid in ids))
    raise ValueError("message encoders use one text hash per message")


def cache_path(cohort: str, model: str) -> Path:
    return TEMPORAL / f"{cohort}-{model}.sqlite"


def read_vectors(cohort: str, model: str) -> dict:
    uri = cache_path(cohort, model).resolve().as_uri()
    with closing(sqlite3.connect(f"{uri}?mode=ro", uri=True)) as db:
        identity = db.execute("SELECT * FROM provenance").fetchone()
        assert identity == (sha256_file(PROTOCOL), model)
        return {
            name: np.frombuffer(vector, dtype="<f4")
            for name, vector in db.execute("SELECT input, vector FROM embeddings")
        }


def embed_luar(db: sqlite3.Connection, data: dict, protocol: dict) -> None:
    encoder = LuarEncoder(local_files_only=True)
    assert encoder.revision == protocol["comparators"]["luar"]["revision"]
    assert encoder.max_tokens == protocol["comparators"]["luar"]["max_tokens_per_document"]
    assert encoder.name.endswith(protocol["comparators"]["luar"]["episode_policy"])
    messages = {
        mid: Message(message_id=mid, author_id="account", platform="reddit", text=text)
        for mid, text in data["messages"].items()
    }
    windows = {}
    for pair in data["pairs"]:
        for side in ("a", "b"):
            ids = pair[f"message_ids_{side}"]
            name = collection_id(ids)
            windows[name] = Window(
                window_id=name,
                corpus_id=name,
                message_ids=ids,
                n_tokens=sum(len(messages[mid].text.split()) for mid in ids),
            )
    existing = {row[0] for row in db.execute("SELECT input FROM embeddings")}
    assert existing <= set(windows)
    missing = sorted(
        set(windows) - existing, key=lambda name: (len(windows[name].message_ids), name)
    )
    print("luar", len(windows), "collections;", len(missing), "pending", flush=True)
    encoder_id = f"{encoder.name}@{encoder.revision}"
    source = Path("data/cache/embeddings") / f"{key(encoder_id)[:16]}.npz"
    with np.load(source) as originals:
        hits = []
        uncached = []
        for name in missing:
            existing_key = cached_id(
                encoder_id, [messages[mid].text for mid in windows[name].message_ids]
            )
            if existing_key in originals:
                hits.append((name, originals[existing_key]))
            else:
                uncached.append(name)
        write_vectors(db, hits)
    start = time.monotonic()
    for offset in range(0, len(uncached), 192):
        names = uncached[offset : offset + 192]
        values = encoder.encode([windows[name] for name in names], messages)
        write_vectors(db, zip(names, values, strict=True))
        print(
            "luar",
            offset + len(names),
            "/",
            len(uncached),
            "seconds",
            round(time.monotonic() - start),
            flush=True,
        )


def write_vectors(db: sqlite3.Connection, batch) -> None:
    rows = []
    for name, vector in batch:
        flat = np.asarray(vector, dtype="<f4").reshape(-1)
        if not np.isfinite(flat).all():
            raise ValueError("non-finite embeddings")
        rows.append((name, flat.tobytes()))
    with db:
        db.executemany("INSERT INTO embeddings VALUES (?, ?)", rows)


def embed_transformer(db: sqlite3.Connection, data: dict, model_key: str, protocol: dict) -> None:
    repository, revision, length = MODELS[model_key]
    assert protocol["encoders"][model_key]["revision"] == revision
    assert protocol["encoders"][model_key]["max_tokens"] == length
    messages = data["messages"]
    if model_key == "modern":
        texts = {}
        for pair in data["pairs"]:
            for side in ("a", "b"):
                ids = pair[f"message_ids_{side}"]
                joined = "\n\n\n".join(messages[mid] for mid in ids)
                texts[key(joined)] = joined
    else:
        texts = {key(text): text for text in messages.values()}
    existing = {row[0] for row in db.execute("SELECT input FROM embeddings")}
    assert existing <= set(texts)
    cached_count = len(existing)
    suffix = f"-{model_key}-{revision[:8]}-{length}.npz"
    classical = Path("data/derived/x23")
    for name in ("forum", "forum_fresh"):
        source = classical / (name + suffix)
        if source.is_file():
            with np.load(source) as cached:
                shared = sorted((set(texts) & set(cached.files)) - existing)
                write_vectors(db, ((digest, cached[digest]) for digest in shared))
                existing.update(shared)
    todo = sorted(set(texts) - existing, key=lambda name: (len(texts[name]), name))
    print(
        model_key,
        len(texts),
        "inputs;",
        len(todo),
        "pending;",
        len(existing) - cached_count,
        "reused",
        flush=True,
    )
    if not todo:
        return
    model_path = (
        Path("data/hf_cache")
        / ("models--" + repository.replace("/", "--"))
        / "snapshots"
        / revision
    )
    tokenizer = AutoTokenizer.from_pretrained(
        model_path, local_files_only=True, trust_remote_code=False
    )
    encoder = AutoModel.from_pretrained(
        model_path,
        local_files_only=True,
        trust_remote_code=False,
        attn_implementation="sdpa",
        dtype=torch.float32,
    ).eval()
    batch_size = 16 if model_key == "modern" else 32
    start = time.monotonic()
    for offset in range(0, len(todo), batch_size):
        names = todo[offset : offset + batch_size]
        inputs = tokenizer(
            [texts[name] for name in names],
            padding=True,
            truncation=True,
            max_length=length,
            return_tensors="pt",
        )
        with torch.inference_mode():
            hidden = encoder(**inputs).last_hidden_state.float()
            mask = inputs.attention_mask.unsqueeze(-1).float()
            vectors = (hidden * mask).sum(1) / mask.sum(1).clamp(min=1)
            vectors = torch.nn.functional.normalize(vectors, dim=-1).numpy()
        write_vectors(db, zip(names, vectors, strict=True))
        if (offset // batch_size) % 50 == 0 or offset + len(names) == len(todo):
            print(
                model_key,
                offset + len(names),
                "/",
                len(todo),
                "seconds",
                round(time.monotonic() - start),
                flush=True,
            )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cohort", choices=["q2", "q3"])
    parser.add_argument("model", choices=["luar", *MODELS])
    args = parser.parse_args()
    protocol, _ = load_freeze()
    if args.cohort == "q3":
        validate_threshold_lock(protocol)
    data = read_cohort(args.cohort)
    torch.set_num_threads(4)
    with closing(sqlite3.connect(cache_path(args.cohort, args.model))) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS provenance (protocol TEXT, model TEXT)")
        db.execute("CREATE TABLE IF NOT EXISTS embeddings (input TEXT PRIMARY KEY, vector BLOB)")
        identity = (sha256_file(PROTOCOL), args.model)
        actual = db.execute("SELECT * FROM provenance").fetchone()
        if actual is None:
            db.execute("INSERT INTO provenance VALUES (?, ?)", identity)
        else:
            assert actual == identity
        if args.model == "luar":
            embed_luar(db, data, protocol)
        else:
            embed_transformer(db, data, args.model, protocol)


if __name__ == "__main__":
    main()
