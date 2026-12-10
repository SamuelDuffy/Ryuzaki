"""Pair sampler that works inside one split at a time (CLAUDE.md rule 1).

Positives: same author, disjoint message sets, same-topic or cross-topic, and
side B prefers conversations side A does not use. Negatives: random,
same-topic (same subreddit/topic) and length-matched different-author pairs.
Pairs store message IDs only; `materialize_pair` builds the shared `Pair`
record (which rejects shared message IDs and cross-split messages).
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, model_validator
from textstyle_core.schemas import Corpus, Message, Pair, PairDifficulty, Split

from textstyle_eval.splits import SPLITS, LeakageError, SplitManifest, canonical_hash

SAMPLER_VERSION = "2"  # 2: + negative_same_conversation (asymmetric fallback is opt-in config)

Stratum = Literal[
    "positive_same_topic",
    "positive_cross_topic",
    "negative_random",
    "negative_same_topic",
    "negative_length_matched",
    "negative_same_conversation",
    "positive_random",
    "positive_control",
    "positive_obfuscation",
    "positive_imitation",
    "negative_control",
    "negative_obfuscation",
    "negative_imitation",
    "positive_backtranslation_de",
    "positive_backtranslation_ja",
    "positive_backtranslation_de_ja",
    "negative_backtranslation_de",
    "negative_backtranslation_ja",
    "negative_backtranslation_de_ja",
]
STRATA: tuple[Stratum, ...] = (
    "positive_same_topic",
    "positive_cross_topic",
    "negative_random",
    "negative_same_topic",
    "negative_length_matched",
    "negative_same_conversation",
)
STRATUM_DIFFICULTY: dict[Stratum, PairDifficulty] = {
    "positive_same_topic": "positive_same_topic",
    "positive_cross_topic": "positive_cross_topic",
    "negative_random": "random",
    "negative_same_topic": "same_topic",
    "negative_length_matched": "length_matched",
    "negative_same_conversation": "same_conversation",
    "positive_random": "positive_random",
    # Adversarial-stylometry strata (rj_adversarial adapter only; known writing vs an
    # elicited essay on an assigned prompt, so positives are cross-topic and negatives are
    # not topic-controlled on side A).
    "positive_control": "positive_cross_topic",
    "positive_obfuscation": "positive_cross_topic",
    "positive_imitation": "positive_cross_topic",
    "negative_control": "random",
    "negative_obfuscation": "random",
    "negative_imitation": "random",
    # Machine back-translations of the control essays (rj_adversarial, X10a).
    "positive_backtranslation_de": "positive_cross_topic",
    "positive_backtranslation_ja": "positive_cross_topic",
    "positive_backtranslation_de_ja": "positive_cross_topic",
    "negative_backtranslation_de": "random",
    "negative_backtranslation_ja": "random",
    "negative_backtranslation_de_ja": "random",
}
# Opt-in strata (not in the default STRATA, so existing pair manifests are unchanged).
# positive_random: for corpora without topic labels (e.g. email).


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class PairSamplerConfig(_Frozen):
    messages_per_side: tuple[int, ...] = Field(default=(10,), min_length=1)
    positives_per_author: int = Field(default=1, ge=0)
    negatives_per_author: int = Field(default=1, ge=0)
    length_tolerance: float = Field(default=0.15, gt=0)
    length_match_attempts: int = Field(default=20, ge=1)
    strata: tuple[Stratum, ...] = STRATA
    questioned_sizes: tuple[int, ...] = Field(default=())
    """Forensic-style asymmetric pairs: for each sampled pair with k messages per side, also
    emit derived pairs whose side B (the questioned text) is a random q-message subset,
    for each q < k. Side A (the known writing) keeps k. Empty = off. Derived pairs use their
    own RNG stream, so the symmetric pairs are unchanged."""
    asymmetric_positive_fallback: bool = False
    """W5 second pass: a positive_random author with fewer than 2k messages but at least k + q
    gets asymmetric same-author pairs drawn directly (k known + q questioned, disjoint, q
    avoiding the known side's conversations) for each q in questioned_sizes. Own RNG stream;
    off = byte-identical to earlier manifests."""


class PairRecord(_Frozen):
    pair_id: str
    split: Split
    messages_per_side: int = Field(ge=1)
    stratum: Stratum
    difficulty: PairDifficulty
    label: Literal[0, 1]
    author_a: str
    author_b: str
    message_ids_a: tuple[str, ...]
    message_ids_b: tuple[str, ...]
    topics_a: tuple[str, ...]
    topics_b: tuple[str, ...]
    questioned_size: int | None = Field(default=None, ge=1)
    """Asymmetric pair: side B (questioned) has this many messages; None = symmetric."""

    @model_validator(mode="after")
    def _check(self) -> PairRecord:
        size_b = self.questioned_size or self.messages_per_side
        if self.questioned_size is not None and self.questioned_size >= self.messages_per_side:
            raise ValueError(f"pair {self.pair_id}: questioned_size must be < messages_per_side")
        for side, n in ((self.message_ids_a, self.messages_per_side), (self.message_ids_b, size_b)):
            if len(side) != n or len(set(side)) != len(side):
                raise ValueError(f"pair {self.pair_id}: side has wrong size or repeated IDs")
        if set(self.message_ids_a) & set(self.message_ids_b):
            raise LeakageError(f"pair {self.pair_id}: sides share message IDs")
        if (self.author_a == self.author_b) != (self.label == 1):
            raise ValueError(f"pair {self.pair_id}: label does not match authors")
        if STRATUM_DIFFICULTY[self.stratum] != self.difficulty:
            raise ValueError(f"pair {self.pair_id}: difficulty does not match stratum")
        return self


class PairManifest(_Frozen):
    dataset_id: str
    sampler_version: str
    seed: int
    split_manifest_hash: str
    config: PairSamplerConfig
    pairs: tuple[PairRecord, ...]
    shortfalls: dict[str, int]
    unit_aware_negatives: bool = False
    """True when the split manifest groups authors into split units (e.g. one person's several
    email addresses): negatives then never pair two authors of the same unit (audit
    2026-12-01). False is left out of the hash, so manifests without units are unchanged."""
    manifest_hash: str

    @model_validator(mode="after")
    def _check(self) -> PairManifest:
        ids = [p.pair_id for p in self.pairs]
        if len(ids) != len(set(ids)):
            raise ValueError("pair manifest has duplicate pair_id values")
        if self.manifest_hash != canonical_hash(self.hash_body()):
            raise ValueError("pair manifest hash does not match its contents")
        return self

    def hash_body(self) -> dict[str, Any]:
        """Canonical body for hashing and saving. Optional fields that are off are omitted, so
        manifests written before they existed keep identical hashes and files."""
        body = self.model_dump(mode="json", exclude={"manifest_hash", "config", "pairs"})
        if not body["unit_aware_negatives"]:
            del body["unit_aware_negatives"]
        body["config"] = _dump_config(self.config)
        body["pairs"] = [_dump_record(r) for r in self.pairs]
        return body

    def pairs_per_split(self) -> dict[Split, int]:
        counts: dict[Split, int] = dict.fromkeys(SPLITS, 0)
        for p in self.pairs:
            counts[p.split] += 1
        return counts

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        body = {**self.hash_body(), "manifest_hash": self.manifest_hash}
        path.write_text(json.dumps(body, indent=1, sort_keys=True) + "\n")

    @classmethod
    def load(cls, path: Path) -> PairManifest:
        return cls.model_validate(json.loads(path.read_text()))


def check_pairs_within_splits(manifest: PairManifest, split_manifest: SplitManifest) -> None:
    a2s = split_manifest.author_to_split()
    units = split_manifest.split_units or {}
    for p in manifest.pairs:
        for author in (p.author_a, p.author_b):
            if a2s.get(author) != p.split:
                raise LeakageError(f"pair {p.pair_id}: author is not in split {p.split}")
        if p.label == 0 and units.get(p.author_a, p.author_a) == units.get(p.author_b, p.author_b):
            raise LeakageError(f"pair {p.pair_id}: negative pairs two authors of one split unit")


def materialize_pair(
    record: PairRecord, messages_by_id: Mapping[str, Message], source_dataset: str
) -> Pair:
    def corpus(slot: Literal["A", "B"], ids: tuple[str, ...]) -> Corpus:
        return Corpus(
            corpus_id=f"{record.pair_id}/{slot}",
            author_slot=slot,
            messages=tuple(messages_by_id[i] for i in ids),
            source_dataset=source_dataset,
        )

    return Pair(
        pair_id=record.pair_id,
        corpus_a=corpus("A", record.message_ids_a),
        corpus_b=corpus("B", record.message_ids_b),
        label=record.label,
        difficulty=record.difficulty,
        split=record.split,
    )


Window = tuple[list[Message], list[Message]]


class _SplitSampler:
    """Draws pairs for one split and one window size."""

    def __init__(
        self,
        messages: Sequence[Message],
        k: int,
        config: PairSamplerConfig,
        rng: np.random.Generator,
        units: Mapping[str, str] | None = None,
    ) -> None:
        self.k = k
        # author -> split unit; negatives never pair two authors of one unit (one person)
        self.units: Mapping[str, str] = units or {}
        self.cfg = config
        self.rng = rng
        self.by_author: dict[str, list[Message]] = defaultdict(list)
        for m in sorted(messages, key=lambda x: x.message_id):
            self.by_author[m.author_id].append(m)
        self.by_author_topic: dict[str, dict[str, list[Message]]] = {}
        for a, msgs in self.by_author.items():
            topics: dict[str, list[Message]] = defaultdict(list)
            for m in msgs:
                if m.topic is not None:
                    topics[m.topic].append(m)
            self.by_author_topic[a] = dict(topics)
        self.authors = sorted(self.by_author)
        # conversation -> author -> messages, for same-conversation negatives.
        self.conv_authors: dict[str, dict[str, list[Message]]] = defaultdict(
            lambda: defaultdict(list)
        )
        for a, msgs in self.by_author.items():
            for m in msgs:
                if m.conversation_id is not None:
                    self.conv_authors[m.conversation_id][a].append(m)

    def _sample(self, pool: Sequence[Message], n: int) -> list[Message]:
        idx = self.rng.choice(len(pool), size=n, replace=False)
        return [pool[i] for i in sorted(idx)]

    def _sample_avoiding(
        self, pool: Sequence[Message], n: int, side_a: list[Message]
    ) -> list[Message]:
        """Pick n from pool, excluding side A, preferring conversations A does not use."""
        used = {m.message_id for m in side_a}
        convs = {m.conversation_id for m in side_a if m.conversation_id is not None}
        cands = [m for m in pool if m.message_id not in used]
        keys = self.rng.random(len(cands))
        order = sorted(
            range(len(cands)),
            key=lambda i: (cands[i].conversation_id in convs, float(keys[i])),
        )
        return sorted((cands[i] for i in order[:n]), key=lambda m: m.message_id)

    def positive_same_topic(self, a: str) -> Window | None:
        topics = sorted(t for t, ms in self.by_author_topic[a].items() if len(ms) >= 2 * self.k)
        if not topics:
            return None
        pool = self.by_author_topic[a][topics[int(self.rng.integers(len(topics)))]]
        side_a = self._sample(pool, self.k)
        return side_a, self._sample_avoiding(pool, self.k, side_a)

    def positive_random(self, a: str) -> Window | None:
        """Two disjoint k-message samples of one author, side B avoiding A's conversations."""
        pool = self.by_author[a]
        if len(pool) < 2 * self.k:
            return None
        side_a = self._sample(pool, self.k)
        return side_a, self._sample_avoiding(pool, self.k, side_a)

    def positive_asymmetric(self, a: str, q: int, rng: np.random.Generator) -> Window | None:
        """k known + q questioned from one author with too few messages for 2k (own RNG)."""
        pool = self.by_author[a]
        if len(pool) < self.k + q:
            return None
        saved, self.rng = self.rng, rng
        try:
            side_a = self._sample(pool, self.k)
            return side_a, self._sample_avoiding(pool, q, side_a)
        finally:
            self.rng = saved

    def positive_cross_topic(self, a: str) -> Window | None:
        topics = self.by_author_topic[a]
        names = sorted(topics)
        if len(names) < 2:
            return None
        for _ in range(5):
            order = [names[i] for i in self.rng.permutation(len(names))]
            pool_a: list[Message] = []
            cut = 0
            while cut < len(order) - 1 and len(pool_a) < self.k:
                pool_a.extend(topics[order[cut]])
                cut += 1
            pool_b = [m for t in order[cut:] for m in topics[t]]
            if len(pool_a) >= self.k and len(pool_b) >= self.k:
                side_a = self._sample(sorted(pool_a, key=lambda m: m.message_id), self.k)
                pool_b.sort(key=lambda m: m.message_id)
                return side_a, self._sample_avoiding(pool_b, self.k, side_a)
        return None

    def _unrelated(self, a: str, b: str) -> bool:
        """b is a different person from a: different author and not in a's split unit."""
        return b != a and self.units.get(a, a) != self.units.get(b, b)

    def _other_authors(self, a: str) -> list[str]:
        others = [
            b for b in self.authors if self._unrelated(a, b) and len(self.by_author[b]) >= self.k
        ]
        return [others[i] for i in self.rng.permutation(len(others))]

    def negative_random(self, a: str) -> tuple[str, Window] | None:
        if len(self.by_author[a]) < self.k:
            return None
        others = self._other_authors(a)
        if not others:
            return None
        b = others[0]
        return b, (self._sample(self.by_author[a], self.k), self._sample(self.by_author[b], self.k))

    def negative_same_topic(self, a: str) -> tuple[str, Window] | None:
        topics = sorted(t for t, ms in self.by_author_topic[a].items() if len(ms) >= self.k)
        for ti in self.rng.permutation(len(topics)):
            t = topics[ti]
            others = [
                b
                for b in self.authors
                if self._unrelated(a, b) and len(self.by_author_topic[b].get(t, ())) >= self.k
            ]
            if others:
                b = others[int(self.rng.integers(len(others)))]
                return b, (
                    self._sample(self.by_author_topic[a][t], self.k),
                    self._sample(self.by_author_topic[b][t], self.k),
                )
        return None

    def negative_length_matched(self, a: str) -> tuple[str, Window] | None:
        if len(self.by_author[a]) < self.k:
            return None
        side_a = self._sample(self.by_author[a], self.k)
        target = sum(len(m.text) for m in side_a)
        for b in self._other_authors(a):
            best: list[Message] | None = None
            best_gap = float("inf")
            for _ in range(self.cfg.length_match_attempts):
                cand = self._sample(self.by_author[b], self.k)
                gap = abs(sum(len(m.text) for m in cand) - target)
                if gap < best_gap:
                    best, best_gap = cand, gap
            if best is not None and best_gap <= self.cfg.length_tolerance * max(target, 1):
                return b, (side_a, best)
        return None

    def negative_same_conversation(self, a: str) -> tuple[str, Window] | None:
        """Both sides drawn ONLY from conversations both authors posted in.

        The strongest topic control (Wegmann et al. 2022, docs/references/wegmann2022.md).
        """
        convs = sorted(c for c, by_a in self.conv_authors.items() if a in by_a)
        cands = sorted({b for c in convs for b in self.conv_authors[c] if self._unrelated(a, b)})
        for i in self.rng.permutation(len(cands)):
            b = cands[i]
            shared = [c for c in convs if b in self.conv_authors[c]]
            pool_a = sorted(
                (m for c in shared for m in self.conv_authors[c][a]), key=lambda m: m.message_id
            )
            pool_b = sorted(
                (m for c in shared for m in self.conv_authors[c][b]), key=lambda m: m.message_id
            )
            if len(pool_a) >= self.k and len(pool_b) >= self.k:
                return b, (self._sample(pool_a, self.k), self._sample(pool_b, self.k))
        return None


def _topics(msgs: Sequence[Message]) -> tuple[str, ...]:
    return tuple(sorted({m.topic for m in msgs if m.topic is not None}))


def _dump_config(config: PairSamplerConfig) -> dict[str, Any]:
    d = config.model_dump(mode="json")
    if not d["questioned_sizes"]:
        del d["questioned_sizes"]  # keep pre-existing manifest hashes byte-identical
    if not d["asymmetric_positive_fallback"]:
        del d["asymmetric_positive_fallback"]  # likewise
    return d


def _dump_record(r: PairRecord) -> dict[str, Any]:
    d = r.model_dump(mode="json")
    if d["questioned_size"] is None:
        del d["questioned_size"]  # keep pre-existing manifest hashes byte-identical
    return d


def _questioned_pairs(
    base: Sequence[PairRecord],
    sizes: Sequence[int],
    by_id: Mapping[str, Message],
    rng_key: list[int],
) -> list[PairRecord]:
    out: list[PairRecord] = []
    for q in sorted(set(sizes)):
        rng = np.random.default_rng([*rng_key, 1_000_003, q])
        for r in base:
            if q >= r.messages_per_side:
                continue
            idx = sorted(rng.choice(len(r.message_ids_b), size=q, replace=False))
            ids_b = tuple(r.message_ids_b[i] for i in idx)
            out.append(  # model_validate (not model_copy) so the validator runs
                PairRecord.model_validate(
                    {
                        **r.model_dump(),
                        "pair_id": f"{r.pair_id}:q{q}",
                        "message_ids_b": ids_b,
                        "topics_b": _topics([by_id[i] for i in ids_b]),
                        "questioned_size": q,
                    }
                )
            )
    return out


def _asymmetric_positives(
    sampler: _SplitSampler,
    config: PairSamplerConfig,
    dataset_id: str,
    split: Split,
    rng_key: list[int],
) -> list[PairRecord]:
    out: list[PairRecord] = []
    k = sampler.k
    for q in sorted(set(config.questioned_sizes)):
        if q >= k:
            continue
        rng = np.random.default_rng([*rng_key, 2_000_003, q])
        n = 0
        for a in sampler.authors:
            if len(sampler.by_author[a]) >= 2 * k:
                continue  # has a symmetric positive; asymmetric pairs are only a fallback
            for _ in range(config.positives_per_author):
                win = sampler.positive_asymmetric(a, q, rng)
                if win is None:
                    continue
                side_a, side_b = win
                out.append(
                    PairRecord(
                        pair_id=f"{dataset_id}:{split}:k{k}:positive_random:asym:q{q}:{n:05d}",
                        split=split,
                        messages_per_side=k,
                        stratum="positive_random",
                        difficulty=STRATUM_DIFFICULTY["positive_random"],
                        label=1,
                        author_a=a,
                        author_b=a,
                        message_ids_a=tuple(m.message_id for m in side_a),
                        message_ids_b=tuple(m.message_id for m in side_b),
                        topics_a=_topics(side_a),
                        topics_b=_topics(side_b),
                        questioned_size=q,
                    )
                )
                n += 1
    return out


def _draw(sampler: _SplitSampler, stratum: Stratum, a: str) -> tuple[str, Window] | None:
    """One pair for author `a` in a stratum: (author_b, (side_a, side_b)), or None when the
    split can't supply one. Unlisted positive strata draw cross-topic; unlisted negative
    strata draw length-matched."""
    if stratum.startswith("positive_"):
        positive = {
            "positive_same_topic": sampler.positive_same_topic,
            "positive_random": sampler.positive_random,
        }.get(stratum, sampler.positive_cross_topic)
        win = positive(a)
        return (a, win) if win is not None else None
    negative = {
        "negative_random": sampler.negative_random,
        "negative_same_topic": sampler.negative_same_topic,
        "negative_same_conversation": sampler.negative_same_conversation,
    }.get(stratum, sampler.negative_length_matched)
    return negative(a)


def _stratum_records(
    sampler: _SplitSampler,
    stratum: Stratum,
    config: PairSamplerConfig,
    where: tuple[str, Split, int],
) -> tuple[list[PairRecord], int]:
    """Every author's pairs in one stratum, in author order -> (records, number missing).
    `where`: (dataset id, split, messages per side)."""
    dataset_id, split, k = where
    positive = stratum.startswith("positive_")
    reps = config.positives_per_author if positive else config.negatives_per_author
    records: list[PairRecord] = []
    n_missing = 0
    for a in sampler.authors:
        for _ in range(reps):
            got = _draw(sampler, stratum, a)
            if got is None:
                n_missing += 1
                continue
            b, (side_a, side_b) = got
            records.append(
                PairRecord(
                    pair_id=f"{dataset_id}:{split}:k{k}:{stratum}:{len(records):05d}",
                    split=split,
                    messages_per_side=k,
                    stratum=stratum,
                    difficulty=STRATUM_DIFFICULTY[stratum],
                    label=1 if positive else 0,
                    author_a=a,
                    author_b=b,
                    message_ids_a=tuple(m.message_id for m in side_a),
                    message_ids_b=tuple(m.message_id for m in side_b),
                    topics_a=_topics(side_a),
                    topics_b=_topics(side_b),
                )
            )
    return records, n_missing


def sample_pairs(
    messages: Sequence[Message],
    split_manifest: SplitManifest,
    config: PairSamplerConfig,
    seed: int,
) -> PairManifest:
    """Sample pairs within each split. `messages` must carry their split."""
    a2s = split_manifest.author_to_split()
    per_split: dict[Split, list[Message]] = defaultdict(list)
    for m in messages:
        if m.split is None or a2s.get(m.author_id) != m.split:
            raise LeakageError(f"message {m.message_id!r} split disagrees with the split manifest")
        per_split[m.split].append(m)

    records: list[PairRecord] = []
    shortfalls: dict[str, int] = {}
    by_id = {m.message_id: m for m in messages}
    for si, split in enumerate(SPLITS):
        for k in config.messages_per_side:
            rng = np.random.default_rng([seed, si, k])
            sampler = _SplitSampler(
                per_split.get(split, []), k, config, rng, split_manifest.split_units
            )
            for stratum in config.strata:
                made, n_missing = _stratum_records(
                    sampler, stratum, config, (split_manifest.dataset_id, split, k)
                )
                records += made
                if n_missing:
                    shortfalls[f"{split}:k{k}:{stratum}"] = n_missing
                if config.asymmetric_positive_fallback and stratum == "positive_random":
                    records.extend(
                        _asymmetric_positives(
                            sampler, config, split_manifest.dataset_id, split, [seed, si, k]
                        )
                    )
            symmetric = [
                r
                for r in records
                if r.split == split and r.messages_per_side == k and r.questioned_size is None
            ]
            records.extend(
                _questioned_pairs(symmetric, config.questioned_sizes, by_id, [seed, si, k])
            )

    body: dict[str, Any] = {
        "dataset_id": split_manifest.dataset_id,
        "sampler_version": SAMPLER_VERSION,
        "seed": seed,
        "split_manifest_hash": split_manifest.manifest_hash,
        "config": _dump_config(config),
        "pairs": [_dump_record(r) for r in records],
        "shortfalls": shortfalls,
    }
    if split_manifest.split_units:
        body["unit_aware_negatives"] = True
    manifest = PairManifest.model_validate({**body, "manifest_hash": canonical_hash(body)})
    check_pairs_within_splits(manifest, split_manifest)
    return manifest
