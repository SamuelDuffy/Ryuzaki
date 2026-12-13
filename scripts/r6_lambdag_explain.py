"""R6 step 3: what LambdaG's token-level explanation looks like, and what it costs, WITHOUT
writing any token. Uses the package's own `lambdag.visualize.llr_computation.
loglikelihood_table_avgllrs` (the R idiolect `lambdaG_visualize` port) on a seeded sample of
evaluation-half pairs from one cell, with the cached POSNoise text from r6_lambdag_score.py.

Recorded per pair: table columns, rows (questioned tokens incl. end-of-sentence), sentences,
seconds, and how the |lambdaG| mass splits across token CATEGORIES (POSNoise placeholder,
kept function word, punctuation, end-of-sentence marker), plus the categories of the 10
tokens with the largest |lambdaG|. Never the tokens themselves.

    <run.sh-style uv overlay> python scripts/r6_lambdag_explain.py --population asf \
        --scores artifacts/analyses/r6_lambdag-asf-<h> --cache <scratch> --cell 25x5 --n 20
-> artifacts/analyses/r6_explain-<population>-<hash8>/{report.json, checksums.sha256}
"""

from __future__ import annotations

import argparse
import hashlib
import json
import pickle
import re
import time
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from textstyle_eval.artifacts.io import write_checksums, write_json

PLACEHOLDERS = set("#§Ø@©µ$¥")
SEED = 0


def category(tok: str) -> str:
    if tok == "</s>":
        return "end_of_sentence"
    core = re.sub(r"[^\w#§Ø@©µ$¥]", "", tok)
    if not core:
        return "punctuation"
    if all(ch in PLACEHOLDERS for ch in core):
        return "posnoise_placeholder"
    return "kept_word"  # function word / safe-pattern word (may carry punctuation)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--population", required=True)
    ap.add_argument("--scores", type=Path, required=True)
    ap.add_argument("--cache", type=Path, required=True)
    ap.add_argument("--cell", default="25x5")
    ap.add_argument("--n", type=int, default=20)
    ap.add_argument("--r", type=int, default=30)
    ap.add_argument("--artifacts", type=Path, default=Path("artifacts"))
    args = ap.parse_args()
    from lambdag import LambdaGMethod
    from lambdag.visualize.llr_computation import loglikelihood_table_avgllrs

    meta = json.loads((args.scores / "meta.json").read_text())
    pm_hash = meta["spec"]["pair_manifest_hash"][:12]
    recs, train_by_author, _ = pickle.loads(
        (args.cache / f"build-{args.population}-{pm_hash}.pkl").read_bytes()
    )
    masked: dict[str, str] = pickle.loads(
        (args.cache / f"posnoise-{args.population}.pkl").read_bytes()
    )
    pre = LambdaGMethod(
        basis="tokens", order=10, smoothing="kneser_ney", lowercasing=False,
        sentenize=True, num_references=1,
    )._preprocess_text  # fmt: skip
    k, q = (int(x) for x in args.cell.split("x"))
    sc = pd.read_parquet(args.scores / "scores.parquet").set_index("pair_id")
    by = {p.pair_id: p for p in recs}
    cand = sorted(
        pid for pid in sc.index[sc.half == 1]
        if by[pid].messages_per_side == k and (by[pid].questioned_size or k) == q
    )  # fmt: skip
    rng = np.random.default_rng(SEED)
    pick = [
        cand[i] for i in sorted(rng.choice(len(cand), size=min(args.n, len(cand)), replace=False))
    ]
    # same reference pool rule as the scorer: train authors' cached masked messages
    ref = [
        list(s)
        for a in sorted(train_by_author)
        for i in sorted(train_by_author[a])
        if i in masked
        for s in pre(masked[i])
    ]
    rows: list[dict[str, Any]] = []
    columns: list[str] = []
    for pid in pick:
        p = by[pid]
        ks = [list(s) for i in p.message_ids_a for s in pre(masked[i])]
        qs = [list(s) for i in p.message_ids_b for s in pre(masked[i])]
        t0 = time.perf_counter()
        tab = loglikelihood_table_avgllrs(
            qs, ks, ref, r=args.r, order=10, rng=np.random.default_rng(SEED)
        )
        secs = time.perf_counter() - t0
        columns = list(tab.columns)
        cats = tab["t"].map(category)
        mass = tab["lambdaG"].abs()
        top = tab.assign(c=cats, m=mass).nlargest(10, "m")
        rows.append(
            {
                "label": int(p.label),
                "seconds": secs,
                "n_rows_tokens": len(tab),
                "n_sentences": int(tab["sentence_id"].nunique()),
                "abs_lambdag_mass_share": {
                    c: float(mass[cats == c].sum() / mass.sum()) if mass.sum() else None
                    for c in ("posnoise_placeholder", "kept_word", "punctuation", "end_of_sentence")
                },
                "token_share": {c: float((cats == c).mean()) for c in sorted(set(cats))},
                "top10_categories": top["c"].value_counts().to_dict(),
                "share_tokens_positive": float((tab["lambdaG"] > 0).mean()),
            }
        )
    df = pd.DataFrame(rows)
    summary = {
        "n_pairs": len(df),
        "n_same_author": int(df.label.sum()),
        "seconds_p50": float(df.seconds.median()),
        "seconds_p95": float(df.seconds.quantile(0.95)),
        "rows_p50": float(df.n_rows_tokens.median()),
        "mean_abs_mass_share": {
            c: float(np.nanmean([r["abs_lambdag_mass_share"][c] or np.nan for r in rows]))
            for c in ("posnoise_placeholder", "kept_word", "punctuation", "end_of_sentence")
        },
        "top10_category_totals": pd.DataFrame([r["top10_categories"] for r in rows])
        .fillna(0)
        .sum()
        .astype(int)
        .to_dict(),
    }
    spec = {"population": args.population, "scores": args.scores.name, "cell": args.cell,
            "n": args.n, "r": args.r, "seed": SEED}  # fmt: skip
    h = hashlib.sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest()[:8]
    out = args.artifacts / "analyses" / f"r6_explain-{args.population}-{h}"
    out.mkdir(parents=True, exist_ok=True)
    write_json(
        out / "report.json",
        {
            "spec": spec,
            "table_columns": columns,
            "note": "columns as returned by lambdag.visualize; column 't' holds the token and is "
            "NOT written here",
            "reference_sentences": len(ref),
            "summary": summary,
            "pairs": rows,
        },
    )
    write_checksums(out)
    print(json.dumps(summary, indent=1))
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
