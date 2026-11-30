"""X21: does the time between known and questioned writing weaken same-author detection?

Plan (written before any result): experiments/notes/X21.md. ASF train-split authors only; names,
addresses, URLs, issue keys and project names masked. Raw scores only (uncalibrated
similarity); nothing is fitted on val or test. Committed output holds counts and metrics only.

    uv run python scripts/x21_time_gap.py
"""

from __future__ import annotations

import bisect
import hashlib
import json
import random
import re
from collections import Counter, defaultdict
from datetime import timedelta
from pathlib import Path
from typing import Any

import numpy as np
from textstyle_core.schemas import Corpus, Message
from textstyle_eval.artifacts.io import write_json
from textstyle_eval.datasets.asf_lists import display_names
from textstyle_eval.metrics import PairSet, author_grouped_bootstrap, roc_auc
from textstyle_eval.runner.comparators import build_comparator
from textstyle_eval.runner.config import ComparatorConfig
from textstyle_eval.runner.run import _build_dataset, hash_author

CONFIG = Path("packages/eval/textstyle_eval/datasets/configs/asf_mailing_lists.yaml")
SPLIT = Path("data/derived/asf_mailing_lists/seed-13/split_manifest.json")
RAW = Path("data/raw/asf_lists")
CACHE = Path("data/cache/embeddings")
SEED, K_KNOWN, K_Q = 21, 20, 10
DAY = timedelta(days=1)
BINS: list[tuple[str, timedelta, timedelta | None]] = [
    ("B0 <7d", timedelta(0), 7 * DAY),
    ("B1 7-30d", 7 * DAY, 30 * DAY),
    ("B2 1-6mo", 30 * DAY, 182 * DAY),
    ("B3 6-18mo", 182 * DAY, 547 * DAY),
    ("B4 >18mo", 547 * DAY, None),
]
COMPARATORS: list[dict[str, Any]] = [
    {"id": "E2", "kind": "luar", "params": {"window_tokens": 1000000, "min_window_fraction": 0.0}},
    {"id": "E1", "kind": "stylometry", "params": {}},
]
PROJECTS = ("cassandra", "flink", "hadoop", "hive", "ignite", "kafka", "spark", "tomcat")


# ---------- masking ----------
def _common_words() -> set[str]:
    p = Path("/usr/share/dict/words")
    if not p.exists():
        return set()
    # lower-case entries only: capitalised entries there are mostly proper names
    return {w.strip() for w in p.read_text().splitlines() if w.strip().islower()}


def build_masker() -> Any:
    common = _common_words()
    parts: set[str] = set()
    for lst in sorted(d for d in RAW.iterdir() if d.is_dir() and "@" in d.name):
        for cnt in display_names(sorted(lst.glob("*.mbox"))).values():
            for name in cnt:
                for tok in re.split(r"[^\w']+", name):
                    t = tok.strip("'").casefold()
                    if len(t) >= 3 and t.isalpha() and t not in common:
                        parts.add(t)
    word = re.compile(r"\b[\w']+\b")

    def names_sub(text: str) -> str:
        return word.sub(
            lambda m: "[NAME]" if m.group().strip("'").casefold() in parts else m.group(), text
        )

    subs = [
        (re.compile(r"\b[\w.+-]+@[\w-]+(\.[\w-]+)+\b"), "[EMAIL]"),
        (re.compile(r"(https?://|www\.)\S+", re.IGNORECASE), "[URL]"),
        (re.compile(r"\b[A-Z][A-Z0-9]+-\d+\b"), "[ISSUE]"),
        (re.compile(r"\b(" + "|".join(PROJECTS) + r")\b", re.IGNORECASE), "[PROJECT]"),
    ]

    def mask(text: str) -> str:
        for rx, rep in subs:
            text = rx.sub(rep, text)
        return names_sub(text)

    return mask, len(parts)


# ---------- pairs ----------
def _in_bin(gap: timedelta, lo: timedelta, hi: timedelta | None) -> bool:
    return gap >= lo and (hi is None or gap < hi)


TIMES: dict[int, list[Any]] = {}


def _q_starts(
    msgs: list[Message], t_end: Any, lo: timedelta, hi: timedelta | None, after: int
) -> list[int]:
    """Indices j >= after whose timestamp is in [t_end+lo, t_end+hi) with K_Q messages from j."""
    ts = TIMES.setdefault(id(msgs), [m.timestamp_utc for m in msgs])
    start = max(after, bisect.bisect_left(ts, t_end + lo))
    stop = len(msgs) - K_Q + 1 if hi is None else bisect.bisect_left(ts, t_end + hi)
    return list(range(start, min(stop, len(msgs) - K_Q + 1)))


