"""Comparison pipeline behind the core `Scorer` protocol, with a mock scorer.

Nothing here is a trained or calibrated model:
- `MockScorer` returns a word-set Jaccard overlap labelled `uncalibrated_similarity`.
- No profile has a validated decision policy, so every report is INCONCLUSIVE
  (insufficient input, or no validated decision threshold). A real profile must
  bring a validation-derived policy (Wave 2+) before SUPPORTS/INCONSISTENT exist.
- The quality-gate thresholds below are provisional placeholders, not tuned.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from textstyle_core.schemas import (
    ComparisonReport,
    ComponentScore,
    Corpus,
    Message,
    QualityReport,
    Scorer,
)

from .parsing import ParsedMessage

MIN_MESSAGES = 10
MIN_TOKENS = 50
WINDOW_MESSAGES = 8
QUALITY_WARNING = "Quality gate thresholds are provisional placeholders (mock pipeline)."

MOCK_PROFILE = "mock"
MOCK_VERSION = "mock-word-jaccard-0"


def _n_tokens(messages: Sequence[Message]) -> int:
    return sum(len(m.text.split()) for m in messages)


class MockScorer:
    """Word-set Jaccard between the two corpora. A plumbing stand-in, not a style model."""

    name = "mock_word_jaccard"

    def score(self, corpus_a: Corpus, corpus_b: Corpus) -> ComponentScore:
        words_a = {w.lower() for m in corpus_a.messages for w in m.text.split()}
        words_b = {w.lower() for m in corpus_b.messages for w in m.text.split()}
        union = words_a | words_b
        raw = len(words_a & words_b) / len(union) if union else None
        n_windows = (len(corpus_a.messages) + len(corpus_b.messages)) // WINDOW_MESSAGES
        return ComponentScore(
            name=self.name,
            version=MOCK_VERSION,
            raw_score=raw,
            score_semantics="uncalibrated_similarity",
            n_windows=n_windows,
        )


@dataclass(frozen=True)
class ModelProfile:
    model_profile: str
    model_version: str
    is_mock: bool
    description: str
    scorer: Scorer


def default_profiles() -> dict[str, ModelProfile]:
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


def build_corpus(job_id: str, slot: str, speaker: str, parsed: Sequence[ParsedMessage]) -> Corpus:
    assert slot in ("A", "B")
    messages = tuple(
        Message(
            message_id=f"{slot}-{i:06d}",
            author_id=speaker,
            platform="upload",
            timestamp_utc=p.timestamp_utc,
            text=p.text,
        )
        for i, p in enumerate(m for m in parsed if m.speaker == speaker)
    )
    return Corpus(
        corpus_id=f"{job_id}-{slot}",
        author_slot="A" if slot == "A" else "B",
        messages=messages,
        source_dataset="upload",
    )


def assess_quality(corpus: Corpus, excluded: dict[str, int]) -> QualityReport:
    n = len(corpus.messages)
    tokens = _n_tokens(corpus.messages)
    warnings = [QUALITY_WARNING]
    if n < MIN_MESSAGES:
        warnings.append(f"Fewer than {MIN_MESSAGES} messages.")
    if tokens < MIN_TOKENS:
        warnings.append(f"Fewer than {MIN_TOKENS} tokens.")
    return QualityReport(
        eligible_messages=n,
        total_tokens=tokens,
        n_windows=n // WINDOW_MESSAGES,
        excluded_reason_counts=dict(excluded),
        warnings=warnings,
        sufficient=n >= MIN_MESSAGES and tokens >= MIN_TOKENS,
    )


LIMITATIONS = [
    "Mock pipeline: the score is a word-overlap placeholder, not a style model.",
    "No validated decision policy exists yet, so no SUPPORTS/INCONSISTENT decision is made.",
    "Writing-style consistency is not identity: a result never establishes who wrote a text.",
    "Temporary parser: only the plain TXT and JSON chat formats are read.",
]


def compare(
    profile: ModelProfile,
    parser_version: str,
    corpus_a: Corpus,
    excluded_a: dict[str, int],
    corpus_b: Corpus,
    excluded_b: dict[str, int],
) -> ComparisonReport:
    quality_a = assess_quality(corpus_a, excluded_a)
    quality_b = assess_quality(corpus_b, excluded_b)
    versions = {"scorer": profile.model_version, "parser": parser_version}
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
