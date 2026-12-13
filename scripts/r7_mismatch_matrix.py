"""R7: mismatch validation matrix for the DEPLOYED profile, from existing validation runs.

Plan (written before results): docs/notes/R7-plan.md.

    OMP_NUM_THREADS=2 uv run python scripts/r7_mismatch_matrix.py

Validation split only (asserted). Per register: the deployed policy's val run, its evaluation
half (the validated reference run's pair_ids), deployed log10 LR and decision recomputed with the
profile's own fitted objects. Cells: baseline, cross-topic (labelled strata and the X18 overlap
proxy), time gap (from message timestamps), short questioned. Writes per-pair rows WITHOUT author
IDs to a scratch parquet (for the merge step) and the cells to
artifacts/analyses/r7_existing-<hash8>/cells.json. Counts and rates only, no text.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import pickle
import re
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from textstyle_eval.artifacts.io import write_json
from textstyle_eval.pairs import materialize_pair
from textstyle_eval.r7_cells import cell
from textstyle_eval.runner.run import _build_dataset

PROFILE = Path("data/models/profile-luar-1668bbdc.pkl")
RUNS = Path("artifacts/runs")
C = Path("packages/eval/textstyle_eval/datasets/configs")
SPECS: list[dict[str, Any]] = [
    {
        "register": "forum",
        "policy": "forum",
        "band": None,
        "val": "w3a_reddit_val-6999bac0-728df6a3",
        "ref": "w3a_reddit_luar_q5_slicemax_auth-621179ac",
        "cfg": C / "convokit_subreddit_q.yaml",
    },
    {
        "register": "irc",
        "policy": "irc",
        "band": None,
        "val": "x11_ubuntu_val-d2804431-cb31e9ca",
        "ref": "w3a_ubuntu_luar_q5_slicemax_auth-2c2ccc16",
        "cfg": C / "ubuntu_irc.yaml",
    },
    {
        "register": "irc_k100",
        "policy": "irc",
        "band": 0,
        "val": "w5_ubuntu_big_val-ce3e9099-f54d1e29",
        "ref": "w5_ubuntu_k100_luar_q5_slicemax_auth-b9d7a51d",
        "cfg": C / "ubuntu_irc_big.yaml",
    },
    {
        "register": "email",
        "policy": "email",
        "band": None,
        "val": "w3a_enron_v2_val-c8a1a926-375f9185",
        "ref": "w3a_enron_v2_luar_q5_slicemax_auth-c9166aee",
        "cfg": C / "enron_email_adapt_q_v2.yaml",
    },
    {
        "register": "email_technical",
        "policy": "email_technical",
        "band": None,
        "val": "w6_asf_val-6e34fec6-6a18eaf7",
        "ref": "w6_asf_luar_q5_slicemax_auth-423c2dd4",
        "cfg": C / "asf_mailing_lists.yaml",
    },
    {
        "register": "sms",
        "policy": "sms",
        "band": None,
        "val": "w3a_nus_val-cb82e57b-e8c5ee64",
        "ref": "w3a_nus_luar_q5_slicemax_auth-c4c80bad",
        "cfg": C / "nus_sms.yaml",
    },
]
DAY = 86400.0
GAP_BINS = [
    ("<7d", 0, 7),
    ("7-30d", 7, 30),
    ("1-6mo", 30, 182),
    ("6-18mo", 182, 547),
    (">18mo", 547, None),
]
_WORD = re.compile(r"[a-z]{4,}")


def jaccard(a: list[str], b: list[str]) -> float:
    wa = {w for t in a for w in _WORD.findall(t.lower())}
    wb = {w for t in b for w in _WORD.findall(t.lower())}
    return len(wa & wb) / len(wa | wb) if wa | wb else 0.0


def _gap_days(ta: list[Any], tb: list[Any]) -> float | None:
    if not ta or not tb or any(t is None for t in ta + tb):
        return None
    a0, a1, b0, b1 = min(ta), max(ta), min(tb), max(tb)
    g: float = max((b0 - a1).total_seconds(), (a0 - b1).total_seconds(), 0.0)
    return g / DAY


def load_register(spec: dict[str, Any], bundle: dict[str, Any]) -> pd.DataFrame:
    pol = bundle["policies"][spec["policy"]]
    if spec["band"] is not None:
        band = pol["bands"][spec["band"]]
        fitted, rng = band["fitted"], band["size_range"]
        min_q_route = int(band["min_questioned"])
    else:
        fitted, rng = pol["fitted"], pol["size_range"]
        min_q_route = 0
    val: pd.DataFrame = pd.read_parquet(RUNS / spec["val"] / "predictions.parquet")
    ref = pd.read_parquet(RUNS / spec["ref"] / "predictions.parquet")
    assert set(val.split) == {"val"} and set(ref.split) == {"val"}, "validation only"
    val = val[(val.comparator == "E2") & val.raw_score.notna()].copy()
    val["q"] = val.questioned_size.fillna(val.messages_per_side).astype(int)
    val["k"] = val.messages_per_side.astype(int)
    k_lo, k_hi = rng["known"]
    q_hi = rng["questioned"][1]
    # only sizes the deployed route scores as-is (no subsampling to other windows)
    val = val[(val.k >= k_lo) & (val.k <= k_hi) & (val.q <= q_hi) & (val.q >= min_q_route)]
    eval_ids = set(ref.pair_id)
    eval_authors = set(ref.author_a) | set(ref.author_b)
    val["half"] = np.where(
        val.pair_id.isin(eval_ids),
        "eval",
        np.where(
            ~val.author_a.isin(eval_authors) & ~val.author_b.isin(eval_authors), "cal", "drop"
        ),
    )
    val = val[val.half != "drop"].copy()
    val["llr"] = [
        fitted.log10_lr({"E2": float(s)}, int(k), int(q))
        for s, k, q in zip(val.raw_score, val.k, val.q, strict=True)
    ]
    val["decision"] = [
        fitted.policy.decide(float(x), int(q), int(k))[0]
        for x, q, k in zip(val.llr, val.q, val.k, strict=True)
    ]
    # the policy abstains before scoring below its questioned minimum: no LR is reported
    val.loc[val.q < fitted.policy.min_questioned_messages, "llr"] = np.nan
    chk = val[val.half == "eval"].merge(
        ref[["pair_id", "score"]].rename(columns={"score": "ref_llr"}), on="pair_id"
    )
    chk = chk[np.isfinite(chk.llr)]
    val.attrs["ref_max_abs_diff"] = float((chk.llr - chk.ref_llr).abs().max()) if len(chk) else None
    val.attrs["min_q"] = int(fitted.policy.min_questioned_messages)
    val.attrs["thresholds"] = [fitted.policy.support_log10_lr, fitted.policy.inconsistent_log10_lr]
    adapter, built = _build_dataset(Path(spec["cfg"]), Path("."))
    by = {m.message_id: m for m in built.messages}
    recs = {r.pair_id: r for r in built.pair_manifest.pairs}
    missing = set(val.pair_id) - set(recs)
    assert not missing, f"{spec['register']}: {len(missing)} pairs not in the manifest"
    gaps, tops = [], []
    for pid in val.pair_id:
        p = materialize_pair(recs[pid], by, adapter.dataset_id)
        ma, mb = p.corpus_a.messages, p.corpus_b.messages
        gaps.append(_gap_days([m.timestamp_utc for m in ma], [m.timestamp_utc for m in mb]))
        tops.append(jaccard([m.text for m in ma], [m.text for m in mb]))
    val["gap_days"] = gaps
    val["overlap"] = tops
    return val


def cells_for(reg: str, df: pd.DataFrame) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    min_q = df.attrs["min_q"]
    ev, cal = df[df.half == "eval"], df[df.half == "cal"]
    ans = ev[ev.q >= min_q]
    out = []
    src = "existing val run, evaluation half"
    out.append(cell(ans, axis="baseline", name="all answered sizes", register=reg, source=src))
    # short questioned
    out.append(cell(ev[ev.q < 5], axis="short_questioned", name="q<5", register=reg, source=src))
    out.append(cell(ev[ev.q == 5], axis="short_questioned", name="q=5", register=reg, source=src))
    out.append(
        cell(
            ev[ev.q >= 10],
            axis="short_questioned",
            name="q>=10 (reference)",
            register=reg,
            source=src,
        )
    )
    # cross-topic, labelled strata
    neg_st = {"negative_same_topic", "negative_same_conversation"} & set(ans.stratum)
    if neg_st or "positive_cross_topic" in set(ans.stratum):
        lab = ans[ans.stratum.isin(neg_st | {"positive_cross_topic"})]
        out.append(
            cell(
                lab,
                axis="cross_topic",
                name="labelled: "
                + "+".join(sorted(neg_st | ({"positive_cross_topic"} & set(ans.stratum)))),
                register=reg,
                source=src,
            )
        )
    # cross-topic proxy: cut-offs from the CALIBRATION half only (X18 rule for negatives)
    cal_a = cal[cal.q >= min_q]
    cut_neg = float(cal_a[cal_a.label == 0].overlap.quantile(0.9))
    cut_pos = float(cal_a[cal_a.label == 1].overlap.quantile(0.1))
    proxy = ans[
        ((ans.label == 0) & (ans.overlap >= cut_neg))
        | ((ans.label == 1) & (ans.overlap <= cut_pos))
    ]
    out.append(
        cell(
            proxy,
            axis="cross_topic",
            name="proxy: high-overlap different-author, low-overlap same-author",
            register=reg,
            source=src,
        )
    )
    # time gap
    tg = ans[ans.gap_days.notna()]
    for b, lo, hi in GAP_BINS:
        sel = tg[(tg.gap_days >= lo) & ((tg.gap_days < hi) if hi is not None else True)]
        out.append(cell(sel, axis="time_gap", name=b, register=reg, source=src))
    meta = {
        "ref_max_abs_llr_diff": df.attrs["ref_max_abs_diff"],
        "thresholds_support_inconsistent": df.attrs["thresholds"],
        "min_questioned": min_q,
        "proxy_cut_neg_overlap_p90_cal": cut_neg,
        "proxy_cut_pos_overlap_p10_cal": cut_pos,
        "n_cal_pairs_for_cutoffs": len(cal_a),
        "share_eval_pairs_with_timestamps": float(ans.gap_days.notna().mean())
        if len(ans)
        else None,
    }
    return out, meta


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--rows", type=Path, required=True, help="scratch dir for per-pair rows")
    a = ap.parse_args()
    with PROFILE.open("rb") as f:
        bundle = pickle.load(f)
    cells: list[dict[str, Any]] = []
    meta: dict[str, Any] = {}
    a.rows.mkdir(parents=True, exist_ok=True)
    for spec in SPECS:
        if a.only and spec["register"] not in a.only:
            continue
        print("register", spec["register"], flush=True)
        df = load_register(spec, bundle)
        df.drop(columns=["author_a", "author_b"]).to_parquet(a.rows / f"{spec['register']}.parquet")
        c, m = cells_for(spec["register"], df)
        cells += c
        meta[spec["register"]] = {**m, "val_run": spec["val"], "reference_run": spec["ref"]}
        print(json.dumps(m), flush=True)
    body = {"profile": PROFILE.name, "plan": "docs/notes/R7-plan.md", "meta": meta, "cells": cells}
    h = hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()[:8]
    dest = Path("artifacts/analyses") / f"r7_existing-{h}"
    dest.mkdir(parents=True, exist_ok=True)
    write_json(dest / "cells.json", body)
    print(dest)


if __name__ == "__main__":
    main()
