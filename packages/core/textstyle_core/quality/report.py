"""Quality gate: QualityReport with `sufficient` flag and warnings (outline 06.5, 06.7).

All thresholds live in `QualityConfig`. The defaults are PROVISIONAL operating
points chosen for usability, not derived from accuracy experiments; they are
meant to be replaced by values selected on validation data (outline 06.5).

Warning codes (stable strings in `QualityReport.warnings`; human text in
`WARNING_TEXT`):

- ``very_few_messages``       eligible messages < min_messages
- ``too_few_tokens``          total tokens < min_tokens
- ``too_few_windows``         windows < min_windows
- ``mostly_quotes``           quote/forward/partly-quoted share > max_quote_fraction
- ``different_platforms``     more than one platform in the corpus
- ``mostly_one_word_replies`` one-word share > max_one_word_fraction
- ``multiple_languages``      >= 2 determined languages each >= min_language_share
- ``repetitive_text``         duplicate share > max_duplicate_fraction

Warnings listed in `QualityConfig.blocking_warnings` make ``sufficient=False``.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass

from textstyle_core.schemas import Message, QualityReport

from .language import UNDETERMINED
from .stats import CorpusStats, corpus_stats

WARNING_TEXT: dict[str, str] = {
    "very_few_messages": "Very few messages: the style estimate is uncertain.",
    "too_few_tokens": "Very little text: the style estimate is uncertain.",
    "too_few_windows": "Too few text windows for a stable comparison.",
    "mostly_quotes": "Most messages contain quotes or forwards: authored content is uncertain.",
    "different_platforms": "Messages come from different platforms: potential domain shift.",
    "mostly_one_word_replies": "Most content is one-word replies: weak stylometric evidence.",
    "multiple_languages": "Multiple languages detected: the model may be out of distribution.",
    "repetitive_text": "Unusually repetitive or auto-generated text: reliability unclear.",
}


@dataclass(frozen=True)
class QualityConfig:
    min_messages: int = 20
    min_tokens: int = 256
    min_windows: int = 2
    max_quote_fraction: float = 0.5
    max_one_word_fraction: float = 0.5
    max_duplicate_fraction: float = 0.3
    min_language_share: float = 0.1
    blocking_warnings: Collection[str] = frozenset(
        {"very_few_messages", "too_few_tokens", "too_few_windows"}
    )

    def __post_init__(self) -> None:
        unknown = set(self.blocking_warnings) - WARNING_TEXT.keys()
        if unknown:
            raise ValueError(f"unknown warning codes in blocking_warnings: {sorted(unknown)}")


def _share(num: int, den: int) -> float:
    return num / den if den > 0 else 0.0


def assess_quality(
    messages: Sequence[Message],
    *,
    n_windows: int,
    excluded_reason_counts: Mapping[str, int] | None = None,
    n_partial_quotes: int = 0,
    config: QualityConfig | None = None,
    stats: CorpusStats | None = None,
) -> QualityReport:
    """Assess the ELIGIBLE messages of one corpus (excluded ones only via counts)."""
    cfg = config or QualityConfig()
    st = stats if stats is not None else corpus_stats(messages)
    excluded = dict(excluded_reason_counts or {})
    n_total = st.n_messages + sum(excluded.values())

    warnings: list[str] = []
    if st.n_messages < cfg.min_messages:
        warnings.append("very_few_messages")
    if st.total_tokens < cfg.min_tokens:
        warnings.append("too_few_tokens")
    if n_windows < cfg.min_windows:
        warnings.append("too_few_windows")
    quoted = excluded.get("quote", 0) + excluded.get("forward", 0) + n_partial_quotes
    if _share(quoted, n_total) > cfg.max_quote_fraction:
        warnings.append("mostly_quotes")
    if len(st.platforms) > 1:
        warnings.append("different_platforms")
    if _share(st.n_one_word, st.n_messages) > cfg.max_one_word_fraction:
        warnings.append("mostly_one_word_replies")
    determined = {k: v for k, v in st.languages.items() if k != UNDETERMINED}
    n_det = sum(determined.values())
    major = [k for k, v in determined.items() if _share(v, n_det) >= cfg.min_language_share]
    if len(major) >= 2:
        warnings.append("multiple_languages")
    if _share(st.n_duplicates, st.n_messages) > cfg.max_duplicate_fraction:
        warnings.append("repetitive_text")

    blocking = set(cfg.blocking_warnings)
    return QualityReport(
        eligible_messages=st.n_messages,
        total_tokens=st.total_tokens,
        n_windows=n_windows,
        languages=st.languages,
        excluded_reason_counts=excluded,
        warnings=warnings,
        sufficient=not any(w in blocking for w in warnings),
        n_total_messages=n_total,
        unique_words=st.unique_words,
        n_conversations=st.n_conversations,
        time_span_seconds=st.time_span_seconds,
    )
