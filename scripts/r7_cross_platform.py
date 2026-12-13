"""R7 cross-platform cell: known writing from one register, questioned from another, through
the DEPLOYED register gate and calibration. Plan: docs/notes/R7-plan.md.

    OMP_NUM_THREADS=2 uv run python scripts/r7_cross_platform.py

No local corpus has the same people on two platforms, so only DIFFERENT-author pairs exist:
false SUPPORTS is measurable, true SUPPORTS / false INCONSISTENT are not. Sides are taken
from evaluation-half pairs of the deployed val runs (validation only): per register one
10-message known side (corpus A) and one 10-message questioned side (corpus B) per author
(seeded choice). For each ordered register pair, known authors are matched one-to-one with
questioned authors (seeded). The questioned side's register is declared (the examiner's
declaration selects the calibration). Outputs counts and rates only, no text, no IDs.
"""

from __future__ import annotations

import hashlib
import json
import pickle
import random
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from textstyle_eval.artifacts.io import write_json
from textstyle_eval.pairs import materialize_pair
from textstyle_eval.r7_cells import cell
from textstyle_eval.runner.comparators import build_comparator
from textstyle_eval.runner.config import ComparatorConfig
from textstyle_eval.runner.run import _build_dataset

PROFILE = Path("data/models/profile-luar-1668bbdc.pkl")
RUNS = Path("artifacts/runs")
CACHE = Path("data/cache/embeddings")  # read-only here: save() is never called
C = Path("packages/eval/textstyle_eval/datasets/configs")
REGS = {
    "forum": ("w3a_reddit_luar_q5_slicemax_auth-621179ac", C / "convokit_subreddit_q.yaml"),
    "irc": ("w3a_ubuntu_luar_q5_slicemax_auth-2c2ccc16", C / "ubuntu_irc.yaml"),
    "email": ("w3a_enron_v2_luar_q5_slicemax_auth-c9166aee", C / "enron_email_adapt_q_v2.yaml"),
    "sms": ("w3a_nus_luar_q5_slicemax_auth-c4c80bad", C / "nus_sms.yaml"),
}
K = Q = 10
SEED = 7
PAIRS_PER_COMBO = 60


def sides(reg: str) -> dict[str, dict[str, Any]]:
    ref_run, cfg = REGS[reg]
    ref = pd.read_parquet(RUNS / ref_run / "predictions.parquet")
    assert set(ref.split) == {"val"}, "validation only"
    # reference runs hold one row per pair (comparator "F", the fused LR)
    adapter, built = _build_dataset(cfg, Path("."))
    by = {m.message_id: m for m in built.messages}
    recs = {r.pair_id: r for r in built.pair_manifest.pairs}
    rng = random.Random(SEED)
    known: dict[str, list[Any]] = {}
    quest: dict[str, list[Any]] = {}
    for pid, k, q, aa, ab in sorted(
        zip(
            ref.pair_id,
            ref.messages_per_side,
            ref.questioned_size,
            ref.author_a,
            ref.author_b,
            strict=True,
        )
    ):
        if int(k) != K:
            continue
        p = materialize_pair(recs[pid], by, adapter.dataset_id)
        known.setdefault(aa, []).append(p.corpus_a)
        qq = int(K if pd.isna(q) else q)
        if qq == Q:
            quest.setdefault(ab, []).append(p.corpus_b)
    return {
        "known": {f"{reg}:{a}": rng.choice(v) for a, v in sorted(known.items())},
        "quest": {f"{reg}:{a}": rng.choice(v) for a, v in sorted(quest.items())},
    }


def main() -> None:
    import torch

    torch.set_num_threads(2)
    with PROFILE.open("rb") as f:
        bundle = pickle.load(f)
    gate, thr = bundle["register_gate"], bundle["register_gate_threshold"]
    sc = build_comparator(
        ComparatorConfig(
            id="E2", kind="luar", params={"window_tokens": 1000000, "min_window_fraction": 0.0}
        ),
        [],
        "r7",
        CACHE,
    ).scorer
    S = {r: sides(r) for r in REGS}
    rng = random.Random(SEED)
    rows: list[dict[str, Any]] = []
    for rk in REGS:
        for rq in REGS:
            if rk == rq:
                continue
            ka = sorted(S[rk]["known"])
            qa = sorted(S[rq]["quest"])
            rng.shuffle(ka)
            rng.shuffle(qa)
            fitted = bundle["policies"][rq]["fitted"]
            for a, b in list(zip(ka, qa, strict=False))[:PAIRS_PER_COMBO]:
                ca, cb = S[rk]["known"][a], S[rq]["quest"][b]
                chk = gate.check([m.text for m in ca.messages], [m.text for m in cb.messages])
                raw = sc.score(ca, cb).raw_score
                assert raw is not None
                llr = fitted.log10_lr({"E2": float(raw)}, K, Q)
                bypass = fitted.policy.decide(llr, Q, K)[0]
                mismatch = chk.distance >= thr
                rows.append(
                    {
                        "combo": f"{rk}->{rq}",
                        "label": 0,
                        "author_a": a,
                        "author_b": b,
                        "gate_mismatch": bool(mismatch),
                        "gate_distance": chk.distance,
                        "llr_if_scored": llr,
                        "decision": "INCONCLUSIVE" if mismatch else bypass,
                        "llr": np.nan if mismatch else llr,
                        "decision_if_gate_bypassed": bypass,
                    }
                )
            print(rk, "->", rq, flush=True)
    df = pd.DataFrame(rows)
    src = "new R7 cross-register pairs from evaluation-half sides (different authors only)"
    cells = [
        cell(
            df,
            axis="cross_platform",
            name="all register pairs, deployed (gate on)",
            register="forum/irc/email/sms",
            source=src,
        )
    ]
    byp = df.assign(decision=df.decision_if_gate_bypassed, llr=df.llr_if_scored)
    cells.append(
        cell(
            byp,
            axis="cross_platform",
            name="counterfactual: register gate bypassed",
            register="forum/irc/email/sms",
            source=src,
        )
    )
    combos = {}
    for cmb, g in df.groupby("combo"):
        combos[cmb] = {
            "n_pairs": len(g),
            "gate_abstains": int(g.gate_mismatch.sum()),
            "false_supports_deployed": int((g.decision == "SUPPORTS").sum()),
            "false_supports_if_bypassed": int((g.decision_if_gate_bypassed == "SUPPORTS").sum()),
            "inconsistent_if_bypassed": int((g.decision_if_gate_bypassed == "INCONSISTENT").sum()),
        }
    body = {
        "profile": PROFILE.name,
        "plan": "docs/notes/R7-plan.md",
        "known_messages": K,
        "questioned_messages": Q,
        "seed": SEED,
        "gate_threshold": thr,
        "by_combo": combos,
        "cells": cells,
    }
    h = hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()[:8]
    dest = Path("artifacts/analyses") / f"r7_cross_platform-{h}"
    dest.mkdir(parents=True, exist_ok=True)
    write_json(dest / "cells.json", body)
    print(dest)
    print(json.dumps(combos, indent=1))


if __name__ == "__main__":
    main()
