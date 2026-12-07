"""Build harder author-fold pairs using only existing audited collection caches."""

import gzip
import hashlib
import json
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd
import yaml
from textstyle_core.encoders import LuarEncoder
from textstyle_eval.datasets.audit import AuditConfig, exact_dup_eligible, text_fingerprint

from experiments.x23.analyze import ROOT, cosine, distribution_features, half, key
from experiments.x23.cohort_metadata import CONFIG
from experiments.x23.diagnose import FEATURES

SOURCES = {
    "sms": Path("packages/eval/textstyle_eval/datasets/configs/nus_sms.yaml"),
    "irc": Path("packages/eval/textstyle_eval/datasets/configs/ubuntu_irc.yaml"),
    "forum": CONFIG,
}


def forum_topics(ids: set[str]) -> dict[str, str]:
    cfg = yaml.safe_load(CONFIG.read_text())
    topics = {}
    for subreddit in cfg["subreddits"]:
        path = Path(cfg["source"]) / f"subreddit-{subreddit}" / "utterances.jsonl"
        with path.open(encoding="utf-8") as stream:
            for line in stream:
                if not line.strip():
                    continue
                message_id = str(json.loads(line).get("id", ""))
                if message_id in ids:
                    assert topics.setdefault(message_id, subreddit) == subreddit
    assert topics.keys() == ids, "Missing source topics for forum development messages"
    return topics


def cached_id(encoder: str, texts: list[str]) -> str:
    digest = hashlib.sha256(encoder.encode())
    for text in texts:
        digest.update(b"\x1e")
        digest.update(text.encode())
    return digest.hexdigest()


def source_parent(pair: dict, positives_by_id: dict) -> dict:
    if len(pair["ids_a"]) == len(pair["ids_b"]):
        return pair
    parent = positives_by_id[pair["pair_id"].rsplit(":q", 1)[0]]
    assert pair["author_b"] == parent["author_b"]
    assert pair["ids_a"] == parent["ids_a"]
    assert len(parent["ids_b"]) == len(parent["ids_a"])
    assert set(pair["ids_b"]) <= set(parent["ids_b"])
    return parent


def recombine(genre: str, data: dict, fold, *, max_negatives: int = 10) -> list[dict]:
    cfg = yaml.safe_load(SOURCES[genre].read_text())
    audit = AuditConfig(**cfg["audit"])
    texts = data["messages"]
    positives = [p for p in data["pairs"] if p["label"] == 1 and half(genre, p["author_a"]) == 0]
    topics = (
        forum_topics({mid for p in positives for side in ("a", "b") for mid in p[f"ids_{side}"]})
        if genre == "forum"
        else {}
    )
    by_id = {pair["pair_id"]: pair for pair in positives}
    groups = defaultdict(list)
    for pair in positives:
        groups[
            (fold(f"{genre}/{pair['author_a']}"), len(pair["ids_a"]), len(pair["ids_b"]))
        ].append(pair)
    eligible_fp = {
        mid: text_fingerprint(text)
        for mid, text in texts.items()
        if exact_dup_eligible(text, audit)
    }
    seen = set()
    generated = []
    for group, population in sorted(groups.items()):
        population.sort(key=lambda p: p["pair_id"])
        anchors = {tuple(p["ids_a"]): p for p in population}
        for ids_a, anchor in anchors.items():
            target = sum(len(texts[mid]) for mid in ids_a)
            a_topics = {topics[mid] for mid in ids_a} if topics else set()
            a_fps = {eligible_fp[mid] for mid in ids_a if mid in eligible_fp}
            used_authors = set()
            ranked = sorted(
                population,
                key=lambda partner: key(f"X25b-v1/{anchor['pair_id']}/{partner['pair_id']}"),
            )
            for partner in ranked:
                author_a, author_b = anchor["author_a"], partner["author_b"]
                unit_a = anchor.get("unit_a") or author_a
                unit_b = partner.get("unit_b") or author_b
                if author_a == author_b or unit_a == unit_b or unit_b in used_authors:
                    continue
                ids_b = tuple(partner["ids_b"])
                signature = tuple(sorted((tuple(sorted(ids_a)), tuple(sorted(ids_b)))))
                if signature in seen or set(ids_a) & set(ids_b):
                    continue
                if a_fps & {eligible_fp[mid] for mid in ids_b if mid in eligible_fp}:
                    continue
                if topics:
                    if len(a_topics) != 1 or {topics[mid] for mid in ids_b} != a_topics:
                        continue
                    stratum = "negative_same_topic"
                else:
                    parent = source_parent(partner, by_id)
                    b_length = sum(len(texts[mid]) for mid in parent["ids_b"])
                    allowed = cfg["pairs"].get("length_tolerance", 0.15)
                    if abs(target - b_length) > max(1, target) * allowed:
                        continue
                    stratum = "negative_length_matched"
                assert fold(f"{genre}/{author_a}") == fold(f"{genre}/{author_b}") == group[0]
                seen.add(signature)
                used_authors.add(unit_b)
                generated.append(
                    {
                        "pair_id": f"x25b:{genre}:{key(str(signature))[:24]}",
                        "author_a": author_a,
                        "author_b": author_b,
                        "label": 0,
                        "stratum": stratum,
                        "ids_a": ids_a,
                        "ids_b": ids_b,
                        "anchor_id": anchor["pair_id"],
                        "partner_id": partner["pair_id"],
                    }
                )
                if len(used_authors) == max_negatives:
                    break
    return generated


