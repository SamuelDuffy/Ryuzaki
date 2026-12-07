"""Resumable, cap- and partition-aware offline embedding of frozen ASF pairs."""

import argparse
import json
import sqlite3
import time
from contextlib import ExitStack, closing
from pathlib import Path

import numpy as np
import torch
from textstyle_core.encoders import LuarEncoder
from textstyle_core.schemas import Message, Window
from textstyle_eval.artifacts.io import sha256_file
from transformers import AutoModel, AutoTokenizer

from experiments.x23.analyze import key
from experiments.x25.temporal_embed import collection_id, write_vectors
from experiments.x26.asf_materialize import (
    FREEZE,
    PARTITIONS,
    data_for,
    directory,
    encoder_path,
    load,
)

MODES = ("luar32", "luar128", "style128", "star512", "modern4096", "multilingual512")


def required_collections(pairs: list[dict]) -> set[tuple[str, ...]]:
    return {tuple(pair[f"ids_{side}"]) for pair in pairs for side in ("a", "b")}


def model_input_key(mode: str, ids, text: dict) -> str:
    if mode.startswith("luar"):
        return collection_id(ids)
    if mode == "modern4096":
        return key("\n\n\n".join(text[mid] for mid in ids))
    return key(text[ids[0]])


def provenance(phase: str, mode: str, spec: dict) -> str:
    return json.dumps(
        {
            "phase": phase,
            "mode": mode,
            "settings": spec,
            "input_freeze_sha256": sha256_file(FREEZE),
            "materialized_sha256": sha256_file(directory() / f"{phase}.json.gz"),
        },
        sort_keys=True,
    )


def cache_file(phase: str, mode: str, spec: dict):
    name = key(provenance(phase, mode, spec))[:16]
    return directory() / f"{phase}-{mode}-{spec['cap']}-{name}.sqlite"


def open_cache(stack: ExitStack, phase: str, mode: str, spec: dict, *, read_only: bool):
    path = cache_file(phase, mode, spec)
    if read_only:
        db = stack.enter_context(
            closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True))
        )
    else:
        db = stack.enter_context(closing(sqlite3.connect(path)))
        db.execute("CREATE TABLE IF NOT EXISTS provenance (recipe TEXT)")
        db.execute("CREATE TABLE IF NOT EXISTS embeddings (input TEXT PRIMARY KEY, vector BLOB)")
    expected = (provenance(phase, mode, spec),)
    actual = db.execute("SELECT * FROM provenance").fetchone()
    if actual is None and not read_only:
        with db:
            db.execute("INSERT INTO provenance VALUES (?)", expected)
    else:
        assert actual == expected
    return db


def vectors_for(phase: str, mode: str, protocol: dict) -> dict:
    with ExitStack() as stack:
        db = open_cache(stack, phase, mode, protocol["encoders"][mode], read_only=True)
        return {
            name: np.frombuffer(vector, dtype="<f4")
            for name, vector in db.execute("SELECT input, vector FROM embeddings")
        }


def log_progress(mode: str, complete: int, size: int, start: float) -> None:
    print(mode, complete, "/", size, "seconds", round(time.monotonic() - start), flush=True)


def embed_luar(phase, mode, spec, data) -> None:
    encoder = LuarEncoder(
        local_files_only=True,
        max_tokens_per_message=spec["cap"],
        max_episodes_per_batch=spec["batch"],
    )
    assert encoder.revision == spec["revision"] and encoder.name.endswith(spec["pooling"])
    texts = data["messages"]
    windows = {}
    for ids in required_collections(data["pairs"]):
        name = model_input_key(mode, ids, texts)
        windows[name] = Window(
            window_id=name,
            corpus_id=name,
            message_ids=ids,
            n_tokens=sum(len(texts[mid].split()) for mid in ids),
        )
    messages = {
        mid: Message(message_id=mid, author_id="alias", platform="email", text=msg)
        for mid, msg in texts.items()
    }
    with ExitStack() as stack:
        db = open_cache(stack, phase, mode, spec, read_only=False)
        existing = {r[0] for r in db.execute("SELECT input FROM embeddings")}
        assert existing <= windows.keys()
        pending = sorted(
            windows.keys() - existing, key=lambda name: (len(windows[name].message_ids), name)
        )
        print(phase, mode, len(windows), "unique collections;", len(pending), "pending", flush=True)
        start = time.monotonic()
        for offset in range(0, len(pending), 96):
            keys = pending[offset : offset + 96]
            vec = encoder.encode([windows[name] for name in keys], messages)
            write_vectors(db, zip(keys, vec, strict=True))
            log_progress(mode, offset + len(keys), len(pending), start)


