"""Model registry and comparison dispatch for the API."""

from __future__ import annotations

import hashlib
import os
from collections.abc import Callable
from dataclasses import dataclass

from textstyle_core.encoders.modernbert import VERSION, ModernBertVerifier
from textstyle_core.ingest import PARSER_VERSION
from textstyle_core.schemas import (
    ComparisonReport,
    ComponentScore,
    Corpus,
    QualityReport,
    Scorer,
)

from .modernbert import PROFILE as MODERNBERT_PROFILE
from .modernbert import ModernBertPipeline

DEFAULT_PROFILE_ENV = "TEXTSTYLE_DEFAULT_PROFILE"
MOCK_PROFILE = "mock"
MOCK_VERSION = "mock-word-jaccard-0"


class MockScorer:
    """Word-set Jaccard between the two corpora. A plumbing stand-in, not a style model."""

    name = "mock_word_jaccard"

    def score(self, corpus_a: Corpus, corpus_b: Corpus) -> ComponentScore:
        words_a = {w.lower() for m in corpus_a.messages for w in m.text.split()}
        words_b = {w.lower() for m in corpus_b.messages for w in m.text.split()}
        union = words_a | words_b
        raw = len(words_a & words_b) / len(union) if union else None
        return ComponentScore(
            name=self.name,
            version=MOCK_VERSION,
            raw_score=raw,
            score_semantics="uncalibrated_similarity",
            n_windows=0,  # corpus-level scorer
            n_messages=len(corpus_a.messages) + len(corpus_b.messages),
        )


@dataclass(frozen=True)
class ModelProfile:
    model_profile: str
    model_version: str
    is_mock: bool
    description: str
    scorer: Scorer
    # Real profiles bring a full validated pipeline (scoring_wiring.LuarPipeline).
    # Called as pipeline(corpus_a, quality_a, corpus_b, quality_b, declared_register=...).
    pipeline: Callable[..., ComparisonReport] | None = None
    profile_sha256: str | None = None
    """T05: SHA-256 of the profile artifact (the bundle file, which holds the comparator,
    calibrators, thresholds and gates). None = no artifact (the code-defined mock)."""


def default_profiles() -> dict[str, ModelProfile]:
    default = os.getenv(DEFAULT_PROFILE_ENV, MODERNBERT_PROFILE)
    if default == MOCK_PROFILE:
        return _mock_profiles()
    if default not in {MODERNBERT_PROFILE, "luar"}:
        raise ValueError(f"Invalid {DEFAULT_PROFILE_ENV}: {default}")

    modernbert = ModernBertPipeline(ModernBertVerifier())
    profiles = {
        MODERNBERT_PROFILE: ModelProfile(
            model_profile=MODERNBERT_PROFILE,
            model_version=VERSION,
            is_mock=False,
            description="Local PAN ModernBERT with the published binary cosine threshold.",
            scorer=modernbert,
            pipeline=modernbert,
        )
    }
    bundle = os.getenv("TEXTSTYLE_PROFILE_BUNDLE")
    if bundle:
        from pathlib import Path

        from .scoring_wiring import LuarPipeline

        path = Path(bundle)
        if not path.is_file():
            raise FileNotFoundError("TEXTSTYLE_PROFILE_BUNDLE does not name a readable LUAR bundle")
        pipe = LuarPipeline.from_bundle(path)
        profiles["luar"] = ModelProfile(
            model_profile="luar",
            model_version=pipe.model_version,
            is_mock=False,
            description=(
                "LUAR style embeddings with a validation-calibrated likelihood ratio and decision "
                "policy (W3-A), register and AI-text gates (X13). Calibrated for forum, email, "
                "SMS and IRC chat. File A = known writing, file B = questioned writing."
            ),
            scorer=pipe.scorer,
            pipeline=pipe,
            profile_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
        )
    if default not in profiles:
        raise ValueError("LUAR rollback requires TEXTSTYLE_PROFILE_BUNDLE")
    return {default: profiles[default]} | profiles | _mock_profiles()


def _mock_profiles() -> dict[str, ModelProfile]:
    return {
        MOCK_PROFILE: ModelProfile(
            model_profile=MOCK_PROFILE,
            model_version=MOCK_VERSION,
            is_mock=True,
            description=(
                "MOCK. Word-overlap placeholder for wiring the API and UI. Not a trained "
                "or calibrated model; it never returns SUPPORTS or INCONSISTENT."
            ),
            scorer=MockScorer(),
        )
    }


LIMITATIONS = [
    "Mock pipeline: the score is a word-overlap placeholder, not a style model.",
    "No validated decision policy exists yet, so no SUPPORTS/INCONSISTENT decision is made.",
    "Writing-style consistency is not identity: a result never establishes who wrote a text.",
    "Quality-gate thresholds are provisional defaults, not selected on validation data.",
]


def compare(
    profile: ModelProfile,
    corpus_a: Corpus,
    quality_a: QualityReport,
    corpus_b: Corpus,
    quality_b: QualityReport,
    *,
    declared_register: str | None = None,
    genre_confirmed: bool = False,
) -> ComparisonReport:
    """`genre_confirmed` (T03): the examiner confirmed `declared_register` after the automatic
    check challenged it. Passed on only when set, so pipelines without it keep working."""
    if profile.pipeline is not None:
        extra = {"genre_confirmed": True} if genre_confirmed else {}
        return profile.pipeline(
            corpus_a, quality_a, corpus_b, quality_b, declared_register=declared_register, **extra
        )
    versions = {"scorer": profile.model_version, "parser": PARSER_VERSION}
    if not (quality_a.sufficient and quality_b.sufficient):
        return ComparisonReport(
            decision="INCONCLUSIVE",
            abstention_reason="insufficient_input",
            components=[],
            quality_a=quality_a,
            quality_b=quality_b,
            model_versions=versions,
            limitations=LIMITATIONS,
        )
    component = profile.scorer.score(corpus_a, corpus_b)
    return ComparisonReport(
        decision="INCONCLUSIVE",
        abstention_reason="no_validated_decision_policy",
        components=[component],
        quality_a=quality_a,
        quality_b=quality_b,
        model_versions=versions,
        limitations=LIMITATIONS,
    )
