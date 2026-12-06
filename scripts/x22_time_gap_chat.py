"""X22: the X21 time-gap experiment on chat (#ubuntu IRC) and SMS (NUS). Plan:
experiments/notes/X22.md. Usage: uv run python -u scripts/x22_time_gap_chat.py irc|sms

Reuses X21's pair building, scoring and summary unchanged; only the data, masking and the
"too few authors" bin rule differ. Writes hashed authors, gaps and scores only (no text).
"""

from __future__ import annotations

import hashlib
import json
import random
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

import x21_time_gap as x
from textstyle_core.schemas import Message
from textstyle_eval.artifacts.io import write_json
from textstyle_eval.runner.comparators import build_comparator
from textstyle_eval.runner.config import ComparatorConfig
from textstyle_eval.runner.run import _build_dataset, hash_author

CONFIGS = Path("packages/eval/textstyle_eval/datasets/configs")
DATASETS: dict[str, dict[str, Any]] = {
    "irc": {"config": CONFIGS / "ubuntu_irc_big.yaml", "split": "train", "name": "ubuntu_irc"},
    "sms": {"config": CONFIGS / "nus_sms.yaml", "split": "val", "name": "nus_sms_corpus"},
}
MIN_AUTHORS = 30  # a bin is scored only if at least this many authors have a same-author pair
FIT_CAP = 200  # E1 is fitted on at most this many messages per IRC train nick (seeded sample)

_SUBS = [
    (re.compile(r"\b[\w.+-]+@[\w-]+(\.[\w-]+)+\b"), "[EMAIL]"),
    (re.compile(r"(https?://|www\.)\S+", re.IGNORECASE), "[URL]"),
]
_DIGITS = (re.compile(r"\d{6,}"), "[NUMBER]")


def make_mask(kind: str) -> Any:
    subs = _SUBS + ([_DIGITS] if kind == "sms" else [])

    def mask(text: str) -> str:
        for rx, rep in subs:
            text = rx.sub(rep, text)
        return text

    return mask


def _by_author(msgs: list[Message]) -> dict[str, list[Message]]:
    by: dict[str, list[Message]] = defaultdict(list)
    for m in msgs:
        by[m.author_id].append(m)
    for a in by:
        by[a].sort(key=lambda m: (m.timestamp_utc, m.message_id))
    return by


def _irc_fit_sample() -> list[Message]:
    _, built = _build_dataset(DATASETS["irc"]["config"], Path("."))
    by = _by_author([m for m in built.messages if m.split == "train"])
    return [m for a in sorted(by) for m in _cap(by[a])]


def main(kind: str) -> None:
    ds = DATASETS[kind]
    _, built = _build_dataset(ds["config"], Path("."))
    scored = [m for m in built.messages if m.split == ds["split"] and m.timestamp_utc is not None]
    by_author = _by_author(scored)
    unit = getattr(built.split_manifest, "split_units", None) or {}
    project = {a: kind for a in by_author}  # no topic label: any other author of the split
    pairs = x.build_pairs(by_author, project, unit)

    # Bins below MIN_AUTHORS are reported as too few, not scored.
    same_authors: dict[str, set[str]] = defaultdict(set)
    for p in pairs:
        if p["label"] == 1:
            same_authors[p["bin"]].add(p["a"])
    kept = [b for b in x.BINS if len(same_authors[b[0]]) >= MIN_AUTHORS]
    too_few = {b[0]: len(same_authors[b[0]]) for b in x.BINS if b not in kept}
    if len(kept) < 2:
        print(f"{kind}: fewer than 2 bins with >= {MIN_AUTHORS} authors: {too_few}; not scored")
        return
    x.BINS = kept
    keep = {b[0] for b in kept}
    pairs = [p for p in pairs if p["bin"] in keep]
    print(f"{kind}: {len(by_author)} {ds['split']} authors, {len(pairs)} pairs; too few: {too_few}")

    mask = make_mask(kind)
    cache: dict[str, Message] = {}

    def masked(ms: list[Message]) -> list[Message]:
        out = []
        for m in ms:
            if m.message_id not in cache:
                cache[m.message_id] = m.model_copy(
                    update={"text": mask(m.text), "message_id": m.message_id + ":x22m"}
                )
            out.append(cache[m.message_id])
        return out

    # E1 is fitted on IRC train (capped); for IRC those are the scored nicks, as X21 did with ASF.
    if kind == "irc":
        fit_raw = [m for a in sorted(by_author) for m in _cap(by_author[a])]
    else:
        fit_raw = _irc_fit_sample()
    salt = hashlib.sha256(b"x22" + kind.encode()).hexdigest()
    rows: list[dict[str, Any]] = [
        {
            "bin": p["bin"],
            "label": p["label"],
            "a": hash_author(p["a"], salt),
            "b": hash_author(p["b"], salt),
            "gap_days": (p["q"][0].timestamp_utc - p["known"][-1].timestamp_utc).total_seconds()
            / 86400,
        }
        for p in pairs
    ]
    for c in x.COMPARATORS:
        for variant in ("masked", "unmasked"):
            fit = masked(fit_raw) if variant == "masked" else fit_raw
            sc = build_comparator(ComparatorConfig(**c), fit, ds["name"], x.CACHE).scorer
            for n, (p, r) in enumerate(zip(pairs, rows, strict=True)):
                k, q = (
                    (masked(p["known"]), masked(p["q"]))
                    if variant == "masked"
                    else (p["known"], p["q"])
                )
                cs = sc.score(
                    x._corpus(k, f"x22/{kind}/{n}/k/{variant}", "A"),
                    x._corpus(q, f"x22/{kind}/{n}/q/{variant}", "B"),
                )
                raw = cs.raw_score
                r[f"{c['id']}_{variant}"] = (
                    None if raw is None else (-raw if "distance" in cs.score_semantics else raw)
                )
                if n % 200 == 0:
                    print(f"{c['id']} {variant}: {n}/{len(pairs)}", flush=True)

    results = x.summarise(rows)
    results.update(
        {
            "plan": "experiments/notes/X22.md",
            "dataset": ds["name"],
            "split": ds["split"],
            "bins_too_few_authors": too_few,
            "min_authors_per_bin": MIN_AUTHORS,
            "trend_last_bin": kept[-1][0],
            "e1_fit": f"ubuntu_irc train, <= {FIT_CAP} msgs per nick",
        }
    )
    h = hashlib.sha256(json.dumps(results, sort_keys=True, default=str).encode()).hexdigest()[:8]
    dest = Path("artifacts/analyses") / f"x22_time_gap_{kind}-{h}"
    dest.mkdir(parents=True, exist_ok=True)
    write_json(dest / "results.json", results)
    write_json(dest / "rows.json", {"rows": rows})
    print(dest)
    print(json.dumps(results["by_bin"], indent=1))


def _cap(ms: list[Message]) -> list[Message]:
    if len(ms) <= FIT_CAP:
        return ms
    return random.Random(f"{x.SEED}/{ms[0].author_id}").sample(ms, FIT_CAP)


if __name__ == "__main__":
    main(sys.argv[1])