def build_pairs(
    by_author: dict[str, list[Message]], project: dict[str, str], unit: dict[str, str]
) -> list[dict[str, Any]]:
    rng = random.Random(SEED)
    pairs: list[dict[str, Any]] = []
    authors = sorted(by_author)
    for b, lo, hi in BINS:
        for a in authors:
            msgs = by_author[a]
            options = []
            for i in range(0, len(msgs) - K_KNOWN - K_Q + 1):
                t_end = msgs[i + K_KNOWN - 1].timestamp_utc
                js = _q_starts(msgs, t_end, lo, hi, i + K_KNOWN)
                if js:
                    options.append((i, js))
            if not options:
                continue
            i, js = rng.choice(options)
            j = rng.choice(js)
            t_end = msgs[i + K_KNOWN - 1].timestamp_utc
            known = msgs[i : i + K_KNOWN]
            pairs.append(
                {"bin": b, "a": a, "b": a, "label": 1, "known": known, "q": msgs[j : j + K_Q]}
            )
            # negative: same main project, other person, questioned window in the same gap bin
            cands = []
            for o in authors:
                if o == a or project.get(o) != project.get(a) or unit.get(o, o) == unit.get(a, a):
                    continue
                oj = _q_starts(by_author[o], t_end, lo, hi, 0)
                if oj:
                    cands.append((o, oj))
            if cands:
                o, oj = rng.choice(cands)
                k = rng.choice(oj)
                pairs.append(
                    {
                        "bin": b,
                        "a": a,
                        "b": o,
                        "label": 0,
                        "known": known,
                        "q": by_author[o][k : k + K_Q],
                    }
                )
    return pairs


def _corpus(msgs: list[Message], cid: str, slot: str) -> Corpus:
    return Corpus(corpus_id=cid, author_slot=slot, messages=tuple(msgs), source_dataset="x21")


def main() -> None:
    _, built = _build_dataset(CONFIG, Path("."))
    train = [m for m in built.messages if m.split == "train" and m.timestamp_utc is not None]
    split = json.loads(SPLIT.read_text())
    unit = split.get("split_units") or {}
    mask, n_name_parts = build_masker()

    by_author: dict[str, list[Message]] = defaultdict(list)
    for m in train:
        by_author[m.author_id].append(m)
    for a in by_author:
        by_author[a].sort(key=lambda m: (m.timestamp_utc, m.message_id))
    project = {
        a: min(Counter(m.topic for m in ms if m.topic).items(), key=lambda kv: (-kv[1], kv[0]))[0]
        for a, ms in by_author.items()
    }
    pairs = build_pairs(by_author, project, unit)
    print(f"{len(by_author)} train authors, {len(pairs)} pairs, {n_name_parts} name parts masked")

    masked_cache: dict[str, Message] = {}

    def masked(ms: list[Message]) -> list[Message]:
        out = []
        for m in ms:
            if m.message_id not in masked_cache:
                masked_cache[m.message_id] = m.model_copy(
                    update={"text": mask(m.text), "message_id": m.message_id + ":x21m"}
                )
            out.append(masked_cache[m.message_id])
        return out

    salt = hashlib.sha256(b"x21").hexdigest()
    rows: list[dict[str, Any]] = []
    for p in pairs:
        rows.append(
            {
                "bin": p["bin"],
                "label": p["label"],
                "a": hash_author(p["a"], salt),
                "b": hash_author(p["b"], salt),
                "gap_days": (p["q"][0].timestamp_utc - p["known"][-1].timestamp_utc).total_seconds()
                / 86400,
            }
        )
    train_masked = masked(train)
    for c in COMPARATORS:
        for variant in ("masked", "unmasked"):
            fit = train_masked if variant == "masked" else train
            sc = build_comparator(ComparatorConfig(**c), fit, "asf_mailing_lists", CACHE).scorer
            for n, (p, r) in enumerate(zip(pairs, rows, strict=True)):
                k, q = (
                    (masked(p["known"]), masked(p["q"]))
                    if variant == "masked"
                    else (p["known"], p["q"])
                )
                cs = sc.score(
                    _corpus(k, f"x21/{n}/k/{variant}", "A"), _corpus(q, f"x21/{n}/q/{variant}", "B")
                )
                raw = cs.raw_score
                r[f"{c['id']}_{variant}"] = (
                    None if raw is None else (-raw if "distance" in cs.score_semantics else raw)
                )
                if n % 200 == 0:
                    print(f"{c['id']} {variant}: {n}/{len(pairs)}", flush=True)

    results = summarise(rows)
    h = hashlib.sha256(json.dumps(results, sort_keys=True, default=str).encode()).hexdigest()[:8]
    dest = Path("artifacts/analyses") / f"x21_time_gap-{h}"
    dest.mkdir(parents=True, exist_ok=True)
    write_json(dest / "results.json", results)
    write_json(dest / "rows.json", {"rows": rows})
    print(dest)
    print(json.dumps(results["by_bin"], indent=1))


