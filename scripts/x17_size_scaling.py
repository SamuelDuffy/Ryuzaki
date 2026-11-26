"""X17: does LUAR get better with much more text (25 -> 1000 messages per side)?

    uv run python scripts/x17_size_scaling.py --register irc --config <uncapped irc yaml>
    uv run python scripts/x17_size_scaling.py --register email

EXPLORE, nothing is fitted. Authors: only those the ORIGINAL dataset build assigned to train or
val (sealed-test authors are excluded and asserted absent). Raw LUAR cosine through the
deployed scorer path (EmbeddingCosineScorer, 1e6-token window, groups of 16, mean).

Two nested arms per author (seeded permutation of the author's messages):
- known_grows: questioned = the first q messages (q = 10 and 25, fixed); known = the next k
  messages, k in SIZES (each larger known set contains the smaller ones). Only the amount of
  KNOWN text changes between conditions: the usual forensic shape.
- both_grow: questioned = the first k, known = the next k.
Pairs per anchor author: 1 same-author pair (its own questioned set) and 5 different-author
pairs (other authors' questioned sets, fixed across k). The FIXED POOL (authors with enough
messages for the arm's largest k) is used at every k, so differences across k are paired.

Per condition: ROC-AUC and TPR at FPR <= 5% (author-grouped bootstrap), paired difference vs
the smallest k, mean / 95th-percentile different-author cosine (does "different" drift towards
"same" with more text?). Numbers only -> artifacts/analyses/x17_size_scaling-<reg>-<hash8>/.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import defaultdict
from pathlib import Path
from typing import Any

import numpy as np
from textstyle_core.encoders import LuarEncoder
from textstyle_core.schemas import Corpus, Message
from textstyle_core.scoring import EmbeddingCosineScorer
from textstyle_core.windows import WindowConfig, build_windows
from textstyle_eval.artifacts.io import write_json
from textstyle_eval.metrics import (
    PairSet,
    author_grouped_bootstrap,
    paired_bootstrap,
    roc_auc,
    tpr_at_fpr,
)
from textstyle_eval.runner.run import _build_dataset

C = "packages/eval/textstyle_eval/datasets/configs/"
ORIGINAL = {
    "irc": C + "ubuntu_irc.yaml",
    "email": C + "enron_email_adapt_q_v2.yaml",
    "forum": C + "convokit_subreddit_q.yaml",
    "sms": C + "nus_sms.yaml",
}
SIZES = (25, 50, 100, 250, 500, 1000)
N_NEG = 5
MIN_POOL = 15


def _perm(author: str, n: int) -> np.ndarray:
    seed = int(hashlib.sha256(f"x17\x1f{author}".encode()).hexdigest()[:16], 16)
    return np.random.default_rng(seed).permutation(n)


def _scorer() -> EmbeddingCosineScorer:
    cfg = WindowConfig(target_tokens=1_000_000, min_window_fraction=0.0)

    def windower(corpus: Corpus) -> Any:
        return build_windows(corpus.messages, corpus_id=corpus.corpus_id, config=cfg).windows

    return EmbeddingCosineScorer(LuarEncoder(), windower, pooling="mean")


def _boot(p: PairSet, fn: Any) -> dict[str, Any]:
    r = author_grouped_bootstrap(p, fn, n_resamples=1000, seed=0)
    return {"value": r.value, "ci": [r.ci_lower, r.ci_upper]}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--register", required=True, choices=sorted(ORIGINAL))
    ap.add_argument("--config", type=Path, help="dataset config with more messages per author")
    ap.add_argument("--out", type=Path, default=Path("artifacts/analyses"))
    a = ap.parse_args()
    _, orig = _build_dataset(Path(ORIGINAL[a.register]), Path("."))
    orig_split = {m.author_id: m.split for m in orig.messages}
    built = orig if a.config is None else _build_dataset(a.config, Path("."))[1]
    by_author: dict[str, list[Message]] = defaultdict(list)
    for m in built.messages:
        if orig_split.get(m.author_id) in ("train", "val"):
            by_author[m.author_id].append(m)
    test_authors = {x for x, s in orig_split.items() if s == "test"}
    assert not (set(by_author) & test_authors), "sealed-test author in the X17 pool"
    for msgs in by_author.values():
        msgs.sort(key=lambda m: m.message_id)
    scorer = _scorer()
    cache: dict[tuple[str, int, int], np.ndarray] = {}
    ids: dict[tuple[str, int, int], frozenset[str]] = {}

    def emb(author: str, part: str, lo: int, hi: int) -> np.ndarray:
        # keyed by the exact slice of the author's permutation: sets that start at different
        # positions must never share a cache entry (an earlier version did, which leaked the
        # questioned messages into the known set)
        key = (author, lo, hi)
        if key not in cache:
            msgs = by_author[author]
            idx = _perm(author, len(msgs))[lo:hi]
            ids[key] = frozenset(msgs[i].message_id for i in idx)
            corpus = Corpus(
                corpus_id=f"{author}:{part}:{hi - lo}",
                author_slot="A",
                messages=tuple(msgs[i] for i in sorted(idx)),
                source_dataset=a.register,
            )
            e = scorer._embed(corpus).mean(axis=0)
            cache[key] = e / np.linalg.norm(e)
        return cache[key]

    report: dict[str, Any] = {
        "register": a.register,
        "config": str(a.config or ORIGINAL[a.register]),
        "pool_splits": "original train+val authors only (sealed test excluded)",
        "arms": {},
    }
    arms = [("known_grows_q10", 10, False), ("known_grows_q25", 25, False), ("both_grow", 0, True)]
    for arm, q, both in arms:

        def need(k: int, q: int = q, both: bool = both) -> int:
            return 2 * k if both else k + q

        sizes = [k for k in SIZES if sum(len(v) >= need(k) for v in by_author.values()) >= MIN_POOL]
        if len(sizes) < 2:
            report["arms"][arm] = {"skipped": "fewer than 2 sizes with >= 15 authors"}
            continue
        pool = sorted(x for x, v in by_author.items() if len(v) >= need(sizes[-1]))
        if len(pool) < MIN_POOL:  # fixed pool too small at the top size: drop the top size
            while len(sizes) > 2 and len(pool) < MIN_POOL:
                sizes.pop()
                pool = sorted(x for x, v in by_author.items() if len(v) >= need(sizes[-1]))
        rng = np.random.default_rng(17)
        negs = {
            x: [str(o) for o in rng.choice([p for p in pool if p != x], N_NEG, replace=False)]
            for x in pool
        }
        per_k: dict[int, PairSet] = {}
        res: dict[str, Any] = {"sizes": sizes, "n_authors": len(pool)}
        for k in sizes:
            qk = k if both else q
            s, y, aa, ab = [], [], [], []
            for x in pool:
                ek = emb(x, "known", qk, qk + k)
                eq = emb(x, "questioned", 0, qk)
                assert eq is not None and not (ids[(x, qk, qk + k)] & ids[(x, 0, qk)]), (
                    "known and questioned sets overlap"
                )
                for other, lab in [(x, 1)] + [(o, 0) for o in negs[x]]:
                    s.append(float(ek @ emb(other, "questioned", 0, qk)))
                    y.append(lab)
                    aa.append(x)
                    ab.append(other)
            ps = PairSet.from_arrays(
                s,
                y,
                aa,
                ab,
                score_semantics="uncalibrated_similarity",
                slice=f"{arm}:{k}",
                pair_ids=[f"{u}|{v}" for u, v in zip(aa, ab, strict=True)],
            )
            per_k[k] = ps
            sv, yv = np.asarray(s), np.asarray(y)
            res[str(k)] = {
                "questioned": qk,
                "roc_auc": _boot(ps, roc_auc),
                "tpr_at_fpr_0p05": _boot(ps, lambda p: tpr_at_fpr(p, 0.05)),
                "mean_cos_same": float(sv[yv == 1].mean()),
                "mean_cos_diff": float(sv[yv == 0].mean()),
                "p95_cos_diff": float(np.quantile(sv[yv == 0], 0.95)),
            }
        base = sizes[0]
        for k in sizes[1:]:
            a0 = per_k[base]
            pk = PairSet.from_arrays(
                per_k[k].scores,
                per_k[k].labels,
                per_k[k].author_a,
                per_k[k].author_b,
                score_semantics="uncalibrated_similarity",
                slice=a0.slice,
                pair_ids=a0.pair_ids,
            )
            for mname, fn in (
                ("roc_auc", roc_auc),
                ("tpr_at_fpr_0p05", lambda p: tpr_at_fpr(p, 0.05)),
            ):
                r = paired_bootstrap(pk, a0, fn, n_resamples=1000, seed=0)
                res[str(k)][f"{mname}_minus_k{base}"] = {
                    "diff": r.value,
                    "ci": [r.ci_lower, r.ci_upper],
                    "warnings": r.warnings,
                }
        report["arms"][arm] = res
        print(f"== {a.register} {arm}: {len(pool)} authors, sizes {sizes}")
        for k in sizes:
            v = res[str(k)]
            d = v.get(f"roc_auc_minus_k{base}", {})
            print(
                f"  k={k:5d} q={v['questioned']:4d} AUC {v['roc_auc']['value']:.3f} "
                f"TPR5 {v['tpr_at_fpr_0p05']['value']:.3f}  diff-cos mean {v['mean_cos_diff']:.3f} "
                f"p95 {v['p95_cos_diff']:.3f}  same {v['mean_cos_same']:.3f}"
                + (
                    f"  dAUC {d['diff']:+.3f} [{d['ci'][0]:+.3f},{d['ci'][1]:+.3f}]"
                    if d and d["diff"] is not None and d["ci"][0] is not None
                    else ""
                )
            )
    h = hashlib.sha256(json.dumps(report, sort_keys=True).encode()).hexdigest()[:8]
    dest = a.out / f"x17_size_scaling-{a.register}-{h}"
    dest.mkdir(parents=True, exist_ok=True)
    write_json(dest / "report.json", report)
    print(dest)


if __name__ == "__main__":
    main()
