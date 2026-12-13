"""Forum re-check, no scores: check that the thread-ID fix moves no author, and count the
rebuilt pairs and the fresh test pool (experiments/notes/forum-recheck-plan.md, sections 2-5).

    uv run python scripts/forum_recheck_splits.py splits
    uv run python scripts/forum_recheck_splits.py fresh

`splits` builds convokit_subreddit_q.yaml (legacy) and convokit_subreddit_q_thread.yaml in
memory. It fails unless every split holds the same authors and the legacy build still gives
pair manifest 728df6a3... `fresh` builds the fresh 2016 test config and applies the plan's stop
rule (at least 100 eligible authors). Both write counts and hashes only (no text, no author
names) to artifacts/analyses/<name>-<hash8>/.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any

import yaml
from textstyle_eval.artifacts.io import write_checksums, write_json
from textstyle_eval.datasets.build import make_adapter

CONFIGS = Path("packages/eval/textstyle_eval/datasets/configs")
LEGACY = CONFIGS / "convokit_subreddit_q.yaml"
THREAD = CONFIGS / "convokit_subreddit_q_thread.yaml"
FRESH = CONFIGS / "convokit_subreddit_fresh2016.yaml"
LEGACY_PAIR_MANIFEST = "728df6a3"
MIN_FRESH_AUTHORS = 100


def _build(path: Path) -> tuple[Any, Any]:
    cfg = yaml.safe_load(path.read_text())
    ad = make_adapter(cfg, Path.cwd())
    ad.build_corpora(cfg, int(cfg["seed"]))
    return ad, ad.build_result


def _counts(ad: Any, built: Any) -> dict[str, Any]:
    pm, sm = built.pair_manifest, built.split_manifest
    strata: Counter[str] = Counter()
    for r in pm.pairs:
        q = r.questioned_size or r.messages_per_side
        strata[f"{r.split}:k{r.messages_per_side}:q{q}:{r.stratum}"] += 1
    return {
        "config_dataset_version": ad.dataset_version,
        "thread_ids": getattr(ad, "thread_ids", None),
        "split_manifest_hash": sm.manifest_hash,
        "pair_manifest_hash": pm.manifest_hash,
        "authors_per_split": {s: len(a) for s, a in sm.authors.items()},
        "messages": len(built.messages),
        "messages_with_thread_id": sum(m.conversation_id is not None for m in built.messages),
        "pairs_per_stratum": dict(sorted(strata.items())),
        "shortfalls": dict(sorted(pm.shortfalls.items())),
        "read_warnings": list(ad._read_warnings),
    }


def _write(name: str, report: dict[str, Any]) -> Path:
    h = hashlib.sha256(json.dumps(report, sort_keys=True).encode()).hexdigest()[:8]
    out = Path("artifacts/analyses") / f"{name}-{h}"
    out.mkdir(parents=True, exist_ok=True)
    write_json(out / "report.json", report)
    write_checksums(out)
    return out


def splits() -> int:
    la, lb = _build(LEGACY)
    ta, tb = _build(THREAD)
    same = {
        s: sorted(lb.split_manifest.authors.get(s, ()))
        == sorted(tb.split_manifest.authors.get(s, ()))
        for s in ("train", "val", "test")
    }
    report = {
        "analysis": "forum_recheck_splits",
        "plan": "experiments/notes/forum-recheck-plan.md",
        "scores": "none (no pair is encoded or scored here)",
        "legacy": _counts(la, lb),
        "thread": _counts(ta, tb),
        "author_sets_identical_per_split": same,
        "legacy_pair_manifest_reproduced": lb.pair_manifest.manifest_hash.startswith(
            LEGACY_PAIR_MANIFEST
        ),
    }
    report["passes"] = all(same.values()) and report["legacy_pair_manifest_reproduced"]
    out = _write("forum_recheck_splits", report)
    print(out, "passes" if report["passes"] else "FAILS")
    return 0 if report["passes"] else 1


def fresh() -> int:
    ad, built = _build(FRESH)
    report = {
        "analysis": "forum_recheck_fresh_pool",
        "plan": "experiments/notes/forum-recheck-plan.md",
        "scores": "none (no pair is encoded or scored here)",
        "fresh": _counts(ad, built),
        "n_excluded_accounts_on_list": len(ad.excluded_speakers()),
        "audit": {
            "eligible_authors": len(built.audit.eligible_authors),
            "low_text_authors": len(built.audit.low_text_authors),
        },
        "min_authors_stop_rule": MIN_FRESH_AUTHORS,
    }
    report["passes"] = len(built.audit.eligible_authors) >= MIN_FRESH_AUTHORS
    out = _write("forum_recheck_fresh_pool", report)
    print(out, "passes" if report["passes"] else "FAILS (stop rule)")
    return 0 if report["passes"] else 1


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("what", choices=["splits", "fresh"])
    return splits() if ap.parse_args().what == "splits" else fresh()


if __name__ == "__main__":
    raise SystemExit(main())
