"""I4 step 1: a larger, predeclared email set for the LambdaG + LUAR fusion re-test.
Plan: docs/notes/I4-plan.md. Validation authors only; test messages never reach the sampler.

    caffeinate -i env OMP_NUM_THREADS=2 uv run python -u scripts/i4_score.py \
        --posnoise-dir <POSNoise checkout @4b0d982> --cache <scratch dir>

What it does
- Builds ASF with the project adapter (seed 13) and checks the split manifest against W6's.
- Puts every val PERSON (split unit) in the calibration or evaluation half (salted SHA-256),
  then samples pairs INSIDE each half with the project's sampler (k=25, q=5 derived pairs,
  positive_same_topic, positive_cross_topic, negative_same_topic; 4 positives, 8 negatives per
  author; sampler seed 4004). Only the 25x5 pairs are kept.
- LUAR: the runner's own comparator E2 (as in w6_asf_val), raw cosine.
- LambdaG: the R6 scorer (POSNoise sm, order 10, KN, train-author reference <=50 msgs each,
  seed 13) with r=30 replications; one set of draws per known side.

Output (no text): artifacts/analyses/i4_scores-<hash8>/{scores.parquet, groups.parquet,
meta.json, checksums.sha256}. Text and POSNoise output stay in the --cache scratch dir.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import importlib.util
import json
import multiprocessing as mp
import pickle
import sys
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from textstyle_eval.artifacts.io import write_checksums, write_json
from textstyle_eval.pairs import PairSamplerConfig, sample_pairs
from textstyle_eval.runner.comparators import build_comparator
from textstyle_eval.runner.config import ComparatorConfig
from textstyle_eval.runner.run import _build_dataset, _score_pairs

DATASET_CONFIG = "packages/eval/textstyle_eval/datasets/configs/asf_mailing_lists.yaml"
W6_SPLIT_HASH = "c6ec17d892edd65eea430a638d8efdee7da60a6aedcd366a07dc737bd0900f50"
HALF_SALT = "i4-email-fusion-v1"
SAMPLER_SEED = 4004
K, Q = 25, 5
SAMPLER = PairSamplerConfig(
    messages_per_side=(K,),
    questioned_sizes=(Q,),
    strata=("positive_same_topic", "positive_cross_topic", "negative_same_topic"),
    positives_per_author=4,
    negatives_per_author=8,
)
LUAR = ComparatorConfig(
    id="E2", kind="luar", params={"window_tokens": 1000000, "min_window_fraction": 0.0}
)
R = 30
REF_PER_AUTHOR = 50
REF_SEED = 13


def _r6() -> Any:
    """The R6 scorer module (POSNoise + per-known-side LambdaG), loaded from its file."""
    path = Path(__file__).with_name("r6_lambdag_score.py")
    spec = importlib.util.spec_from_file_location("r6_lambdag_score", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["r6_lambdag_score"] = mod
    spec.loader.exec_module(mod)
    return mod


def half_of(unit: str) -> int:
    return int(hashlib.sha256(f"{HALF_SALT}\x1f{unit}".encode()).hexdigest(), 16) % 2


def hashed(x: str) -> str:
    return hashlib.sha256(f"{HALF_SALT}\x1fid\x1f{x}".encode()).hexdigest()[:16]


def build(cache: Path) -> dict[str, Any]:
    path = cache / "i4-build.pkl"
    if path.exists():
        out: dict[str, Any] = pickle.loads(path.read_bytes())
        return out
    _, built = _build_dataset(Path(DATASET_CONFIG), Path("."))
    sm = built.split_manifest
    if sm.manifest_hash != W6_SPLIT_HASH:
        raise SystemExit("split manifest differs from W6's; stop")
    units = dict(sm.split_units or {})
    val = [m for m in built.messages if m.split == "val"]
    halves: dict[int, list[Any]] = {0: [], 1: []}
    for m in val:
        halves[half_of(units.get(m.author_id, m.author_id))].append(m)
    recs = []
    for h, msgs in halves.items():
        pm = sample_pairs(msgs, sm, SAMPLER, SAMPLER_SEED)
        for r in pm.pairs:
            if r.split != "val" or r.questioned_size != Q:
                continue
            recs.append((h, r.model_copy(update={"pair_id": f"h{h}:{r.pair_id}"})))
    train_by_author: dict[str, list[str]] = defaultdict(list)
    for m in built.messages:
        if m.split == "train":
            train_by_author[m.author_id].append(m.message_id)
    need = {i for _, r in recs for i in (*r.message_ids_a, *r.message_ids_b)}
    out = {
        "recs": recs,
        "units": units,
        "train_by_author": dict(train_by_author),
        "val_messages": {m.message_id: m for m in val if m.message_id in need},
        "train_messages": [m for m in built.messages if m.split == "train"],
        "split_hash": sm.manifest_hash,
        "dataset_id": built.split_manifest.dataset_id,
        "n_val_units": len({units.get(m.author_id, m.author_id) for m in val}),
        "val_units_by_half": {
            h: len({units.get(m.author_id, m.author_id) for m in msgs})
            for h, msgs in halves.items()
        },
    }
    path.write_bytes(pickle.dumps(out))
    return out


def score_luar(b: dict[str, Any], cache: Path, emb_cache: Path) -> dict[str, float]:
    path = cache / "i4-luar.pkl"
    if path.exists():
        done: dict[str, float] = pickle.loads(path.read_bytes())
        return done
    import torch

    torch.set_num_threads(2)
    comp = build_comparator(LUAR, b["train_messages"], b["dataset_id"], emb_cache)
    recs = [r for _, r in b["recs"]]
    rows, timing = _score_pairs("E2", comp, recs, (b["val_messages"], b["dataset_id"]), ("i4", {}))
    out = {row["pair_id"]: float(row["score"]) for row in rows}
    out["__version__"] = comp.version  # type: ignore[assignment]
    out["__p50_ms__"] = timing["p50_ms"]
    path.write_bytes(pickle.dumps(out))
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--posnoise-dir", type=Path, required=True)
    ap.add_argument("--cache", type=Path, required=True, help="scratch dir (holds text)")
    ap.add_argument("--emb-cache", type=Path, default=Path("data/cache/embeddings"))
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--stage", choices=["build", "luar", "all"], default="all")
    ap.add_argument("--artifacts", type=Path, default=Path("artifacts"))
    args = ap.parse_args()
    args.cache.mkdir(parents=True, exist_ok=True)
    b = build(args.cache)
    recs = b["recs"]
    print(f"{len(recs)} pairs (25x5) in two halves; val people {b['n_val_units']}", flush=True)
    if args.stage == "build":
        return 0
    luar = score_luar(b, args.cache, args.emb_cache)
    print("LUAR done", flush=True)
    if args.stage == "luar":
        return 0

    r6 = _r6()
    rng = np.random.default_rng(REF_SEED)
    ref_ids: list[str] = []
    tba = b["train_by_author"]
    for a in sorted(tba):
        ids = sorted(tba[a])
        take = rng.choice(len(ids), size=min(len(ids), REF_PER_AUTHOR), replace=False)
        ref_ids += [ids[i] for i in sorted(take)]
    text_of = {m.message_id: m.text for m in b["train_messages"] if m.message_id in set(ref_ids)}
    text_of.update({i: m.text for i, m in b["val_messages"].items()})
    val_ids = sorted(b["val_messages"])
    # POSNoise cache shared with R6's (same masker, same scratch layout)
    cpath = args.cache / "posnoise-asf.pkl"
    masked: dict[str, str] = pickle.loads(cpath.read_bytes()) if cpath.exists() else {}
    todo = [i for i in (*ref_ids, *val_ids) if i not in masked]
    t0 = time.perf_counter()
    if todo:
        pn = r6.PosNoise(
            args.posnoise_dir / "posnoise/pattern_list/POSNoise_PatternList_En_v2.1.txt"
        )
        masked.update(zip(todo, pn.mask_many([text_of[i] for i in todo]), strict=True))
        cpath.write_bytes(pickle.dumps(masked))
    posnoise_s = time.perf_counter() - t0
    print(f"POSNoise {len(todo)} new messages in {posnoise_s:.0f}s", flush=True)
    from lambdag import LambdaGMethod

    pre = LambdaGMethod(
        basis="tokens", order=10, smoothing="kneser_ney", lowercasing=False,
        sentenize=True, num_references=1,
    )._preprocess_text  # fmt: skip
    sents = {i: pre(masked[i]) for i in (*ref_ids, *val_ids)}
    ref = [s for i in ref_ids for s in sents[i]]

    groups: dict[str, dict[str, Any]] = {}
    for h, p in recs:
        key = hashlib.sha256("\x1f".join(p.message_ids_a).encode()).hexdigest()[:16]
        g = groups.setdefault(key, {"known": p.message_ids_a, "q": set(), "pairs": []})
        g["q"].update(p.message_ids_b)
        g["pairs"].append((h, p))
    keys = sorted(groups)
    jobs = []
    for k in keys:
        g = groups[k]
        g["qlist"] = sorted(g["q"])
        jobs.append((k, [sents[i] for i in g["known"]], [sents[i] for i in g["qlist"]]))
    # resumable: partial results in scratch
    ppath = args.cache / "i4-lambdag-partial.pkl"
    part: dict[str, tuple[list[float], float]] = (
        pickle.loads(ppath.read_bytes()) if ppath.exists() else {}
    )
    jobs = [j for j in jobs if j[0] not in part]
    print(f"{len(groups)} known sides, {len(jobs)} to score; ref sents {len(ref)}", flush=True)
    t1 = time.perf_counter()
    with mp.get_context("fork").Pool(args.workers, r6._init_worker, (ref, R)) as pool:
        for n, (k, vals, s) in enumerate(pool.imap_unordered(r6._score_group, jobs, chunksize=1)):
            part[k] = (vals, s)
            if n % 100 == 0:
                ppath.write_bytes(pickle.dumps(part))
                print(f"{n}/{len(jobs)} known sides, {time.perf_counter() - t1:.0f}s", flush=True)
    ppath.write_bytes(pickle.dumps(part))
    wall = time.perf_counter() - t1

    units = b["units"]
    rows, grows = [], []
    for k in keys:
        g = groups[k]
        vals, secs = part[k]
        contrib = dict(zip(g["qlist"], vals, strict=True))
        for h, p in g["pairs"]:
            qtok = sum(len(s) for i in p.message_ids_b for s in sents[i])
            lg = float(sum(contrib[i] for i in p.message_ids_b))
            rows.append(
                {
                    "pair_id": p.pair_id,
                    "half": h,
                    "label": int(p.label),
                    "stratum": p.stratum,
                    "author_a": hashed(units.get(p.author_a, p.author_a)),
                    "author_b": hashed(units.get(p.author_b, p.author_b)),
                    "luar_raw": luar[p.pair_id],
                    "lambdag_raw": lg,
                    "questioned_tokens": qtok,
                    "group": k,
                }
            )
        grows.append({"group": k, "seconds": secs, "n_pairs": len(g["pairs"])})
    scores = pd.DataFrame(rows)
    spec = {
        "dataset_config": DATASET_CONFIG,
        "split_manifest_hash": b["split_hash"],
        "half_salt": HALF_SALT,
        "sampler": SAMPLER.model_dump(mode="json"),
        "sampler_seed": SAMPLER_SEED,
        "luar": LUAR.model_dump(mode="json"),
        "lambdag": {"order": 10, "r": R, "ref_per_author": REF_PER_AUTHOR, "ref_seed": REF_SEED},
    }
    h8 = hashlib.sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest()[:8]
    out = args.artifacts / "analyses" / f"i4_scores-{h8}"
    out.mkdir(parents=True, exist_ok=True)
    scores.to_parquet(out / "scores.parquet", index=False)
    pd.DataFrame(grows).to_parquet(out / "groups.parquet", index=False)
    import lambdag

    write_json(
        out / "meta.json",
        {
            "spec": spec,
            "plan": "docs/notes/I4-plan.md",
            "score_semantics": {
                "luar_raw": "uncalibrated similarity (raw cosine)",
                "lambdag_raw": "uncalibrated lambdaG (log10 grammar-model likelihood ratio sum)",
            },
            "author_ids": "salted hashes of split units (people)",
            "software": {
                "luar": luar["__version__"],
                "lambdag": "0.2.0 (PyPI wheel sha256 a42988ec5a30860c5f4edfc4556d12cb83710657"
                "142ab93d526bd19ad0d1465f)",
                "lambdag_file": lambdag.__file__,
                "spacy": importlib.metadata.version("spacy"),
                "spacy_model": "en_core_web_sm 3.8.0 (wheel sha256 1932429db727d4bff3deed6b34c"
                "fc05df17794f4a52eeb26cf8928f7c1a0fb85); reference default is lg",
                "posnoise": "Halvani/POSNoise @4b0d982272dc3d521f90cf86397553f42c7b207f, pattern "
                "list En v2.1, re-implemented in scripts/r6_lambdag_score.py",
            },
            "counts": {
                "pairs": len(scores),
                "known_sides": len(keys),
                "val_people": b["n_val_units"],
                "val_people_by_half": b["val_units_by_half"],
                "reference_messages": len(ref_ids),
                "reference_sentences": len(ref),
                "reference_train_authors": len(tba),
            },
            "timing": {
                "luar_pair_ms_p50": luar["__p50_ms__"],
                "posnoise_seconds_this_call": posnoise_s,
                "posnoise_messages_this_call": len(todo),
                "lambdag_wall_seconds_this_call": wall,
                "workers": args.workers,
                "known_side_seconds_p50": float(np.median([v[1] for v in part.values()])),
                "known_side_seconds_p95": float(np.quantile([v[1] for v in part.values()], 0.95)),
            },
        },
    )
    write_checksums(out)
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
