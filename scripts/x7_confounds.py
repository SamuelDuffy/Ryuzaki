"""X7 confound checks on MAC val pairs: length, markup, residual signatures, topic overlap,
tool-assisted edits, per pair stratum and register. Aggregates only (no text, no IDs).

    uv run python scripts/x7_confounds.py \
        packages/eval/textstyle_eval/datasets/configs/mac_en_local23.yaml \
        --pairs data/derived/million_authors_corpus/seed-13/pair_manifest.json

Reads the raw shards through the adapter's own cleaning (no audit needed: pairs carry
message IDs). Writes confounds-<hash8>.json (aggregates) and pairflags-<hash8>.json (per
pair_id: sides share a page title, word Jaccard) to artifacts/analyses/x7_persona_shift/.
"""

from __future__ import annotations

import argparse
import bz2
import json
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

import numpy as np
import yaml
from textstyle_eval.datasets.million_authors import (
    MillionAuthorsAdapter,
    _conversation,
    _text,
    clean_text,
)

_WORD = re.compile(r"[a-z]{4,}")
_TOOL = re.compile(r"\b(AWB|AutoWikiBrowser|Twinkle|TW|Huggle|STiki|rollback|reFill)\b", re.I)
_MARKUP = {
    "heading": re.compile(r"^=+.*=+\s*$", re.M),
    "bullet": re.compile(r"^[*#]", re.M),
    "table_or_template": re.compile(r"^[|!{]|\{\{|\}\}", re.M),
}
_RESIDUAL_SIG = re.compile(r"\(UTC\)|\(talk\b", re.I)


def _load(cfg_path: Path, ids: set[str]) -> dict[str, dict[str, Any]]:
    cfg = yaml.safe_load(cfg_path.read_text())
    ad = MillionAuthorsAdapter(Path(cfg["source"]), shard_list=cfg.get("shard_list"))
    out: dict[str, dict[str, Any]] = {}
    for shard in ad.shards():
        with bz2.open(shard, "rt", encoding="utf-8") as fh:
            for line in fh:
                rec = json.loads(line)
                mid = f"wp:{rec.get('id')}"
                if mid not in ids:
                    continue
                user, page = rec.get("user") or {}, rec.get("page") or {}
                text = clean_text(_text(rec.get("new_text")), str(user.get("text", "")))
                title_words = set(_WORD.findall(str(page.get("title", "")).lower()))
                out[mid] = {
                    "chars": len(text),
                    "tokens": len(text.split()),
                    "words": set(_WORD.findall(text.lower())),
                    "title_in_text": bool(title_words)
                    and bool(title_words & set(_WORD.findall(text.lower()))),
                    "conv": _conversation(page, page.get("namespace")),
                    "tool": bool(_TOOL.search(str(rec.get("comment", "")))),
                    "residual_sig": bool(_RESIDUAL_SIG.search(text)),
                    **{k: bool(rx.search(text)) for k, rx in _MARKUP.items()},
                }
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("config", type=Path)
    ap.add_argument("--pairs", type=Path, required=True)
    ap.add_argument("--split", default="val")
    ap.add_argument("--out", type=Path, default=Path("artifacts/analyses/x7_persona_shift"))
    args = ap.parse_args()
    pm = json.loads(args.pairs.read_text())
    pairs = [
        p for p in pm["pairs"] if p["split"] == args.split and p.get("questioned_size") is None
    ]
    ids = {i for p in pairs for i in (*p["message_ids_a"], *p["message_ids_b"])}
    msgs = _load(args.config, ids)
    if len(msgs) != len(ids):
        raise ValueError(f"{len(ids) - len(msgs)} pair message(s) not found in shards")

    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    side_stats: dict[str, list[dict[str, Any]]] = defaultdict(list)
    pair_flags: dict[str, dict[str, Any]] = {}
    for p in pairs:
        reg = "+".join(p["topics_a"]) + "|" + "+".join(p["topics_b"])
        g = f"k={p['messages_per_side']}|{p['stratum']}|{reg}"
        a = [msgs[i] for i in p["message_ids_a"]]
        b = [msgs[i] for i in p["message_ids_b"]]
        wa = set().union(*(m["words"] for m in a))
        wb = set().union(*(m["words"] for m in b))
        pair_flags[p["pair_id"]] = {
            "shared_page": bool({m["conv"] for m in a} & {m["conv"] for m in b}),
            "word_jaccard": len(wa & wb) / max(len(wa | wb), 1),
        }
        groups[g].append(
            {
                "word_jaccard": len(wa & wb) / max(len(wa | wb), 1),
                "shared_page": bool({m["conv"] for m in a} & {m["conv"] for m in b}),
                "log_char_ratio": abs(
                    np.log(max(sum(m["chars"] for m in a), 1) / max(sum(m["chars"] for m in b), 1))
                ),
            }
        )
        for topic, side in ((p["topics_a"], a), (p["topics_b"], b)):
            side_stats["+".join(topic)].extend(side)

    def mean(xs: list[float]) -> float:
        return float(np.mean(xs)) if xs else float("nan")

    out_pairs = {
        g: {
            "n_pairs": len(rows),
            "mean_word_jaccard": mean([r["word_jaccard"] for r in rows]),
            "frac_sides_share_page": mean([float(r["shared_page"]) for r in rows]),
            "mean_abs_log_char_ratio": mean([r["log_char_ratio"] for r in rows]),
        }
        for g, rows in sorted(groups.items())
    }
    flags = ["title_in_text", "tool", "residual_sig", *_MARKUP]
    out_msgs = {
        reg: {
            "n_message_slots": len(ms),
            "median_chars": float(np.median([m["chars"] for m in ms])),
            "median_tokens": float(np.median([m["tokens"] for m in ms])),
            **{f"frac_{f}": mean([float(m[f]) for m in ms]) for f in flags},
        }
        for reg, ms in sorted(side_stats.items())
    }
    res = {
        "analysis": "x7_confounds",
        "split": args.split,
        "pair_manifest_hash": pm["manifest_hash"],
        "pairs": out_pairs,
        "message_slots_by_register": out_msgs,
        "notes": "word_jaccard over lowercase alphabetic words of >=4 letters; message slots "
        "count a message once per pair side it appears in",
    }
    args.out.mkdir(parents=True, exist_ok=True)
    path = args.out / f"confounds-{pm['manifest_hash'][:8]}.json"
    path.write_text(json.dumps(res, indent=1, sort_keys=True) + "\n")
    flags_path = args.out / f"pairflags-{pm['manifest_hash'][:8]}.json"
    flags_path.write_text(json.dumps(pair_flags, indent=0, sort_keys=True) + "\n")
    print(path, flags_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
