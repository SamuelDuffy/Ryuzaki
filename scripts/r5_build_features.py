"""R5 stage 1: per-pair interpretable + LUAR features for train and val pairs (no text out).

For every TRAIN and VAL pair of one dataset config's pair manifest (the sealed test split is
skipped): the registry aggregates of both sides (numeric statistics only) and both sides' cached
LUAR embedding at the deployed setting (one window per side, window_tokens=1e6, mean pooling).
Writes an .npz of numbers + hashed IDs to --out (a gitignored / scratch location). Message text
never leaves this process.

uv run python scripts/r5_build_features.py \
    packages/eval/textstyle_eval/datasets/configs/convokit_subreddit_q.yaml --out <dir>
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

os.environ.setdefault("OMP_NUM_THREADS", "2")

import numpy as np
import yaml
from textstyle_core.encoders.luar import LuarEncoder
from textstyle_core.features.aggregate import aggregate_corpus, stat_names
from textstyle_core.windows import WindowConfig, build_windows
from textstyle_eval.datasets.build import make_adapter
from textstyle_eval.pairs import materialize_pair
from textstyle_eval.runner.cache import window_key
from textstyle_eval.runner.run import hash_author

WIN = WindowConfig(target_tokens=1_000_000, min_window_fraction=0.0)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("dataset_config", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--cache", type=Path, default=Path("data/cache/embeddings"))
    args = ap.parse_args()
    base = Path.cwd()
    cfg = yaml.safe_load(args.dataset_config.read_text(encoding="utf-8"))
    t0 = time.time()
    adapter = make_adapter(cfg, base)
    adapter.build_corpora(cfg, int(cfg["seed"]))
    built = adapter.build_result
    pm, sm = built.pair_manifest, built.split_manifest
    print(f"dataset built in {time.time() - t0:.0f}s; manifest {pm.manifest_hash[:8]}", flush=True)
    by_id = {m.message_id: m for m in built.messages}
    salt = pm.manifest_hash
    units = sm.split_units or {}
    recs = [r for r in pm.pairs if r.split in ("train", "val")]  # never test

    enc_id = f"{LuarEncoder.name}@{LuarEncoder.revision}"
    npz_path = args.cache / f"{hashlib.sha256(enc_id.encode()).hexdigest()[:16]}.npz"
    z = np.load(npz_path)
    keyset = set(z.files)
    stats = list(stat_names())

    agg_cache: dict[tuple[str, ...], np.ndarray] = {}
    emb_cache: dict[tuple[str, ...], np.ndarray | None] = {}
    missing_windows = 0

    def side(corpus) -> tuple[np.ndarray, np.ndarray | None]:  # type: ignore[no-untyped-def]
        nonlocal missing_windows
        ids = tuple(m.message_id for m in corpus.messages)
        if ids not in agg_cache:
            vals = aggregate_corpus(corpus).values
            agg_cache[ids] = np.array(
                [np.nan if (v := vals.get(s)) is None else float(v) for s in stats], np.float64
            )
        if ids not in emb_cache:
            wins = build_windows(corpus.messages, corpus_id=corpus.corpus_id, config=WIN).windows
            msgs = {m.message_id: m for m in corpus.messages}
            vecs = []
            for w in wins:
                k = window_key(enc_id, w, msgs)
                if k in keyset:
                    vecs.append(z[k])
                else:
                    missing_windows += 1
            emb_cache[ids] = np.mean(vecs, axis=0) if vecs and len(vecs) == len(wins) else None
        return agg_cache[ids], emb_cache[ids]

    rows = []
    agg_a, agg_b, emb_a, emb_b = [], [], [], []
    for i, rec in enumerate(recs):
        pair = materialize_pair(rec, by_id, adapter.dataset_id)
        fa, ea = side(pair.corpus_a)
        fb, eb = side(pair.corpus_b)
        if ea is None or eb is None:
            continue
        agg_a.append(fa)
        agg_b.append(fb)
        emb_a.append(ea)
        emb_b.append(eb)
        rows.append(
            {
                "pair_id": rec.pair_id,
                "split": rec.split,
                "stratum": rec.stratum,
                "messages_per_side": rec.messages_per_side,
                "questioned_size": -1 if rec.questioned_size is None else rec.questioned_size,
                "label": rec.label,
                "author_a": hash_author(units.get(rec.author_a, rec.author_a), salt),
                "author_b": hash_author(units.get(rec.author_b, rec.author_b), salt),
            }
        )
        if i % 2000 == 0:
            print(f"{i}/{len(recs)} pairs, missing windows {missing_windows}", flush=True)

    # train-author corpora (full histories) for the train-only z-score location/scale
    train_by_author: dict[str, list[Any]] = {}
    for m in built.messages:
        if m.split == "train":
            train_by_author.setdefault(m.author_id, []).append(m)
    from textstyle_core.schemas import Corpus

    train_aggs = []
    for a, ms in sorted(train_by_author.items()):
        c = Corpus(
            corpus_id=f"train/{a}",
            author_slot="A",
            messages=tuple(ms),
            source_dataset=adapter.dataset_id,
        )
        vals = aggregate_corpus(c).values
        train_aggs.append([np.nan if (v := vals.get(s)) is None else float(v) for s in stats])

    args.out.mkdir(parents=True, exist_ok=True)
    cols: dict[str, Any] = {k: np.array([r[k] for r in rows]) for k in rows[0]}
    np.savez(
        args.out / "features.npz",
        stats=np.array(stats),
        agg_a=np.vstack(agg_a),
        agg_b=np.vstack(agg_b),
        emb_a=np.vstack(emb_a).astype(np.float32),
        emb_b=np.vstack(emb_b).astype(np.float32),
        train_author_aggs=np.array(train_aggs, np.float64),
        **cols,
    )
    meta = {
        "dataset_config": str(args.dataset_config),
        "pair_manifest_hash": pm.manifest_hash,
        "split_manifest_hash": sm.manifest_hash,
        "luar_encoder": enc_id,
        "window_config": {
            "target_tokens": WIN.target_tokens,
            "min_window_fraction": WIN.min_window_fraction,
        },
        "n_records_train_val": len(recs),
        "n_pairs_kept": len(rows),
        "missing_windows": missing_windows,
        "n_train_author_corpora": len(train_aggs),
    }
    (args.out / "features_meta.json").write_text(json.dumps(meta, indent=1))
    print(json.dumps(meta), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