def _pairset(rows: list[dict[str, Any]], col: str) -> PairSet:
    rs = [r for r in rows if r[col] is not None]
    return PairSet(
        scores=np.array([r[col] for r in rs], dtype=np.float64),
        labels=np.array([r["label"] == 1 for r in rs], dtype=np.bool_),
        author_a=np.array([r["a"] for r in rs]),
        author_b=np.array([r["b"] for r in rs]),
        score_semantics="uncalibrated similarity",
    )


def _auc(rows: list[dict[str, Any]], col: str) -> dict[str, Any]:
    ps = _pairset(rows, col)
    rec = author_grouped_bootstrap(ps, roc_auc, n_resamples=1000, seed=SEED)
    return {"auc": rec.value, "record": rec.model_dump(mode="json")}


def _trend(rows: list[dict[str, Any]], col: str, n: int = 1000) -> dict[str, Any]:
    """AUC(B0) - AUC(B4), resampling known-side authors (shared by both bins) with replacement."""
    first, last = BINS[0][0], BINS[-1][0]
    by: dict[str, dict[str, list[dict[str, Any]]]] = defaultdict(lambda: defaultdict(list))
    for r in rows:
        if r["bin"] in (first, last) and r[col] is not None:
            by[r["a"]][r["bin"]].append(r)
    authors = sorted(by)

    def auc(rs: list[dict[str, Any]]) -> float | None:
        pos = np.array([r[col] for r in rs if r["label"] == 1])
        neg = np.array([r[col] for r in rs if r["label"] == 0])
        if len(pos) < 5 or len(neg) < 5:
            return None
        gt = (pos[:, None] > neg[None, :]).mean() + 0.5 * (pos[:, None] == neg[None, :]).mean()
        return float(gt)

    def diff(sample: list[str]) -> float | None:
        a0 = auc([r for x in sample for r in by[x][first]])
        a4 = auc([r for x in sample for r in by[x][last]])
        return None if a0 is None or a4 is None else a0 - a4

    point = diff(authors)
    rng = np.random.default_rng(SEED)
    vals = [d for _ in range(n) if (d := diff(list(rng.choice(authors, len(authors))))) is not None]
    ci = (
        [float(np.quantile(vals, 0.025)), float(np.quantile(vals, 0.975))]
        if len(vals) >= 0.95 * n
        else None
    )
    return {
        "auc_B0_minus_B4": point,
        "ci95": ci,
        "n_known_authors": len(authors),
        "resamples": len(vals),
    }


def summarise(rows: list[dict[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {"by_bin": {}, "plan": "experiments/notes/X21.md", "seed": SEED}
    b0 = [r for r in rows if r["bin"] == BINS[0][0] and r["E2_masked"] is not None]
    neg0 = np.array([r["E2_masked"] for r in b0 if r["label"] == 0])
    thr = float(np.quantile(neg0, 0.95)) if len(neg0) else None
    out["E2_masked_threshold_fpr5_on_B0"] = thr
    for b, _, _ in BINS:
        rs = [r for r in rows if r["bin"] == b]
        entry: dict[str, Any] = {
            "n_pairs_same": sum(r["label"] for r in rs),
            "n_pairs_diff": sum(1 - r["label"] for r in rs),
            "n_distinct_authors": len({r["a"] for r in rs} | {r["b"] for r in rs}),
            "median_gap_days_same": float(np.median([r["gap_days"] for r in rs if r["label"]]))
            if rs
            else None,
        }
        for col in ("E2_masked", "E2_unmasked", "E1_masked", "E1_unmasked"):
            try:
                entry[col] = _auc(rs, col)
            except Exception as e:  # too few pairs: unavailable, never a guess
                entry[col] = {"auc": None, "status": "unavailable", "why": type(e).__name__}
        if thr is not None:
            pos = [r["E2_masked"] for r in rs if r["label"] == 1 and r["E2_masked"] is not None]
            neg = [r["E2_masked"] for r in rs if r["label"] == 0 and r["E2_masked"] is not None]
            entry["E2_masked_at_B0_threshold"] = {
                "tpr": float(np.mean(np.array(pos) >= thr)) if pos else None,
                "fpr": float(np.mean(np.array(neg) >= thr)) if neg else None,
            }
        out["by_bin"][b] = entry
    out["trend"] = {c: _trend(rows, c) for c in ("E2_masked", "E1_masked")}
    return out


if __name__ == "__main__":
    main()
