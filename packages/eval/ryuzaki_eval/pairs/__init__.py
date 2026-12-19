"""Within-split pair sampling."""

from .sampler import (
    SAMPLER_VERSION,
    STRATA,
    STRATUM_DIFFICULTY,
    PairManifest,
    PairRecord,
    PairSamplerConfig,
    Stratum,
    check_pairs_within_splits,
    materialize_pair,
    sample_pairs,
)

__all__ = [
    "SAMPLER_VERSION",
    "STRATA",
    "STRATUM_DIFFICULTY",
    "PairManifest",
    "PairRecord",
    "PairSamplerConfig",
    "Stratum",
    "check_pairs_within_splits",
    "materialize_pair",
    "sample_pairs",
]
