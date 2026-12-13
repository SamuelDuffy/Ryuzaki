"""I4: build the grammar view's reference model (apps/api/textstyle_api/lambdag_view.py).

TRAIN-split ASF authors only, at most 50 messages each (seed 13): the same pool as the R6/I4
LambdaG scorer. Masked with the API's own POSNoise and sentence-split with its own
`sentences`, so the served reference is exactly what the endpoint expects.

    OMP_NUM_THREADS=2 uv run python scripts/i4_build_lambdag_reference.py \
        --cache <scratch dir with i4-build.pkl> --posnoise-dir <POSNoise checkout @4b0d982>

Writes data/models/lambdag_ref-<hash8>.json.gz (gitignored: text-derived token sequences;
never commit it) and artifacts/analyses/i4_reference-<hash8>/{meta.json, checksums.sha256}
(hash and counts only, no text).
"""

from __future__ import annotations

import argparse
import hashlib
import pickle
from pathlib import Path

import numpy as np
from textstyle_api.lambdag_view import PosNoise, sentences, write_reference
from textstyle_eval.artifacts.io import write_checksums, write_json

PATTERN_FILE = "posnoise/pattern_list/POSNoise_PatternList_En_v2.1.txt"
PATTERN_SHA256 = "fcdc7babf5ad8c3ac4f8942cd6b63829f1a57afb17a84b75874021ef11293934"
REF_PER_AUTHOR = 50
REF_SEED = 13
DATASET_CONFIG = "packages/eval/textstyle_eval/datasets/configs/asf_mailing_lists.yaml"
POPULATION = "ASF technical mailing lists, train-split authors (<= 50 messages each)"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--cache", type=Path, required=True)
    ap.add_argument("--posnoise-dir", type=Path, required=True)
    ap.add_argument("--models", type=Path, default=Path("data/models"))
    ap.add_argument("--artifacts", type=Path, default=Path("artifacts"))
    args = ap.parse_args()
    pfile = args.posnoise_dir / PATTERN_FILE
    if hashlib.sha256(pfile.read_bytes()).hexdigest() != PATTERN_SHA256:
        raise SystemExit("POSNoise pattern list differs from En v2.1 @4b0d982")
    patterns = [p for p in pfile.read_text(encoding="utf-8").splitlines() if p.strip()]
    b = pickle.loads((args.cache / "i4-build.pkl").read_bytes())
    train = [m for m in b["train_messages"] if m.split == "train"]
    if len(train) != len(b["train_messages"]):
        raise SystemExit("non-train message in the reference pool")
    tba = b["train_by_author"]
    rng = np.random.default_rng(REF_SEED)
    ref_ids: list[str] = []
    for a in sorted(tba):
        ids = sorted(tba[a])
        take = rng.choice(len(ids), size=min(len(ids), REF_PER_AUTHOR), replace=False)
        ref_ids += [ids[i] for i in sorted(take)]
    text_of = {m.message_id: m.text for m in train}
    masked = PosNoise(patterns).mask_many([text_of[i] for i in ref_ids])
    # Consistency with the research scorer's cached masking (same algorithm, scratch cache).
    agree = None
    cpath = args.cache / "posnoise-asf.pkl"
    if cpath.exists():
        cached = pickle.loads(cpath.read_bytes())
        both = [(m, cached[i]) for m, i in zip(masked, ref_ids, strict=True) if i in cached]
        agree = {"n": len(both), "identical": sum(a == c for a, c in both)}
    sents = [s for m in masked for s in sentences(m)]
    tmp = args.models / "lambdag_ref-building.json.gz"
    sha = write_reference(
        tmp,
        sents,
        patterns,
        population=POPULATION,
        n_authors=len(tba),
        provenance={
            "dataset_config": DATASET_CONFIG,
            "split_manifest_hash": b["split_hash"],
            "ref_per_author": REF_PER_AUTHOR,
            "ref_seed": REF_SEED,
            "posnoise": "Halvani/POSNoise @4b0d982, En v2.1, spaCy en_core_web_sm 3.8.0",
            "lambdag": "0.2.0",
        },
    )
    path = args.models / f"lambdag_ref-{sha[:8]}.json.gz"
    tmp.replace(path)
    out = args.artifacts / "analyses" / f"i4_reference-{sha[:8]}"
    out.mkdir(parents=True, exist_ok=True)
    write_json(
        out / "meta.json",
        {
            "model_file": str(path),
            "model_sha256": sha,
            "note": "the model file holds text-derived POSNoise token sequences: gitignored, "
            "never committed",
            "population": POPULATION,
            "split_manifest_hash": b["split_hash"],
            "n_train_authors": len(tba),
            "n_messages": len(ref_ids),
            "n_sentences": len(sents),
            "posnoise_pattern_sha256": PATTERN_SHA256,
            "agreement_with_research_masking": agree,
        },
    )
    write_checksums(out)
    print(f"wrote {path} sha256 {sha}; meta {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
