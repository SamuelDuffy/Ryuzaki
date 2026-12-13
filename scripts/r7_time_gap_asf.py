"""R7 time-gap cells with the DEPLOYED technical-email (ASF, email_technical) calibration.

Plan: docs/notes/R7-plan.md.

    OMP_NUM_THREADS=2 uv run python scripts/r7_time_gap_asf.py

X21 measured the time gap on ASF TRAIN authors with raw cosine. Here: the deployed
email_technical policy's EVALUATION-half authors (w6_asf_luar_q5_slicemax_auth-423c2dd4;
validation split of asf_mailing_lists.yaml, never train, never test), X21 pair building unchanged
(same-project negatives, split units respected, seed 21), 10 known x 10 questioned (a deployed,
validated size; the policy needs >= 10 questioned), deployed LUAR -> fusion -> log10 LR ->
decision. No masking (the deployed path does not mask). Counts and rates only.
"""

from __future__ import annotations

import hashlib
import json
import pickle
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
import pandas as pd
from textstyle_core.schemas import Message
from textstyle_eval.artifacts.io import write_json
from textstyle_eval.r7_cells import cell
from textstyle_eval.runner.comparators import build_comparator
from textstyle_eval.runner.config import ComparatorConfig
from textstyle_eval.runner.run import _build_dataset

sys.path.insert(0, str(Path(__file__).parent))
import x21_time_gap as x

PROFILE = Path("data/models/profile-luar-1668bbdc.pkl")
REF = Path("artifacts/runs/w6_asf_luar_q5_slicemax_auth-423c2dd4/predictions.parquet")
CONFIG = Path("packages/eval/textstyle_eval/datasets/configs/asf_mailing_lists.yaml")
SCRATCH_CACHE = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("data/cache/r7_embeddings")
x.K_KNOWN, x.K_Q = 10, 10


def main() -> None:
    import torch

    torch.set_num_threads(2)
    ref = pd.read_parquet(REF)
    assert set(ref.split) == {"val"}, "validation only"
    _, built = _build_dataset(CONFIG, Path("."))
    # predictions carry salted author hashes; the real IDs come from the pair manifest
    ids = set(ref.pair_id)
    recs = [r for r in built.pair_manifest.pairs if r.pair_id in ids]
    assert len(recs) == len(ids), "reference pairs missing from the manifest"
    eval_authors = {r.author_a for r in recs} | {r.author_b for r in recs}
    msgs = [
        m
        for m in built.messages
        if m.split == "val" and m.author_id in eval_authors and m.timestamp_utc is not None
    ]
    by: dict[str, list[Message]] = defaultdict(list)
    for m in msgs:
        by[m.author_id].append(m)
    for a in by:
        by[a].sort(key=lambda m: (m.timestamp_utc, m.message_id))
    # X21 negatives: same main project, never two addresses of one split unit (one person)
    project = {
        a: min(Counter(m.topic for m in ms if m.topic).items(), key=lambda kv: (-kv[1], kv[0]))[0]
        for a, ms in by.items()
    }
    unit = getattr(built.split_manifest, "split_units", None) or {}
    pairs = x.build_pairs(by, project, unit)
    print(f"{len(by)} eval-half authors, {len(pairs)} pairs", flush=True)
    with PROFILE.open("rb") as f:
        fitted = pickle.load(f)["policies"]["email_technical"]["fitted"]
    sc = build_comparator(
        ComparatorConfig(
            id="E2", kind="luar", params={"window_tokens": 1000000, "min_window_fraction": 0.0}
        ),
        [],
        "r7",
        SCRATCH_CACHE,
    )
    rows = []
    for n, p in enumerate(pairs):
        raw = sc.scorer.score(
            x._corpus(p["known"], f"r7tg/{n}/k", "A"), x._corpus(p["q"], f"r7tg/{n}/q", "B")
        ).raw_score
        assert raw is not None
        llr = fitted.log10_lr({"E2": float(raw)}, x.K_KNOWN, x.K_Q)
        rows.append(
            {
                "bin": p["bin"],
                "label": p["label"],
                "author_a": p["a"],
                "author_b": p["b"],
                "llr": llr,
                "decision": fitted.policy.decide(llr, x.K_Q, x.K_KNOWN)[0],
                "gap_days": (p["q"][0].timestamp_utc - p["known"][-1].timestamp_utc).total_seconds()
                / 86400,
            }
        )
        if n % 200 == 0:
            print(f"{n}/{len(pairs)}", flush=True)
    df = pd.DataFrame(rows)
    src = (
        "new R7 X21-style gap pairs, ASF evaluation-half authors, same-project negatives, "
        "10 known x 10 questioned"
    )
    cells = [
        cell(g, axis="time_gap", name=b, register="email_technical", source=src)
        for b in [bb[0] for bb in x.BINS]
        for g in [df[df.bin == b]]
    ]
    med = {
        b: float(np.median(df[(df.bin == b) & (df.label == 1)].gap_days)) for b in df.bin.unique()
    }
    body = {
        "profile": PROFILE.name,
        "plan": "docs/notes/R7-plan.md",
        "seed": x.SEED,
        "known_messages": x.K_KNOWN,
        "questioned_messages": x.K_Q,
        "n_eval_half_authors_with_timestamps": len(by),
        "median_gap_days_same_author": med,
        "cells": cells,
    }
    h = hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()[:8]
    dest = Path("artifacts/analyses") / f"r7_time_gap_asf-{h}"
    dest.mkdir(parents=True, exist_ok=True)
    write_json(dest / "cells.json", body)
    print(dest)
    for c in cells:
        s, d = c["same_author"], c["different_author"]
        print(
            c["cell"],
            c["status"],
            s and (s["n_authors"], s["supports"]["value"], s["inconsistent"]["value"]),
            d and (d["n_authors"], d["supports"]["value"]),
        )


if __name__ == "__main__":
    main()
