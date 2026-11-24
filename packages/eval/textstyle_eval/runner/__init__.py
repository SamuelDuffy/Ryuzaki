"""Benchmark runner (W2-A): YAML config -> scored pairs -> artifacts/runs/<run_id>/."""

from .config import BootstrapConfig, ComparatorConfig, RunConfig, load_run_config
from .run import RunResult, hash_author, run_benchmark

__all__ = [
    "BootstrapConfig",
    "ComparatorConfig",
    "RunConfig",
    "RunResult",
    "hash_author",
    "load_run_config",
    "run_benchmark",
]
