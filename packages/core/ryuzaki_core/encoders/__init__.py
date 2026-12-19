"""Encoder adapters (Encoder protocol) and pooling. Real models import torch lazily."""

from .luar import LuarEncoder
from .mock import MockEncoder
from .pooling import Pooling, cosine, cosine_matrix, mean_pool, median_pool, pool
from .star import StarEncoder

__all__ = [
    "LuarEncoder",
    "MockEncoder",
    "Pooling",
    "StarEncoder",
    "cosine",
    "cosine_matrix",
    "mean_pool",
    "median_pool",
    "pool",
]
