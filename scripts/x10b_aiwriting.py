"""X10b: does AI-assisted writing break authorship verification?

Stage 1 (project env):  uv run python scripts/x10b_aiwriting.py prepare enron
Stage 2 (mlx env):      ~/.local/mlx-venv/bin/python -I scripts/x10b_rewrite.py \
                            data/derived/x10b/enron
Stage 3 (project env):  uv run python scripts/x10b_aiwriting.py score enron

Design (val authors only; E0/E1 fit on the same dataset's TRAIN split):
- Each eligible val author gets two disjoint fixed message samples of k messages: KNOWN
  (their history) and QUESTIONED. A local model (scripts/x10b_rewrite.py) rewrites every
  sampled message in two modes: "polish" (light help) and "regenerate" (model's own words).
- Pairs: every (known of A, questioned of B), A == B positive, A != B negative.
- Conditions:
    orig            known orig   vs questioned orig        (baseline)
    q_polish        known orig   vs questioned polished    (suspect's history is pre-AI)
    q_regen         known orig   vs questioned regenerated
    both_polish     known polish vs questioned polished    (everyone uses AI)
    both_regen      known regen  vs questioned regenerated
- Metrics per comparator x condition: ROC-AUC (author-grouped bootstrap CI), mean score of
  same/different-author pairs, and the false-match rate (FPR) and hit rate (TPR) at a FIXED
  threshold = the 5%-FPR threshold on the ORIGINAL condition (so orig FPR <= 5% by
  construction; the other conditions show how that fixed operating point moves).
  The threshold is chosen on the same val authors' original texts: exploratory, stated.

Outputs: data/derived/x10b/<ds>/ (texts; gitignored) and
artifacts/analyses/x10b_<ds>-<hash8>/{results.json, scores.parquet} (aggregates, hashed IDs).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from textstyle_core.schemas import Corpus, Message
from textstyle_eval.artifacts.io import sha256_file, write_json
from textstyle_eval.metrics import (
    PairSet,
    author_grouped_bootstrap,
    confusion_at_threshold,
    roc_auc,
    select_threshold_at_fpr,
)
from textstyle_eval.runner.comparators import build_comparator
from textstyle_eval.runner.config import ComparatorConfig
from textstyle_eval.runner.run import _build_dataset, hash_author

DATASETS: dict[str, dict[str, Any]] = {
    "enron": {
        "config": "packages/eval/textstyle_eval/datasets/configs/enron_email.yaml",
        # Enron val authors; E0/E1 fit on Reddit train, as in the W3-A Enron runs.
        "fit_config": "packages/eval/textstyle_eval/datasets/configs/convokit_subreddit.yaml",
        "k": 10,
        "kind": "email",
    },
    "sms": {
        "config": "packages/eval/textstyle_eval/datasets/configs/nus_sms.yaml",
        # NUS SMS has no train split; E0/E1 fit on Reddit train, as in the W3-A SMS runs.
        "fit_config": "packages/eval/textstyle_eval/datasets/configs/convokit_subreddit_q.yaml",
        "k": 25,
        "kind": "text message",
    },
}
COMPARATORS = [
    {
        "id": "E0",
        "kind": "char_ngram",
        "params": {"analyzer": "char", "ngram_range": [2, 5], "min_df": 2},
    },
    {"id": "E1", "kind": "stylometry", "params": {}},
    {"id": "E2", "kind": "luar", "params": {"window_tokens": 1000000, "min_window_fraction": 0.0}},
    {"id": "E3", "kind": "star", "params": {"window_tokens": 384, "min_window_fraction": 0.25}},
]
CONDITIONS = {
    "orig": ("orig", "orig"),
    "q_polish": ("orig", "polish"),
    "q_regen": ("orig", "regenerate"),
    "both_polish": ("polish", "polish"),
    "both_regen": ("regenerate", "regenerate"),
}
SEED = 13
MAX_AUTHORS = 60


def _workdir(ds: str) -> Path:
    return Path("data/derived/x10b") / ds


def _samples(msgs: list[Message], k: int) -> dict[str, dict[str, list[Message]]]:
    by: dict[str, list[Message]] = defaultdict(list)
    for m in msgs:
        if m.split == "val" and m.text.strip():
            by[m.author_id].append(m)
    out = {}
    authors = sorted(a for a, ms in by.items() if len(ms) >= 2 * k)
    rng = np.random.default_rng(SEED)
    if len(authors) > MAX_AUTHORS:
        authors = sorted(rng.choice(authors, size=MAX_AUTHORS, replace=False).tolist())
    for a in authors:
        ms = sorted(by[a], key=lambda m: m.message_id)
        idx = np.random.default_rng(
            [SEED, int(hashlib.sha256(a.encode()).hexdigest()[:8], 16)]
        ).permutation(len(ms))
        pick = [ms[i] for i in idx[: 2 * k]]
        out[a] = {"known": pick[:k], "questioned": pick[k:]}
    return out


def prepare(ds: str) -> None:
    spec = DATASETS[ds]
    _, built = _build_dataset(Path(spec["config"]), Path("."))
    samples = _samples(list(built.messages), spec["k"])
    d = _workdir(ds)
    d.mkdir(parents=True, exist_ok=True)
    n = 0
    with (d / "to_rewrite.jsonl").open("w", encoding="utf-8") as f:
        for a in samples:
            for side in ("known", "questioned"):
                for m in samples[a][side]:
                    f.write(
                        json.dumps({"id": m.message_id, "kind": spec["kind"], "text": m.text})
                        + "\n"
                    )
                    n += 1
    print(f"{ds}: {len(samples)} val authors, {n} messages to rewrite -> {d / 'to_rewrite.jsonl'}")


# Deterministic tidy-up of model output before scoring. A sender would delete these before
# sending, and they are identical across ALL rewritten texts, so leaving them in would inflate
# different-author similarity in the both-AI conditions. Measured on the first 1,783 Enron
# rewrites: placeholders in 38% and "Subject:" lines in 36% of "regenerate" outputs.
_PREAMBLE = re.compile(
    r"^\s*(sure|certainly|of course|okay|ok|here(?:'s| is| are)|below is)\b[^\n]{0,120}:\s*\n",
    re.IGNORECASE,
)
_SUBJECT = re.compile(r"^\s*\**subject\**\s*:.*$\n?", re.IGNORECASE | re.MULTILINE)
_PLACEHOLDER = re.compile(
    r"\[[^\]\n]{0,40}(name|recipient|date|company|position|title|contact|phone|email|time)"
    r"[^\]\n]{0,40}\]",
    re.IGNORECASE,
)


def tidy_rewrite(text: str) -> tuple[str, list[str]]:
    """Remove assistant preambles, added subject lines, template placeholders and markdown
    emphasis. Returns the text and the names of the edits applied (for counting)."""
    edits = []
    if _PREAMBLE.search(text):
        text = _PREAMBLE.sub("", text, count=1)
        edits.append("preamble")
    if _SUBJECT.search(text):
        text = _SUBJECT.sub("", text)
        edits.append("subject")
    if _PLACEHOLDER.search(text):
        text = _PLACEHOLDER.sub("", text)
        edits.append("placeholder")
    if "**" in text:
        text = text.replace("**", "")
        edits.append("markdown")
    text = "\n".join(ln.rstrip() for ln in text.strip().split("\n"))
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if len(text) >= 2 and text[0] in '"“' and text[-1] in '"”':
        text = text[1:-1].strip()
        edits.append("quotes")
    return text, edits


def _variant(m: Message, rewrites: dict[tuple[str, str], str], mode: str) -> Message:
    if mode == "orig":
        return m
    return m.model_copy(update={"text": rewrites[(m.message_id, mode)]})


def score(ds: str, out_root: Path, cache: Path) -> None:
    spec = DATASETS[ds]
    adapter, built = _build_dataset(Path(spec["config"]), Path("."))
    salt = built.split_manifest.manifest_hash
    samples = _samples(list(built.messages), spec["k"])
    d = _workdir(ds)
    rewrites: dict[tuple[str, str], str] = {}
    tidy_counts: Counter[str] = Counter()
    for line in (d / "rewrites.jsonl").open(encoding="utf-8"):
        r = json.loads(line)
        tidy, edits = tidy_rewrite(r["text"])
        rewrites[(r["id"], r["mode"])] = tidy
        for e in edits:
            tidy_counts[f"{r['mode']}:{e}"] += 1
    needed = {
        (m.message_id, mode)
        for s in samples.values()
        for side in s.values()
        for m in side
        for mode in ("polish", "regenerate")
    }
    missing = needed - set(rewrites)
    if missing:
        raise SystemExit(f"{len(missing)} rewrites missing; finish x10b_rewrite.py first")
    empty = sum(1 for key in needed if not rewrites[key].strip())

    if spec.get("fit_config"):
        fit_adapter, fit_built = _build_dataset(Path(spec["fit_config"]), Path("."))
    else:
        fit_adapter, fit_built = adapter, built
    train = [m for m in fit_built.messages if m.split == "train"]
    rows = []
    for c in COMPARATORS:
        comp = build_comparator(ComparatorConfig(**c), train, fit_adapter.dataset_id, cache)
        corpora: dict[tuple[str, str, str], Corpus] = {}
        for a, s in samples.items():
            for side in ("known", "questioned"):
                for mode in ("orig", "polish", "regenerate"):
                    ms = tuple(_variant(m, rewrites, mode) for m in s[side])
                    corpora[(a, side, mode)] = Corpus(
                        corpus_id=f"x10b/{ds}/{hash_author(a, salt)}/{side}/{mode}",
                        author_slot="A" if side == "known" else "B",
                        messages=ms,
                        source_dataset=adapter.dataset_id,
                    )
        for cond, (kmode, qmode) in CONDITIONS.items():
            for a in samples:
                for b in samples:
                    cs = comp.scorer.score(
                        corpora[(a, "known", kmode)], corpora[(b, "questioned", qmode)]
                    )
                    raw = cs.raw_score
                    sc = (
                        None if raw is None else (-raw if "distance" in cs.score_semantics else raw)
                    )
                    rows.append(
                        {
                            "comparator": c["id"],
                            "condition": cond,
                            "author_a": hash_author(a, salt),
                            "author_b": hash_author(b, salt),
                            "label": int(a == b),
                            "score": sc,
                            "score_semantics": cs.score_semantics,
                        }
                    )
        for enc in comp.caches:
            enc.save()
    df = pd.DataFrame(rows)

    def pairset(g: pd.DataFrame, name: str) -> PairSet:
        g = g.dropna(subset=["score"])
        return PairSet.from_arrays(
            g["score"].to_numpy(float),
            g["label"].to_numpy(int),
            g["author_a"].to_numpy(str),
            g["author_b"].to_numpy(str),
            score_semantics=str(g["score_semantics"].iloc[0]),
            slice=name,
        )

    results = []
    for cid in [c["id"] for c in COMPARATORS]:
        base = pairset(df[(df.comparator == cid) & (df.condition == "orig")], f"{cid}|orig")
        sel = select_threshold_at_fpr(base, 0.05)
        thr = None if sel is None else float(sel.threshold)
        for cond in CONDITIONS:
            g = df[(df.comparator == cid) & (df.condition == cond)]
            ps = pairset(g, f"{cid}|{cond}")
            auc = author_grouped_bootstrap(ps, roc_auc, n_resamples=1000, seed=0)
            row: dict[str, Any] = {
                "comparator": cid,
                "condition": cond,
                "n_authors": ps.n_authors,
                "n_pos": int(ps.labels.sum()),
                "n_neg": int((~ps.labels).sum()),
                "roc_auc": auc.value,
                "roc_auc_ci": [auc.ci_lower, auc.ci_upper],
                "mean_score_same": float(g[g.label == 1]["score"].mean()),
                "mean_score_diff": float(g[g.label == 0]["score"].mean()),
                "fixed_threshold": thr,
            }
            if thr is not None:
                cr = confusion_at_threshold(
                    ps,
                    thr,
                    threshold_source="5% FPR on orig condition, same val authors (exploratory)",
                )
                row.update(
                    {
                        "fpr_at_orig_threshold": cr.fpr.value,
                        "fp": cr.fp,
                        "tn": cr.tn,
                        "tpr_at_orig_threshold": cr.tpr.value,
                        "tp": cr.tp,
                        "fn": cr.fn,
                    }
                )
            results.append(row)

    meta = (
        json.loads((d / "rewrite_meta.json").read_text())
        if (d / "rewrite_meta.json").exists()
        else None
    )
    payload: dict[str, Any] = {
        "experiment": "X10b AI-assisted writing (local model rewrites)",
        "dataset": ds,
        "dataset_config": spec["config"],
        "fit_dataset_config": spec.get("fit_config"),
        "k": spec["k"],
        "seed": SEED,
        "split_manifest_hash": salt,
        "n_authors": len(samples),
        "n_rewrites": len(needed),
        "n_empty_rewrites": empty,
        "tidy_edits": dict(sorted(tidy_counts.items())),
        "rewrite_meta": meta and {k: meta[k] for k in ("model", "revision", "decoding", "prompts")},
        "rewrites_sha256": sha256_file(d / "rewrites.jsonl"),
        "comparators": COMPARATORS,
        "conditions": {k: {"known": v[0], "questioned": v[1]} for k, v in CONDITIONS.items()},
        "results": results,
        "script_sha256": sha256_file(Path(__file__)),
        "git_sha": subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=False
        ).stdout.strip()
        or None,
    }
    h = hashlib.sha256(
        (payload["rewrites_sha256"] + payload["script_sha256"]).encode()
    ).hexdigest()[:8]
    out = out_root / f"x10b_{ds}-{h}"
    out.mkdir(parents=True, exist_ok=True)
    df.to_parquet(out / "scores.parquet", index=False)
    payload["scores_sha256"] = sha256_file(out / "scores.parquet")
    write_json(out / "results.json", payload)
    print(out)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("stage", choices=["prepare", "score"])
    ap.add_argument("dataset", choices=sorted(DATASETS))
    ap.add_argument("--out", type=Path, default=Path("artifacts/analyses"))
    ap.add_argument("--cache", type=Path, default=Path("data/cache/embeddings"))
    a = ap.parse_args()
    if a.stage == "prepare":
        prepare(a.dataset)
    else:
        score(a.dataset, a.out, a.cache)


if __name__ == "__main__":
    main()
