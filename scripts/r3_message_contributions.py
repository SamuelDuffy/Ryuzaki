"""R3: leave-one-message-out contributions for LUAR (plan: docs/notes/R3-plan.md).

Validation EVALUATION-half pairs of each register's reference run only (the deployed
calibrator was fitted on the other half). No message text is written or printed: records
hold pair IDs, hashed author IDs, message POSITIONS and numbers.

  uv run python scripts/r3_message_contributions.py --registers forum sms
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import pickle
import time
from pathlib import Path
from typing import Any

os.environ.setdefault("OMP_NUM_THREADS", "2")

import numpy as np
import pandas as pd
import torch
from scipy.stats import spearmanr  # type: ignore[import-untyped]
from textstyle_core.encoders import LuarEncoder
from textstyle_core.scoring import EmbeddingCosineScorer
from textstyle_core.windows import WindowConfig, build_windows
from textstyle_eval.artifacts.io import write_json
from textstyle_eval.fusion_run import _features
from textstyle_eval.pairs import materialize_pair
from textstyle_eval.r3_loo import (
    LooLuar,
    loo_cosines,
    removed_cosines,
    vertex_bootstrap_mean,
)
from textstyle_eval.runner.run import _build_dataset

torch.set_num_threads(2)

_spec = importlib.util.spec_from_file_location(
    "acceptance_api", Path(__file__).with_name("acceptance_api.py")
)
assert _spec is not None and _spec.loader is not None
acc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(acc)

PROFILE = Path("data/models/profile-luar-2c424d74.pkl")
KS = (1, 3, 5)
N_RANDOM = 20


def llr_fn(fitted: Any, nk: int, nq: int):  # type: ignore[no-untyped-def]
    """Vectorised fitted.log10_lr at fixed case sizes (the message effect only)."""

    def f(cos: np.ndarray) -> np.ndarray:
        cos = np.atleast_1d(np.asarray(cos, dtype=float))
        row = pd.DataFrame({"E2": cos, "messages_per_side": nk, "questioned_size": nq})
        x, _ = _features(row, fitted.comparators, fitted.size_features)
        return np.asarray(fitted.calibrator.log10_lr(fitted.fusion.score(x)), dtype=float)

    return f


def ordered(corpus: Any, cfg: WindowConfig) -> list[str]:
    """Message texts in the deployed window order (one window per side at these params)."""
    wins = build_windows(corpus.messages, corpus_id=corpus.corpus_id, config=cfg).windows
    assert len(wins) == 1, "deployed params give one window per side"
    by = {m.message_id: m.text for m in corpus.messages}
    return [by[i] for i in wins[0].message_ids]


def pairs_for(
    reg: str, built: Any, adapter: Any, run: str, cond: str, seed: int
) -> list[dict[str, Any]]:
    pred = pd.read_parquet(Path("artifacts/runs") / run / "predictions.parquet")
    by = {m.message_id: m for m in built.messages}
    recs = {r.pair_id: r for r in built.pair_manifest.pairs}
    assert set(pred.split) == {"val"}, "validation only"
    if cond == "10x5":
        sel = pred[(pred.messages_per_side == 10) & (pred.questioned_size == 5)]
    else:
        sel = pred[(pred.messages_per_side == 25) & pred.questioned_size.isna()]
    out = []
    r: Any
    for r in sel.itertuples():
        p = materialize_pair(recs[r.pair_id], by, adapter.dataset_id)
        ca, cb = p.corpus_a, p.corpus_b
        cb2 = None
        if cond == "25x10":
            # questioned = 10 of the 25 side-B messages, seeded per pair; a second draw
            # (different seed) gives the resample used for the stability check
            def draw(s: int, cb: Any = cb, pair_id: Any = r.pair_id) -> Any:
                h = int(hashlib.sha256(f"r3\x1f{s}\x1f{pair_id}".encode()).hexdigest(), 16)
                rng = np.random.default_rng(h % 2**32)
                idx = sorted(rng.choice(len(cb.messages), size=10, replace=False))
                return cb.model_copy(update={"messages": tuple(cb.messages[i] for i in idx)})

            cb, cb2 = draw(seed), draw(seed + 1)
        out.append(
            {
                "pair_id": r.pair_id,
                "label": int(r.label),
                "author_a": r.author_a,
                "author_b": r.author_b,
                "ref_F": float(r.score),
                "ca": ca,
                "cb": cb,
                "cb2": cb2,
            }
        )
    return out


def analyse_pair(
    model: LooLuar,
    f_llr: Any,
    thr: float,
    p: dict[str, Any],
    cfg: WindowConfig,
    rng: np.random.Generator,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    tk, tq = ordered(p["ca"], cfg), ordered(p["cb"], cfg)
    dk, dq = model.doc_vectors(tk), model.doc_vectors(tq)
    full, ck, cq = loo_cosines(model, dk, dq)
    t_cached = time.perf_counter() - t0
    nk, nq = len(tk), len(tq)
    l_full = float(f_llr(full)[0])
    lk, lq = f_llr(ck), f_llr(cq)
    contrib_cos = np.concatenate([full - ck, full - cq])
    contrib = l_full - np.concatenate([lk, lq])  # log10 LR units, sizes held fixed
    side = np.array([0] * nk + [1] * nq)
    pos = np.concatenate([np.arange(nk), np.arange(nq)])
    rec: dict[str, Any] = {
        "pair_id": p["pair_id"],
        "label": p["label"],
        "author_a": p["author_a"],
        "author_b": p["author_b"],
        "n_known": nk,
        "n_questioned": nq,
        "cosine_full": full,
        "log10_lr_full": l_full,
        "ref_run_F": p["ref_F"],
        "t_cached_s": t_cached,
        "contrib_log10lr_known": contrib[:nk].round(6).tolist(),
        "contrib_log10lr_questioned": contrib[nk:].round(6).tolist(),
    }

    def removal(sel: np.ndarray) -> tuple[list[int], list[int]]:
        return [int(pos[j]) for j in sel if side[j] == 0], [
            int(pos[j]) for j in sel if side[j] == 1
        ]

    removals: list[tuple[list[int], list[int]]] = []
    tags: list[tuple[str, int]] = []
    order_sup = np.argsort(-contrib, kind="stable")
    order_opp = np.argsort(contrib, kind="stable")
    for k in KS:
        for name, order in (("support", order_sup), ("oppose", order_opp)):
            top = order[:k]
            removals.append(removal(top))
            tags.append((f"{name}_top", k))
            # random baseline matched to the side split of the top-k set
            n0 = int((side[top] == 0).sum())
            for _ in range(N_RANDOM):
                rk = rng.choice(nk, size=n0, replace=False) if n0 else np.array([], int)
                rq = rng.choice(nq, size=k - n0, replace=False) if k - n0 else np.array([], int)
                removals.append(([int(i) for i in rk], [int(i) for i in rq]))
                tags.append((f"{name}_rand", k))
        # uniform random (side-agnostic) baseline, reported for reference
        for _ in range(N_RANDOM):
            sel = rng.choice(nk + nq, size=k, replace=False)
            removals.append(removal(sel))
            tags.append(("uniform_rand", k))
    top2 = order_sup[:2]
    removals.append(removal(top2))
    tags.append(("support_top2_flip", 2))
    lr_after = f_llr(removed_cosines(model, dk, dq, removals))
    faith: dict[str, Any] = {}
    for k in KS:

        def m(name: str, k: int = k) -> float:
            return float(
                np.mean([v for v, t in zip(lr_after, tags, strict=True) if t == (name, k)])
            )

        faith[str(k)] = {
            "support_top": m("support_top"),
            "support_rand": m("support_rand"),
            "oppose_top": m("oppose_top"),
            "oppose_rand": m("oppose_rand"),
            "uniform_rand": m("uniform_rand"),
        }
    rec["after_removal_log10lr"] = faith
    rec["after_top2_support_removed_log10lr"] = float(lr_after[-1])
    a = np.abs(contrib)
    rec["share_top3_abs"] = float(np.sort(a)[::-1][:3].sum() / a.sum()) if a.sum() > 0 else None
    rec["supports_full"] = bool(l_full >= thr)
    rec["flips_after_top2"] = bool(l_full >= thr and lr_after[-1] < thr)

    # Stability (b): a random order of the known side (sub-episode split is order-dependent)
    perm = rng.permutation(nk)
    _, ck_p, _ = loo_cosines(model, dk[torch.tensor(perm)], dq)
    ck_perm = np.empty(nk)
    ck_perm[perm] = ck_p
    rec["spearman_known_reorder"] = float(spearmanr(full - ck, full - ck_perm).statistic)
    rec["top3_overlap_known_reorder"] = len(set(np.argsort(ck)[:3]) & set(np.argsort(ck_perm)[:3]))
    # Stability (a): a different questioned resample (25x10 only)
    if p["cb2"] is not None:
        dq2 = model.doc_vectors(ordered(p["cb2"], cfg))
        full2, ck2, _ = loo_cosines(model, dk, dq2)
        rec["spearman_known_q_resample"] = float(spearmanr(full - ck, full2 - ck2).statistic)
        rec["top3_overlap_known_q_resample"] = len(
            set(np.argsort(ck)[:3]) & set(np.argsort(ck2)[:3])
        )
    # rerun determinism
    _, ck_again, cq_again = loo_cosines(model, dk, dq)
    rec["rerun_max_abs_diff_cos"] = float(
        max(np.abs(ck - ck_again).max(), np.abs(cq - cq_again).max())
    )
    rec["contrib_cos_abs_mean"] = float(np.abs(contrib_cos).mean())
    return rec


def naive_latency(enc: LuarEncoder, p: dict[str, Any], cfg: WindowConfig) -> float:
    """Re-encode every leave-one-out window with the deployed encoder, batched (no cache)."""
    t0 = time.perf_counter()
    wins: list[Any] = []
    msgs: dict[str, Any] = {}
    for c in (p["ca"], p["cb"]):
        msgs.update({m.message_id: m for m in c.messages})
        base = build_windows(c.messages, corpus_id=c.corpus_id, config=cfg).windows
        wins.extend(base)
        for i in range(len(c.messages)):
            sub = c.messages[:i] + c.messages[i + 1 :]
            wins.extend(build_windows(sub, corpus_id=f"{c.corpus_id}-{i}", config=cfg).windows)
    enc.encode(wins, msgs)
    return time.perf_counter() - t0


def check_equivalence(
    model: LooLuar, scorer: EmbeddingCosineScorer, ps: list[dict[str, Any]], cfg: WindowConfig
) -> dict[str, Any]:
    diffs, loo_diffs = [], []
    for p in ps:
        ref = scorer.score(p["ca"], p["cb"]).raw_score
        assert ref is not None
        dk = model.doc_vectors(ordered(p["ca"], cfg))
        dq = model.doc_vectors(ordered(p["cb"], cfg))
        full, ck, _ = loo_cosines(model, dk, dq)
        diffs.append(abs(full - ref))
        for i in (0, len(p["ca"].messages) // 2):
            sub = p["ca"].model_copy(
                update={"messages": p["ca"].messages[:i] + p["ca"].messages[i + 1 :]}
            )
            sub_raw = scorer.score(sub, p["cb"]).raw_score
            assert sub_raw is not None
            loo_diffs.append(abs(ck[i] - sub_raw))
    return {
        "n_pairs": len(ps),
        "max_abs_diff_full_cosine": float(max(diffs)),
        "max_abs_diff_loo_cosine": float(max(loo_diffs)),
        "note": "fast path vs deployed EmbeddingCosineScorer(LuarEncoder); LOO checked at the "
        "first and middle known message (window order matches corpus order assumption)",
    }


def summarise(recs: list[dict[str, Any]]) -> dict[str, Any]:
    df = pd.DataFrame(recs)
    out: dict[str, Any] = {}
    for lab, name in ((1, "same_author"), (0, "different_author")):
        d = df[df.label == lab]
        if d.empty:
            continue
        res: dict[str, Any] = {
            "n_pairs": len(d),
            "n_authors": int(pd.unique(pd.concat([d.author_a, d.author_b])).size),
        }
        for k in KS:
            fa = d.after_removal_log10lr.map(lambda x, k=k: x[str(k)])
            full = d.log10_lr_full
            sup_gap = (full - fa.map(lambda x: x["support_top"])) - (
                full - fa.map(lambda x: x["support_rand"])
            )
            opp_gap = (fa.map(lambda x: x["oppose_top"]) - full) - (
                fa.map(lambda x: x["oppose_rand"]) - full
            )
            sup_gap_u = (fa.map(lambda x: x["uniform_rand"])) - fa.map(lambda x: x["support_top"])
            res[f"k{k}"] = {
                "support_deletion_gap_log10lr": vertex_bootstrap_mean(
                    sup_gap.to_numpy(), d.author_a.tolist(), d.author_b.tolist()
                ),
                "oppose_deletion_gap_log10lr": vertex_bootstrap_mean(
                    opp_gap.to_numpy(), d.author_a.tolist(), d.author_b.tolist()
                ),
                "support_deletion_gap_vs_uniform_random_log10lr": vertex_bootstrap_mean(
                    sup_gap_u.to_numpy(), d.author_a.tolist(), d.author_b.tolist()
                ),
                "mean_drop_top_support": float((full - fa.map(lambda x: x["support_top"])).mean()),
                "mean_drop_random_matched": float(
                    (full - fa.map(lambda x: x["support_rand"])).mean()
                ),
                "mean_rise_top_oppose": float((fa.map(lambda x: x["oppose_top"]) - full).mean()),
                "mean_rise_random_matched": float(
                    (fa.map(lambda x: x["oppose_rand"]) - full).mean()
                ),
            }

        def q(s: pd.Series) -> dict[str, float]:
            return {
                "p25": float(s.quantile(0.25)),
                "p50": float(s.quantile(0.5)),
                "p75": float(s.quantile(0.75)),
            }

        res["stability"] = {
            "spearman_known_reorder": q(d.spearman_known_reorder),
            "top3_overlap_known_reorder_mean": float(d.top3_overlap_known_reorder.mean()),
            "rerun_max_abs_diff_cos": float(d.rerun_max_abs_diff_cos.max()),
        }
        if "spearman_known_q_resample" in d:
            res["stability"]["spearman_known_q_resample"] = q(d.spearman_known_q_resample)
            res["stability"]["top3_overlap_known_q_resample_mean"] = float(
                d.top3_overlap_known_q_resample.mean()
            )
        res["concentration"] = {
            "share_top3_abs": q(d.share_top3_abs.dropna()),
            "frac_share_top3_ge_0.5": float((d.share_top3_abs >= 0.5).mean()),
            "n_supports_full": int(d.supports_full.sum()),
            "n_supports_flip_after_top2_removed": int(d.flips_after_top2.sum()),
        }
        if d.supports_full.any():
            s = d[d.supports_full]
            res["concentration"]["share_top3_abs_among_supports"] = q(s.share_top3_abs)
        out[name] = res
    df10 = df[df.label.isin([0, 1])]
    out["ref_F_max_abs_diff"] = float((df10.log10_lr_full - df10.ref_run_F).abs().max())
    out["latency_cached_s"] = {
        "p50": float(df.t_cached_s.quantile(0.5)),
        "p95": float(df.t_cached_s.quantile(0.95)),
        "n": len(df),
    }
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--registers", nargs="+", default=["forum", "sms"])
    ap.add_argument("--conditions", nargs="+", default=["25x10", "10x5"])
    ap.add_argument("--limit", type=int, default=0, help="pairs per cell (0 = all)")
    ap.add_argument("--naive-n", type=int, default=10)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out", type=Path, default=Path("artifacts/analyses"))
    a = ap.parse_args()
    with PROFILE.open("rb") as f:
        bundle = pickle.load(f)
    params = bundle["comparator"]["params"]
    cfg = WindowConfig(
        target_tokens=int(params["window_tokens"]),
        min_window_fraction=float(params["min_window_fraction"]),
    )
    enc = LuarEncoder(device="cpu", local_files_only=True)
    model = LooLuar(enc)
    scorer = EmbeddingCosineScorer(
        enc,
        lambda c: build_windows(c.messages, corpus_id=c.corpus_id, config=cfg).windows,
        pooling="mean",
    )
    report: dict[str, Any] = {
        "profile": str(PROFILE),
        "profile_sha256": hashlib.sha256(PROFILE.read_bytes()).hexdigest(),
        "plan": "docs/notes/R3-plan.md",
        "contribution_definition": "score(full) - score(message left out of its side); log10 LR "
        "via the register's deployed calibrator at the FULL case sizes",
        "device": "cpu",
        "torch_threads": torch.get_num_threads(),
        "n_random_draws": N_RANDOM,
        "cells": {},
    }
    rng = np.random.default_rng(a.seed)
    per_pair: list[dict[str, Any]] = []
    for reg in a.registers:
        cfg_path, run = acc.REGISTERS[reg]
        adapter, built = _build_dataset(Path(cfg_path), Path("."))
        fitted = bundle["policies"][reg]["fitted"]
        thr = float(fitted.policy.support_log10_lr)
        for cond in a.conditions:
            ps = pairs_for(reg, built, adapter, run, cond, a.seed)
            if a.limit:
                ps = ps[: a.limit]
            eq = check_equivalence(model, scorer, ps[:5], cfg)
            print(
                reg,
                cond,
                "equivalence",
                eq["max_abs_diff_full_cosine"],
                eq["max_abs_diff_loo_cosine"],
                flush=True,
            )
            recs = []
            t_start = time.perf_counter()
            for i, p in enumerate(ps):
                nk, nq = len(p["ca"].messages), len(p["cb"].messages)
                recs.append(analyse_pair(model, llr_fn(fitted, nk, nq), thr, p, cfg, rng))
                if i % 50 == 0:
                    print(
                        reg, cond, i, len(ps), round(time.perf_counter() - t_start, 1), flush=True
                    )
            naive = [naive_latency(enc, p, cfg) for p in ps[: a.naive_n]]
            full_only = []
            for p in ps[: a.naive_n]:
                t0 = time.perf_counter()
                scorer.score(p["ca"], p["cb"])
                full_only.append(time.perf_counter() - t0)
            summ = summarise(recs)
            summ["equivalence"] = eq
            summ["support_threshold_log10lr"] = thr
            summ["reference_run"] = run
            summ["calibration_population"] = fitted.policy.population
            summ["latency_naive_s"] = {
                "p50": float(np.quantile(naive, 0.5)),
                "p95": float(np.quantile(naive, 0.95)),
                "n": len(naive),
            }
            summ["latency_single_score_s"] = {
                "p50": float(np.quantile(full_only, 0.5)),
                "p95": float(np.quantile(full_only, 0.95)),
                "n": len(full_only),
            }
            if cond != "25x10":
                summ["ref_F_check"] = "log10_lr_full vs reference run fused score F, same pair"
            else:
                summ.pop("ref_F_max_abs_diff")  # 25x10 is not a reference-run condition
            report["cells"][f"{reg}:{cond}"] = summ
            for r in recs:
                r["cell"] = f"{reg}:{cond}"
            per_pair.extend(recs)
    h = hashlib.sha256(json.dumps(report, sort_keys=True, default=str).encode()).hexdigest()[:8]
    dest = a.out / f"r3_message_contributions-{h}"
    dest.mkdir(parents=True, exist_ok=True)
    write_json(dest / "report.json", report)
    pd.DataFrame(per_pair).to_parquet(dest / "per_pair.parquet")
    print(dest)


if __name__ == "__main__":
    main()