def texts_for(data, mode) -> dict:
    texts = data["messages"]
    if mode != "modern4096":
        return {key(item): item for item in texts.values()}
    return {
        model_input_key(mode, ids, texts): "\n\n\n".join(texts[mid] for mid in ids)
        for ids in required_collections(data["pairs"])
    }


def padded_batches(ids, spec):
    ordered = sorted(ids, key=lambda name: (len(ids[name]), name))
    batch = []
    for name in ordered:
        if batch and (
            len(batch) == spec["batch"]
            or (len(batch) + 1) * len(ids[name]) > spec.get("max_padded_tokens", float("inf"))
        ):
            yield batch
            batch = []
        batch.append(name)
    if batch:
        yield batch


def embed_transformer(phase: str, mode: str, protocol: dict, data: dict) -> None:
    config = protocol["encoders"]
    spec = config[mode]
    arms = [mode, "star_mean512"] if mode == "star512" else [mode]
    texts = texts_for(data, mode)
    with ExitStack() as stack:
        stores = {arm: open_cache(stack, phase, arm, config[arm], read_only=False) for arm in arms}
        existing = {
            arm: {r[0] for r in db.execute("SELECT input FROM embeddings")}
            for arm, db in stores.items()
        }
        assert all(cache <= texts.keys() for cache in existing.values())
        pending = sorted(set(texts) - set.intersection(*existing.values()))
        print(phase, mode, len(texts), "unique inputs;", len(pending), "pending", flush=True)
        if not pending:
            return
        root = encoder_path(spec)
        tokenizer = AutoTokenizer.from_pretrained(
            root, local_files_only=True, trust_remote_code=False
        )
        assert tokenizer.padding_side == tokenizer.truncation_side == "right"
        settings = {"add_pooling_layer": True} if mode == "star512" else {}
        encoder = AutoModel.from_pretrained(
            root,
            local_files_only=True,
            trust_remote_code=False,
            attn_implementation="sdpa",
            dtype=torch.float32,
            **settings,
        ).eval()
        ids = {}
        for offset in range(0, len(pending), 128):
            names = pending[offset : offset + 128]
            tokenized = tokenizer(
                [texts[name] for name in names],
                truncation=True,
                padding=False,
                max_length=spec["cap"],
                return_attention_mask=False,
                verbose=False,
            ).input_ids
            ids.update(zip(names, tokenized, strict=True))
        lens = [len(value) for value in ids.values()]
        p50, p95 = np.quantile(lens, [0.5, 0.95])
        print(
            mode, "token lengths after clipping, median", round(p50), "p95", round(p95), flush=True
        )
        start = time.monotonic()
        complete = 0
        for index, batch in enumerate(padded_batches(ids, spec)):
            inputs = tokenizer.pad(
                {"input_ids": [ids[name] for name in batch]},
                padding=spec["padding"],
                max_length=spec["cap"],
                return_tensors="pt",
                return_attention_mask=True,
                verbose=False,
            )
            with torch.inference_mode():
                out = encoder(**inputs)
                mask = inputs.attention_mask.unsqueeze(-1).float()
                mean = (out.last_hidden_state.float() * mask).sum(1) / mask.sum(1).clamp(min=1)
                result = {mode: out.pooler_output if mode == "star512" else mean}
                if mode == "star512":
                    result["star_mean512"] = mean
                for arm, content in result.items():
                    array = torch.nn.functional.normalize(content.float(), dim=-1).numpy()
                    batch_rows = [
                        (name, vector)
                        for name, vector in zip(batch, array, strict=True)
                        if name not in existing[arm]
                    ]
                    write_vectors(stores[arm], batch_rows)
            complete += len(batch)
            if index % 80 == 0 or complete == len(pending):
                log_progress(mode, complete, len(pending), start)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=PARTITIONS)
    parser.add_argument("mode", choices=MODES)
    args = parser.parse_args()
    protocol, frozen = load()
    data = data_for(args.phase, protocol)
    spec = protocol["encoders"][args.mode]
    for name, digest in frozen["encoder_files_sha256"][args.mode].items():
        assert sha256_file(Path(name)) == digest
    torch.set_num_threads(4)
    if args.mode.startswith("luar"):
        embed_luar(args.phase, args.mode, spec, data)
    else:
        embed_transformer(args.phase, args.mode, protocol, data)


if __name__ == "__main__":
    main()
