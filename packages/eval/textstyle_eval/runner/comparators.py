"""Build fitted comparators (Scorer implementations) for a run.

Fitting uses TRAIN-split messages only (CLAUDE.md rule 2). Every comparator returns a
ComponentScore whose `score_semantics` states what the raw score means.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from textstyle_core.features import StylometricDistance
from textstyle_core.schemas import ComponentScore, Corpus, Message, Scorer, Window
from textstyle_core.scoring import CharNgramTfidf, EmbeddingCosineScorer
from textstyle_core.windows import WindowConfig, build_windows

from .cache import CachingEncoder
from .config import ComparatorConfig


@dataclass
class BuiltComparator:
    config: ComparatorConfig
    scorer: Scorer
    version: str
    revisions: dict[str, str] = field(default_factory=dict)
    caches: list[CachingEncoder] = field(default_factory=list)


def _train_corpora_by_author(train: Sequence[Message], source: str) -> list[Corpus]:
    by_author: dict[str, list[Message]] = defaultdict(list)
    for m in train:
        by_author[m.author_id].append(m)
    return [
        Corpus(corpus_id=f"train/{i}", author_slot="A", messages=tuple(ms), source_dataset=source)
        for i, (_, ms) in enumerate(sorted(by_author.items()))
    ]


def _windower(params: dict[str, Any]) -> Any:
    cfg = WindowConfig(
        target_tokens=int(params.get("window_tokens", 128)),
        min_window_fraction=float(params.get("min_window_fraction", 0.5)),
    )

    def windower(corpus: Corpus) -> Sequence[Window]:
        return build_windows(corpus.messages, corpus_id=corpus.corpus_id, config=cfg).windows

    return windower


class _MockScorer:
    """Test-only: deterministic score from message counts. Never used for real runs."""

    name = "mock"

    def score(self, corpus_a: Corpus, corpus_b: Corpus) -> ComponentScore:
        a = sum(len(m.text) for m in corpus_a.messages)
        b = sum(len(m.text) for m in corpus_b.messages)
        return ComponentScore(
            name="mock",
            version="mock-0",
            raw_score=-abs(a - b) / max(a + b, 1),
            score_semantics="uncalibrated_similarity",
            n_windows=0,
            n_messages=len(corpus_a.messages) + len(corpus_b.messages),
        )


def build_comparator(
    cfg: ComparatorConfig, train: Sequence[Message], source: str, cache_dir: Path
) -> BuiltComparator:
    bad = sum(1 for m in train if m.split != "train")
    if bad:
        raise ValueError(f"{bad} non-train message(s) passed for fitting")
    p = dict(cfg.params)
    if cfg.kind == "char_ngram":
        ng = CharNgramTfidf(
            analyzer=p.get("analyzer", "char"),
            ngram_range=tuple(p.get("ngram_range", (2, 5))),
            min_df=int(p.get("min_df", 1)),
            max_features=p.get("max_features"),
        ).fit(train)
        return BuiltComparator(cfg, ng, ng.version, {"char_ngram_vocab": ng.version})
    if cfg.kind == "stylometry":
        sd = StylometricDistance().fit(_train_corpora_by_author(train, source))
        return BuiltComparator(cfg, sd, sd.version)
    if cfg.kind in ("luar", "star"):
        from textstyle_core.encoders import LuarEncoder, StarEncoder

        inner = LuarEncoder() if cfg.kind == "luar" else StarEncoder()
        enc = CachingEncoder(inner, cache_dir)
        scorer = EmbeddingCosineScorer(enc, _windower(p), pooling=p.get("pooling", "mean"))
        rev = {inner.name: inner.revision}
        return BuiltComparator(cfg, scorer, f"{inner.name}@{inner.revision}", rev, [enc])
    if cfg.kind == "mock":
        return BuiltComparator(cfg, _MockScorer(), "mock-0")
    raise ValueError(f"unknown comparator kind {cfg.kind!r}")
