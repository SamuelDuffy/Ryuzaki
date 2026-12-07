import gzip
import json
from pathlib import Path

import pandas as pd
from textstyle_eval.runner.run import _build_dataset

sets = {
    "forum": ("convokit_subreddit_q.yaml", "w3a_reddit_val-6999bac0-728df6a3"),
    "sms": ("nus_sms.yaml", "w3a_nus_val-cb82e57b-e8c5ee64"),
    "irc": ("ubuntu_irc.yaml", "x11_ubuntu_val-d2804431-cb31e9ca"),
    "email": ("enron_email_adapt_q_v2.yaml", "w3a_enron_v2_val-c8a1a926-375f9185"),
}
root = Path.cwd()
out = root / "data/derived/x23"
out.mkdir(exist_ok=True)
for genre, (cfg, run) in sets.items():
    dest = out / f"{genre}.json.gz"
    if dest.exists():
        continue
    print("preparing", genre, flush=True)
    adapter, built = _build_dataset(
        root / "packages/eval/textstyle_eval/datasets/configs" / cfg, root
    )
    baseline = pd.read_parquet(root / "artifacts/runs" / run / "predictions.parquet")
    baseline = baseline[
        (baseline.comparator == "E2")
        & (baseline.questioned_size.fillna(baseline.messages_per_side) >= 5)
    ]
    ids = set(baseline.pair_id)
    records = {
        p.pair_id: p for p in built.pair_manifest.pairs if p.split == "val" and p.pair_id in ids
    }
    assert set(records) == ids, "pair manifest drift"
    needed = {mid for p in records.values() for mid in (*p.message_ids_a, *p.message_ids_b)}
    msgs = {
        m.message_id: m.text for m in built.messages if m.split == "val" and m.message_id in needed
    }
    assert needed == set(msgs)
    # local-only text cache; output artifacts contain only hashed ids and scores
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
    print(genre, "pairs", len(records), "messages", len(msgs), flush=True)
