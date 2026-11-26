"""Shared contracts. Only task W0 edits this package; other tasks report needed changes."""

from .data import AuthorSlot, Corpus, Message, Pair, PairDifficulty, Split, Window
from .datasets import AuthorSummary, CorporaIndex, DatasetAudit, DatasetManifest
from .protocols import DatasetAdapter, Encoder, Scorer
from .provenance import (
    ARTIFACT_SCHEMA_VERSION,
    MetricDirection,
    MetricRecord,
    MetricStatus,
    RunCategory,
    RunManifest,
)
from .reports import (
    REPORT_SCHEMA_VERSION,
    CaseValidation,
    ComparisonReport,
    ComponentScore,
    Decision,
    OutcomeRates,
    QualityReport,
    ScoreSemantics,
    StyleFeature,
    StyleFeatures,
    ValidatedRate,
)

__all__ = [
    "ARTIFACT_SCHEMA_VERSION",
    "REPORT_SCHEMA_VERSION",
    "AuthorSlot",
    "AuthorSummary",
    "CaseValidation",
    "ComparisonReport",
    "ComponentScore",
    "CorporaIndex",
    "Corpus",
    "DatasetAdapter",
    "DatasetAudit",
    "DatasetManifest",
    "Decision",
    "Encoder",
    "Message",
    "MetricDirection",
    "MetricRecord",
    "MetricStatus",
    "OutcomeRates",
    "Pair",
    "PairDifficulty",
    "QualityReport",
    "RunCategory",
    "RunManifest",
    "ScoreSemantics",
    "Scorer",
    "Split",
    "StyleFeature",
    "StyleFeatures",
    "ValidatedRate",
    "Window",
]
