"""Quality gate: corpus statistics, language heuristics and QualityReport."""

from .language import UNDETERMINED, detect_language
from .report import WARNING_TEXT, QualityConfig, assess_quality
from .stats import CorpusStats, corpus_stats

__all__ = [
    "UNDETERMINED",
    "WARNING_TEXT",
    "CorpusStats",
    "QualityConfig",
    "assess_quality",
    "corpus_stats",
    "detect_language",
]