def score_extra(genre: str, data: dict, pairs: list[dict], luar, encoder_id: str):
    features, rows = [], []
    texts = data["messages"]
    collections = {}
    with (
        np.load(ROOT / f"{genre}-style-b7df5f0b-128.npz") as style,
        np.load(ROOT / f"{genre}-modern-171ec8a0-512.npz") as modern,
        np.load(ROOT / f"{genre}-multi-b0147bbf-128.npz") as multi,
    ):
        for ids in {p[f"ids_{side}"] for p in pairs for side in ("a", "b")}:
            messages = [texts[mid] for mid in ids]
            msg_keys = [key(message) for message in messages]
            collections[ids] = (
                np.stack([style[cache_key] for cache_key in msg_keys]),
                modern[key("\n\n\n".join(messages))],
                np.stack([multi[cache_key] for cache_key in msg_keys]),
                luar[cached_id(encoder_id, messages)],
            )
    for pair in pairs:
        (a, ma, xa, la), (b, mb, xb, lb) = (collections[pair[f"ids_{side}"]] for side in ("a", "b"))
        first = distribution_features(a, b)
        baseline = cosine(la, lb)
        modern_score = cosine(ma, mb)
        features.append(
            [
                *first,
                baseline,
                baseline * first[0],
                modern_score,
                baseline * modern_score,
                *distribution_features(xa, xb),
            ]
        )
        rows.append(
            {
                "genre": genre,
                "pair_id": pair["pair_id"],
                "author_a": f"{genre}/{pair['author_a']}",
                "author_b": f"{genre}/{pair['author_b']}",
                "label": 0,
                "half": "development",
                "known": len(a),
                "questioned": len(b),
                "stratum": pair["stratum"],
                "luar": baseline,
            }
        )
    return rows, features


def expanded_features(fold):
    encoder = LuarEncoder()
    encoder_id = f"{encoder.name}@{encoder.revision}"
    cache_file = Path("data/cache/embeddings") / f"{key(encoder_id)[:16]}.npz"
    rows, features, generated = [], [], {}
    with np.load(cache_file) as luar:
        for genre in SOURCES:
            with gzip.open(ROOT / f"{genre}.json.gz", "rt") as stream:
                data = json.load(stream)
            generated[genre] = recombine(genre, data, fold)
            if not generated[genre]:
                print("No matching negatives", genre, flush=True)
                continue
            extra_rows, extra_features = score_extra(
                genre, data, generated[genre], luar, encoder_id
            )
            rows.extend(extra_rows)
            features.extend(extra_features)
            print("Regenerated negatives", genre, len(extra_rows), flush=True)
    values = pd.DataFrame(features, columns=FEATURES["full"][:-1])
    return pd.DataFrame(rows), values, generated
