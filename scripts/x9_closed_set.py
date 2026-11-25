"""X9: closed-set attribution on Wikipedia (MAC). Pick the true author of an article excerpt
from 10 candidates (1 true + 9 distractors who write on similar topics).

Design (all choices seeded):
- Every editor gets fixed KNOWN samples: k article messages and k talk messages.
- A TARGET editor also has a QUESTIONED excerpt: q article messages from pages (title families)
  that appear in none of its known samples.
- Distractors: 9 other editors from the same split whose known samples share no page with the
  questioned excerpt (so no candidate, true or false, has seen the questioned page).
  "similar": the 9 whose known ARTICLE text is most similar to the questioned text in word
  TF-IDF (topic); "random": 9 at random. The same distractors are used in every condition.
- Conditions (which known sample each candidate contributes):
    article: everyone's article sample (same register as the questioned text)
    talk:    everyone's talk sample (all cross-register)
    mixed:   true author's TALK sample, distractors' ARTICLE samples (register-mismatch trap)
- Comparators: E0 char n-grams, E1 stylometry, E2 LUAR, E3 STAR (LUAR: single window as in
  X7; STAR: 384-token windows, mean-pooled, as in R0).
  E0/E1 and the word-TF-IDF topic model are fit on train-half A. Fusion is fit on episodes
  built from train-half B (disjoint authors), then applied unchanged to val:
    fusion_avg: mean of within-episode z-scores (no fitting)
    fusion_lr:  logistic regression on within-episode z-scores
- Metrics per (split, q, distractors, condition): top-1, top-3, mean reciprocal rank, with
  episode bootstrap (one episode per target editor, so this is author-grouped by target).
  Paired bootstrap differences vs LUAR. Chance top-1 = 0.10.

    uv run python scripts/x9_closed_set.py [--out artifacts/analyses]

Writes <out>/x9_closed_set-<hash8>/{results.json, episodes.parquet}. Aggregates and hashed
editor IDs only; no text.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import subprocess
from collections import defaultdict
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from sklearn.feature_extraction.text import TfidfVectorizer  # type: ignore[import-untyped]
from sklearn.linear_model import LogisticRegression  # type: ignore[import-untyped]
from textstyle_core.schemas import Corpus, Message
from textstyle_eval.artifacts.io import sha256_file, write_json
from textstyle_eval.runner.comparators import build_comparator
from textstyle_eval.runner.config import ComparatorConfig
from textstyle_eval.runner.run import _build_dataset, hash_author

DATASET_CONFIG = Path("packages/eval/textstyle_eval/datasets/configs/mac_en_local23.yaml")
COMPARATORS: list[dict[str, Any]] = [
    {
        "id": "E0",
        "kind": "char_ngram",
        "params": {"analyzer": "char", "ngram_range": [2, 5], "min_df": 2},
    },
    {"id": "E1", "kind": "stylometry", "params": {}},
    {"id": "E2", "kind": "luar", "params": {"window_tokens": 1000000, "min_window_fraction": 0.0}},
    {"id": "E3", "kind": "star", "params": {"window_tokens": 384, "min_window_fraction": 0.25}},
]
COMP_IDS: list[str] = [str(c["id"]) for c in COMPARATORS]
K_KNOWN = 10
Q_SIZES = (1, 5)
N_CAND = 10
SEED = 13
N_BOOT = 1000


def _half(author: str) -> str:
    return "A" if int(hashlib.sha256(author.encode()).hexdigest(), 16) % 2 == 0 else "B"


def _corpus(cid: str, msgs: Sequence[Message]) -> Corpus:
    return Corpus(corpus_id=cid, author_slot="A", messages=tuple(msgs), source_dataset="x9")


def _samples(msgs_by_author: dict[str, list[Message]], seed: int) -> dict[str, dict[str, Any]]:
    """Fixed known samples (article/talk) and, when possible, a questioned excerpt."""
    out: dict[str, dict[str, Any]] = {}
    for a in sorted(msgs_by_author):
        rng = random.Random(f"{seed}:{a}")
        art = sorted(
            (m for m in msgs_by_author[a] if m.topic == "article"), key=lambda m: m.message_id
        )
        talk = sorted(
            (m for m in msgs_by_author[a] if m.topic == "talk"), key=lambda m: m.message_id
        )
        if len(art) < K_KNOWN or len(talk) < K_KNOWN:
            continue
        rng.shuffle(art)
        rng.shuffle(talk)
        known_art, known_talk = art[:K_KNOWN], talk[:K_KNOWN]
        known_pages = {m.conversation_id for m in known_art + known_talk}
        rest = [m for m in art[K_KNOWN:] if m.conversation_id not in known_pages]
        q = rest[: max(Q_SIZES)] if len(rest) >= max(Q_SIZES) else None
        out[a] = {
            "article": known_art,
            "talk": known_talk,
            "pages": known_pages,
            "questioned": q,
        }
    return out


def _episodes(
    samples: dict[str, dict[str, Any]], topic_vec: TfidfVectorizer, seed: int
) -> list[dict[str, Any]]:
    authors = sorted(samples)
    art_mat = topic_vec.transform(
        [" ".join(m.text for m in samples[a]["article"]) for a in authors]
    )
    eps = []
    for t in authors:
        qmsgs = samples[t]["questioned"]
        if qmsgs is None:
            continue
        qpages = {m.conversation_id for m in qmsgs}
        pool = [i for i, a in enumerate(authors) if a != t and not (samples[a]["pages"] & qpages)]
        if len(pool) < N_CAND - 1:
            continue
        qv = topic_vec.transform([" ".join(m.text for m in qmsgs)])
        sims = (art_mat[pool] @ qv.T).toarray().ravel()
        order = np.argsort(-sims, kind="stable")
        similar = [authors[pool[i]] for i in order[: N_CAND - 1]]
        rng = random.Random(f"{seed}:distract:{t}")
        rand = rng.sample([authors[i] for i in pool], N_CAND - 1)
        eps.append({"target": t, "similar": similar, "random": rand})
    return eps


CONDITIONS = {
    # condition -> (register of true author's known, register of distractors' known)
    "article": ("article", "article"),
    "talk": ("talk", "talk"),
    "mixed": ("talk", "article"),
}


def _score_split(
    split: str,
    samples: dict[str, dict[str, Any]],
    eps: list[dict[str, Any]],
    scorers: dict[str, Any],
    salt: str,
) -> pd.DataFrame:
    known_corpus = {
        (a, reg): _corpus(f"{split}/{hash_author(a, salt)}/{reg}", s[reg])
        for a, s in samples.items()
        for reg in ("article", "talk")
    }
    cache: dict[tuple[str, int, str, str, str], float] = {}
    rows = []
    for ep in eps:
        t = ep["target"]
        for q in Q_SIZES:
            qc = _corpus(f"{split}/{hash_author(t, salt)}/q{q}", samples[t]["questioned"][:q])
            for dkind in ("similar", "random"):
                for cond, (treg, dreg) in CONDITIONS.items():
                    cands = [(t, treg, 1)] + [(d, dreg, 0) for d in ep[dkind]]
                    for cand, reg, lab in cands:
                        row = {
                            "split": split,
                            "target": hash_author(t, salt),
                            "q": q,
                            "distractors": dkind,
                            "condition": cond,
                            "candidate": hash_author(cand, salt),
                            "label": lab,
                        }
                        for cid, sc in scorers.items():
                            key = (t, q, cand, reg, cid)
                            if key not in cache:
                                cs = sc.score(qc, known_corpus[(cand, reg)])
                                raw = cs.raw_score
                                if raw is None:
                                    cache[key] = float("nan")
                                else:
                                    cache[key] = -raw if "distance" in cs.score_semantics else raw
                            row[cid] = cache[key]
                        rows.append(row)
    return pd.DataFrame(rows)


def _zscore(df: pd.DataFrame) -> pd.DataFrame:
    keys = ["split", "target", "q", "distractors", "condition"]
    z = df.copy()
    for c in COMP_IDS:
        g = z.groupby(keys)[c]
        sd = g.transform("std").replace(0, np.nan)
        z[f"z_{c}"] = ((z[c] - g.transform("mean")) / sd).fillna(0.0)
    return z


def _ranks(df: pd.DataFrame, cols: list[str]) -> pd.DataFrame:
    """One row per episode: rank of the true author under each scoring column (1 = best).
    Ties count against the true author (pessimistic)."""
    keys = ["split", "target", "q", "distractors", "condition"]
    out = []
    for k, g in df.groupby(keys, sort=True):
        r = dict(zip(keys, k, strict=True))
        true = g[g.label == 1]
        for c in cols:
            ts = float(true[c].iloc[0])
            r[f"rank_{c}"] = int((g[c] >= ts).sum())
        out.append(r)
    return pd.DataFrame(out)


def _metric_table(ep: pd.DataFrame, cols: list[str]) -> list[dict[str, Any]]:
    rng = np.random.default_rng(0)
    res = []
    for (split, q, dk, cond), g in ep.groupby(["split", "q", "distractors", "condition"]):
        n = len(g)
        idx = rng.integers(0, n, size=(N_BOOT, n))
        ranks = {c: g[f"rank_{c}"].to_numpy() for c in cols}

        def stats(r: np.ndarray) -> dict[str, np.ndarray]:
            return {"top1": (r == 1).astype(float), "top3": (r <= 3).astype(float), "mrr": 1.0 / r}

        for c in cols:
            row: dict[str, Any] = {
                "split": split,
                "q": int(str(q)),
                "distractors": dk,
                "condition": cond,
                "scorer": c,
                "n_targets": n,
            }
            st = stats(ranks[c])
            for m, v in st.items():
                boot = v[idx].mean(axis=1)
                row[m] = float(v.mean())
                row[f"{m}_ci"] = [float(np.quantile(boot, 0.025)), float(np.quantile(boot, 0.975))]
            if c != "E2":
                d = st["top1"] - stats(ranks["E2"])["top1"]
                boot = d[idx].mean(axis=1)
                row["top1_minus_E2"] = float(d.mean())
                row["top1_minus_E2_ci"] = [
                    float(np.quantile(boot, 0.025)),
                    float(np.quantile(boot, 0.975)),
                ]
            res.append(row)
    return res


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=Path("artifacts/analyses"))
    ap.add_argument("--cache", type=Path, default=Path("data/cache/embeddings"))
    args = ap.parse_args()
    base = Path(".")

    adapter, built = _build_dataset(base / DATASET_CONFIG, base)
    sm = built.split_manifest
    salt = sm.manifest_hash
    by_author: dict[tuple[str, str], list[Message]] = defaultdict(list)
    for m in built.messages:
        if m.split in ("train", "val"):
            by_author[(m.split, m.author_id)].append(m)

    train_a = [
        m for (s, a), ms in by_author.items() if s == "train" and _half(a) == "A" for m in ms
    ]
    train_b = {a: ms for (s, a), ms in by_author.items() if s == "train" and _half(a) == "B"}
    val = {a: ms for (s, a), ms in by_author.items() if s == "val"}

    topic_vec = TfidfVectorizer(
        analyzer="word", lowercase=True, stop_words="english", min_df=2, sublinear_tf=True
    ).fit([m.text for m in train_a if m.topic == "article"])

    scorers: dict[str, Any] = {}
    revisions: dict[str, str] = {}
    caches = []
    for c in COMPARATORS:
        comp = build_comparator(ComparatorConfig(**c), train_a, adapter.dataset_id, args.cache)
        scorers[c["id"]] = comp.scorer
        revisions[c["id"]] = comp.version
        revisions.update(comp.revisions)
        caches += comp.caches

    frames = []
    counts = {}
    for split, pool in (("train_B", train_b), ("val", val)):
        samples = _samples(pool, SEED)
        eps = _episodes(samples, topic_vec, SEED)
        counts[split] = {
            "editors_with_known_samples": len(samples),
            "targets": len(eps),
        }
        frames.append(_score_split(split, samples, eps, scorers, salt))
    for enc in caches:
        enc.save()
    df = _zscore(pd.concat(frames, ignore_index=True))

    zcols = [f"z_{c}" for c in COMP_IDS]
    # Fit fusion only on same-register episodes. In "mixed" the true author is the only
    # candidate whose known text is talk, so a model fit there learns to pick the odd one out
    # (a design artifact, not authorship). Found in the first X9 run, which fit on all three.
    tr = df[(df.split == "train_B") & (df.condition != "mixed")]
    lr = LogisticRegression(C=1.0, max_iter=1000).fit(tr[zcols].to_numpy(), tr["label"].to_numpy())
    df["fusion_lr"] = df[zcols].to_numpy() @ lr.coef_.ravel()
    df["fusion_avg"] = df[zcols].mean(axis=1)

    cols = [*COMP_IDS, "fusion_avg", "fusion_lr"]
    ep = _ranks(df, cols)
    table = _metric_table(ep, cols)

    payload = {
        "experiment": "X9 closed-set attribution (1 of 10 candidates), Wikipedia MAC",
        "dataset_config": str(DATASET_CONFIG),
        "split_manifest_hash": sm.manifest_hash,
        "pair_manifest_hash": built.pair_manifest.manifest_hash,
        "design": {
            "k_known": K_KNOWN,
            "q_sizes": list(Q_SIZES),
            "n_candidates": N_CAND,
            "seed": SEED,
            "conditions": {
                k: {"true_known": v[0], "distractor_known": v[1]} for k, v in CONDITIONS.items()
            },
            "distractors": (
                "similar = top-9 word-TF-IDF cosine (questioned q=5 text vs known article "
                "text); random = seeded"
            ),
            "page_rule": (
                "no candidate's known sample shares a page title family with the questioned excerpt"
            ),
            "fit": (
                "E0/E1/topic TF-IDF on train half A; fusion_lr on train half B episodes of the "
                "article and talk conditions only (not mixed); evaluated on val"
            ),
            "ties": "count against the true author",
            "bootstrap": f"episode (= target editor) bootstrap, B={N_BOOT}, seed 0, percentile 95%",
        },
        "comparators": COMPARATORS,
        "revisions": revisions,
        "fusion_lr_coefficients": dict(zip(zcols, lr.coef_.ravel().tolist(), strict=True)),
        "counts": counts,
        "chance_top1": 1.0 / N_CAND,
        "results": table,
        "script_sha256": sha256_file(Path(__file__)),
        "git_sha": subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=False
        ).stdout.strip()
        or None,
    }
    h = hashlib.sha256(json.dumps(payload["design"], sort_keys=True).encode()).hexdigest()[:8]
    out = args.out / f"x9_closed_set-{h}"
    out.mkdir(parents=True, exist_ok=True)
    ep.to_parquet(out / "episodes.parquet", index=False)
    df.to_parquet(out / "candidate_scores.parquet", index=False)  # hashed IDs, scores only
    payload["episodes_sha256"] = sha256_file(out / "episodes.parquet")
    write_json(out / "results.json", payload)
    print(out)


if __name__ == "__main__":
    main()
