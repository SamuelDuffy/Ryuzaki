"""Stylometric feature registry, robust aggregation and the StylometricDistance scorer."""

from .aggregate import (
    AggregatedFeatures,
    aggregate_corpus,
    aggregate_messages,
    aggregate_texts,
    missing_names,
    stat_names,
)
from .distance import (
    MAX_STANDARDIZED_DIFF,
    RobustFeatureScaler,
    ScalerNotFittedError,
    StylometricDistance,
)
from .registry import FEATURES, REGISTRY, REGISTRY_VERSION, FeatureSpec, extract_message

__all__ = [
    "FEATURES",
    "MAX_STANDARDIZED_DIFF",
    "REGISTRY",
    "REGISTRY_VERSION",
    "AggregatedFeatures",
    "FeatureSpec",
    "RobustFeatureScaler",
    "ScalerNotFittedError",
    "StylometricDistance",
    "aggregate_corpus",
    "aggregate_messages",
    "aggregate_texts",
    "extract_message",
    "missing_names",
    "stat_names",
]
