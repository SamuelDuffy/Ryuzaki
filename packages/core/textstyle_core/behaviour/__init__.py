"""Behavioural evidence (docs/backlog/behavioural-evidence.md): platform-neutral signals from
message metadata, for hypothesis-driven "are accounts A and B operated by one person?" questions.
Never used to search or rank accounts (forensic-scope.md)."""

from .temporal import TEMPORAL_FEATURES, TEMPORAL_VERSION, temporal_features, within_case_percentile

__all__ = ["TEMPORAL_FEATURES", "TEMPORAL_VERSION", "temporal_features", "within_case_percentile"]
