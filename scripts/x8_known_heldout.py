"""X8 reference condition: LUAR on known writing vs a HELD-OUT known document (no essay, no
disguise), same chunking, same k/q sizes and same authors as the X8 run.

uv run python scripts/x8_known_heldout.py \
    packages/eval/textstyle_eval/datasets/configs/rj_adversarial.yaml

Side A = k chunks from the author's known documents except the last; side B = q chunks of the
last known document. Positives: same author; negatives: every other author's side B.
Writes artifacts/analyses/x8_known_heldout-<hash>/known_heldout.json (+ checksums): IDs are
not stored, only counts, scores summaries and metrics. Nothing is fit.
"""

from __future__ import annotations

import argparse
import hashlib
from collections import defaultdict
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import yaml
from textstyle_core.schemas import Corpus, Message
from textstyle_eval.artifacts.io import write_checksums, write_json
from textstyle_eval.datasets.build import make_adapter
from textstyle_eval.metrics import PairSet, author_grouped_bootstrap, eer, roc_auc, tpr_at_fpr
from textstyle_eval.runner.comparators import build_comparator
from textstyle_eval.runner.config import ComparatorConfig

LUAR = ComparatorConfig(
    id="E2", kind="luar", params={"window_tokens": 1_000_000, "min_window_fraction": 0.0}
)


def _corpus(cid: str, slot: str, msgs: list[Message], n: int, key: list[int]) -> Corpus | None:
    if len(msgs) < n:
        return None
    idx = sorted(np.random.default_rng(key).choice(len(msgs), size=n, replace=False))
    return Corpus(
        corpus_id=cid,
        author_slot=slot,
        messages=tuple(msgs[i] for i in idx),
        source_dataset="rj_adversarial",
    )


def _rec(r: Any) -> dict[str, Any]:
    return {
        "value": r.value,
        "ci_lower": r.ci_lower,
        "ci_upper": r.ci_upper,
        "status": r.result_status,
        "n_authors": r.n_authors,
        "n_pairs": r.n_pairs,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("dataset_config", type=Path)
    ap.add_argument("--cache", type=Path, default=Path("data/cache/embeddings"))
    ap.add_argument("--n-resamples", type=int, default=1000)
    ap.add_argument("--artifacts", type=Path, default=Path("artifacts"))
    args = ap.parse_args()
    cfg = yaml.safe_load(args.dataset_config.read_text())
    ad = make_adapter(cfg, Path.cwd())
    ad.build_corpora(cfg, int(cfg["seed"]))
    built = ad.build_result
    known: dict[str, list[Message]] = defaultdict(list)
    for m in sorted(built.messages, key=lambda x: x.message_id):
        if m.topic == "known" and m.split == "val":
            known[m.author_id].append(m)
    comp = build_comparator(LUAR, [], ad.dataset_id, args.cache)
    results: list[dict[str, Any]] = []
    for k in cfg["pairs"]["messages_per_side"]:
        for q in cfg["pairs"]["questioned_sizes"]:
            sides_a: dict[str, Corpus] = {}
            sides_b: dict[str, Corpus] = {}
            for ai, (a, ms) in enumerate(sorted(known.items())):
                last = sorted({m.conversation_id for m in ms if m.conversation_id})[-1]
                ca = _corpus(
                    f"{ai}/A", "A", [m for m in ms if m.conversation_id != last], k, [ai, k]
                )
                cb = _corpus(
                    f"{ai}/B", "B", [m for m in ms if m.conversation_id == last], q, [ai, q]
                )
                if ca is not None and cb is not None:
                    sides_a[a], sides_b[a] = ca, cb
            rows = [
                {
                    "score": comp.scorer.score(sides_a[a], sides_b[b]).raw_score,
                    "label": int(a == b),
                    "author_a": a,
                    "author_b": b,
                }
                for a in sides_a
                for b in sides_b
            ]
            df = pd.DataFrame(rows)
            ps = PairSet.from_arrays(
                df["score"].to_numpy(float),
                df["label"].to_numpy(int),
                df["author_a"].to_numpy(str),
                df["author_b"].to_numpy(str),
                score_semantics="uncalibrated_similarity",
                slice=f"known_heldout|{k}vs{q}",
                pair_ids=np.arange(len(df)).astype(str),
            )
            pos = df[df.label == 1]["score"]
            results.append(
                {
                    "comparator": "E2",
                    "k": k,
                    "q": q,
                    "n_authors": len(sides_a),
                    "n_pos": int(df.label.sum()),
                    "n_neg": int((df.label == 0).sum()),
                    "positive_score_mean": float(pos.mean()),
                    "negative_score_mean": float(df[df.label == 0]["score"].mean()),
                    "roc_auc": _rec(
                        author_grouped_bootstrap(ps, roc_auc, n_resamples=args.n_resamples, seed=0)
                    ),
                    "eer": _rec(eer(ps)),
                    "tpr_at_fpr_0p05": _rec(
                        author_grouped_bootstrap(
                            ps,
                            lambda p: tpr_at_fpr(p, 0.05),
                            n_resamples=args.n_resamples,
                            seed=0,
                        )
                    ),
                }
            )
    for enc in comp.caches:
        enc.save()
    body = {
        "dataset_id": ad.dataset_id,
        "split_manifest_hash": built.split_manifest.manifest_hash,
        "pair_manifest_hash": built.pair_manifest.manifest_hash,
        "comparator": LUAR.model_dump(mode="json"),
        "encoder_revision": comp.revisions,
        "bootstrap": {"method": "author-grouped vertex bootstrap", "n": args.n_resamples},
        "design": "side A = k chunks of known docs except the last; side B = q chunks of the "
        "last known doc; all ordered author pairs",
        "results": results,
    }
    h = hashlib.sha256(
        (built.pair_manifest.manifest_hash + str(args.n_resamples)).encode()
    ).hexdigest()[:8]
    out = args.artifacts / "analyses" / f"x8_known_heldout-{h}"
    out.mkdir(parents=True, exist_ok=False)
    write_json(out / "known_heldout.json", body)
    write_checksums(out)
    print(f"out_dir: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
