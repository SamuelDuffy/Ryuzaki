"""Additional author-disjoint confirmation for the frozen X23 architecture.

Uses the project's original TRAIN authors, none of whom were used to fit X23
(which uses a subset of original VAL). Never uses the sealed TEST population.
Frozen LUAR raw cosine has no project-trained parameters. This is additional
confirmation, not a newly collected dataset or the project's sealed benchmark.
"""

import gzip
import json
from pathlib import Path

import pandas as pd
from textstyle_eval.runner.run import _build_dataset

root = Path.cwd()
out = root / "data/derived/x23"
for genre, cfg, run, k, q, hard in [
    (
        "forum",
        "convokit_subreddit_q.yaml",
        "w3a_reddit_train-833970de-728df6a3",
        25,
        5,
        "negative_same_topic",
    ),
    (
        "irc",
        "ubuntu_irc.yaml",
        "w3a_ubuntu_train-96c3d34c-cb31e9ca",
        25,
        10,
        "negative_length_matched",
    ),
]:
    dest = out / f"{genre}_fresh.json.gz"
    if dest.exists():
        continue
    print("preparing independent", genre, flush=True)
    _, built = _build_dataset(root / "packages/eval/textstyle_eval/datasets/configs" / cfg, root)
    baseline = pd.read_parquet(root / "artifacts/runs" / run / "predictions.parquet")
    baseline = baseline[
        (baseline.comparator == "E2")
        & (baseline.split == "train")
        & (baseline.messages_per_side == k)
        & (baseline.questioned_size == q)
        & ((baseline.label == 1) | (baseline.stratum == hard))
    ]
    assert len(baseline) > 0
    ids = set(baseline.pair_id)
    records = {
        p.pair_id: p for p in built.pair_manifest.pairs if p.split == "train" and p.pair_id in ids
    }
    assert set(records) == ids
    needed = {mid for p in records.values() for mid in (*p.message_ids_a, *p.message_ids_b)}
    msgs = {
        m.message_id: m.text
        for m in built.messages
        if m.split == "train" and m.message_id in needed
    }
    assert set(msgs) == needed
    with gzip.open(out / f"{genre}.json.gz", "rt") as f:
        old = json.load(f)
    old_authors = {p[f"author_{s}"] for p in old["pairs"] for s in ("a", "b")}
    new_authors = set(baseline.author_a) | set(baseline.author_b)
    assert not old_authors & new_authors
    payload = {
        "genre": genre,
        "baseline": run,
        "pair_manifest_hash": built.pair_manifest.manifest_hash,
        "messages": msgs,
        "pairs": [],
    }
    for row in baseline.to_dict("records"):
        p = records[row["pair_id"]]
        row.update(ids_a=p.message_ids_a, ids_b=p.message_ids_b)
        payload["pairs"].append(row)
    with gzip.open(dest, "wt") as f:
        json.dump(payload, f)
    print(
        genre,
        "fresh authors",
        len(new_authors),
        "pairs",
        len(records),
        "messages",
        len(msgs),
        flush=True,
    )
