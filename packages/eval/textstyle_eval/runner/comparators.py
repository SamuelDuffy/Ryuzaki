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

import numpy as np
import numpy.typing as npt
from textstyle_core.encoders.pooling import cosine, pool
from textstyle_core.features import StylometricDistance
from textstyle_core.schemas import ComponentScore, Corpus, Encoder, Message, Scorer, Window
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


def _train_corpora_by_author_topic(
    train: Sequence[Message], source: str, min_messages: int
) -> tuple[list[Corpus], list[str]]:
    """One corpus per (train author, topic) with at least `min_messages`, and its topic (X24)."""
    by_key: dict[tuple[str, str], list[Message]] = defaultdict(list)
    for m in train:
        if m.topic is not None:
            by_key[(m.author_id, m.topic)].append(m)
    corpora: list[Corpus] = []
    groups: list[str] = []
    for i, ((_, topic), ms) in enumerate(sorted(by_key.items())):
        if len(ms) >= min_messages:
            corpora.append(
                Corpus(
                    corpus_id=f"train/{i}",
                    author_slot="A",
                    messages=tuple(ms),
                    source_dataset=source,
                )
            )
            groups.append(topic)
    return corpora, groups


def _windower(params: dict[str, Any]) -> Any:
    cfg = WindowConfig(
        target_tokens=int(params.get("window_tokens", 128)),
        min_window_fraction=float(params.get("min_window_fraction", 0.5)),
    )

    def windower(corpus: Corpus) -> Sequence[Window]:
        return build_windows(corpus.messages, corpus_id=corpus.corpus_id, config=cfg).windows

    return windower


class SNormScorer:
    """Cohort-normalized (S-norm / adaptive S-norm) cosine on pooled embeddings.

    score = 0.5 * ((s - mu_A) / sd_A + (s - mu_B) / sd_B), where s = cos(A, B) and mu/sd
    are the mean/std of each side's cosine to the cohort (optionally only its top-k most
    similar cohort members: adaptive S-norm). The cohort is one corpus per TRAIN-split
    author of the fit dataset (rule 2), so cohort members never overlap evaluated authors.
    The output is a z-like uncalibrated similarity, not a probability.
    """

    def __init__(
        self, inner: EmbeddingCosineScorer, cohort: Sequence[Corpus], top_k: int | None
    ) -> None:
        if len(cohort) < 5:
            raise ValueError(f"S-norm needs at least 5 cohort authors, got {len(cohort)}")
        self.inner = inner
        self.top_k = top_k
        self.name = f"snorm_{inner.name}" + (f"_top{top_k}" if top_k else "")
        vecs = []
        for c in cohort:
            e = inner._embed(c)
            if e.shape[0]:
                v = pool(e, inner.pooling)
                vecs.append(v / max(float(np.linalg.norm(v)), 1e-12))
        if len(vecs) < 5:
            raise ValueError("fewer than 5 cohort authors produced embeddings")
        self.cohort = np.stack(vecs).astype(np.float32)

    def _stats(self, v: npt.NDArray[np.float32]) -> tuple[float, float]:
        sims = self.cohort @ (v / max(float(np.linalg.norm(v)), 1e-12))
        if self.top_k:
            sims = np.sort(sims)[-self.top_k :]
        return float(sims.mean()), max(float(sims.std()), 1e-6)

    def score(self, corpus_a: Corpus, corpus_b: Corpus) -> ComponentScore:
        ea, eb = self.inner._embed(corpus_a), self.inner._embed(corpus_b)
        raw = None
        if ea.shape[0] and eb.shape[0]:
            va, vb = pool(ea, self.inner.pooling), pool(eb, self.inner.pooling)
            s = cosine(va, vb)
            if s is not None:
                (ma, sa), (mb, sb) = self._stats(va), self._stats(vb)
                raw = 0.5 * ((s - ma) / sa + (s - mb) / sb)
        return ComponentScore(
            name=self.name,
            version=self.inner.encoder.revision,
            raw_score=raw,
            score_semantics="uncalibrated_similarity",
            n_windows=int(ea.shape[0] + eb.shape[0]),
        )


def _cohort(train: Sequence[Message], source: str, per_author: int, seed: int) -> list[Corpus]:
    rng = np.random.default_rng(seed)
    out = []
    for c in _train_corpora_by_author(train, source):
        msgs = list(c.messages)
        if len(msgs) > per_author:
            idx = sorted(rng.choice(len(msgs), size=per_author, replace=False))
            msgs = [msgs[i] for i in idx]
        out.append(c.model_copy(update={"messages": tuple(msgs)}))
    return out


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
    if cfg.kind == "stylometry_within_topic":
        corpora, groups = _train_corpora_by_author_topic(
            train, source, int(p.get("min_messages", 20))
        )
        sw = StylometricDistance()
        sw.scaler.fit(corpora, groups=groups, min_group_size=int(p.get("min_group_size", 10)))
        sw.name = "stylometric_distance_within_topic"
        return BuiltComparator(cfg, sw, f"{sw.version}+within-topic")
    if cfg.kind == "stylo_diff_lr":
        from textstyle_core.scoring.diff_lr import StyleDiffLR

        dl = StyleDiffLR(
            max_ngram_features=int(p.get("max_ngram_features", 3000)),
            pairs_per_class=int(p.get("pairs_per_class", 2000)),
            seed=int(p.get("seed", 0)),
        ).fit(train, source)
        return BuiltComparator(cfg, dl, dl.version)
    if cfg.kind in ("luar", "star"):
        from textstyle_core.encoders import LuarEncoder, StarEncoder

        inner = LuarEncoder() if cfg.kind == "luar" else StarEncoder()
        enc = CachingEncoder(inner, cache_dir)
        scorer = EmbeddingCosineScorer(enc, _windower(p), pooling=p.get("pooling", "mean"))
        rev = {inner.name: inner.revision}
        return BuiltComparator(cfg, scorer, f"{inner.name}@{inner.revision}", rev, [enc])
    if cfg.kind in ("luar_snorm", "star_snorm"):
        from textstyle_core.encoders import LuarEncoder, StarEncoder

        base: Encoder = LuarEncoder() if cfg.kind == "luar_snorm" else StarEncoder()
        enc = CachingEncoder(base, cache_dir)
        inner_sc = EmbeddingCosineScorer(enc, _windower(p), pooling=p.get("pooling", "mean"))
        cohort = _cohort(
            train, source, int(p.get("cohort_messages", 25)), int(p.get("cohort_seed", 0))
        )
        top_k = p.get("top_k")
        sn = SNormScorer(inner_sc, cohort, int(top_k) if top_k else None)
        rev = {base.name: base.revision}
        return BuiltComparator(cfg, sn, f"{sn.name}@{base.revision}", rev, [enc])
    if cfg.kind == "mock":
        return BuiltComparator(cfg, _MockScorer(), "mock-0")
    raise ValueError(f"unknown comparator kind {cfg.kind!r}")
