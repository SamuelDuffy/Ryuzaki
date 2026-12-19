"""Behavioural evidence (docs/backlog/behavioural-evidence.md): platform-neutral signals from
message metadata, for hypothesis-driven "are accounts A and B operated by one person?" questions.
Never used to search or rank accounts (forensic-scope.md)."""

from .interaction import INTERACTION_FEATURES, INTERACTION_VERSION, interaction_features
from .temporal import TEMPORAL_FEATURES, TEMPORAL_VERSION, temporal_features, within_case_percentile

__all__ = [
    "INTERACTION_FEATURES",
    "INTERACTION_VERSION",
    "TEMPORAL_FEATURES",
    "TEMPORAL_VERSION",
    "interaction_features",
    "temporal_features",
    "within_case_percentile",
]
