"""Pooling of window embeddings and cosine similarity helpers."""

from __future__ import annotations

from typing import Literal

import numpy as np
import numpy.typing as npt

Pooling = Literal["mean", "median"]

_EPS = 1e-12


def _check_2d(emb: npt.NDArray[np.float32]) -> None:
    if emb.ndim != 2:
        raise ValueError(f"expected (n_windows, dim) embeddings, got shape {emb.shape}")
    if emb.shape[0] == 0:
        raise ValueError("cannot pool zero windows")


def mean_pool(emb: npt.NDArray[np.float32]) -> npt.NDArray[np.float32]:
    """Element-wise mean over windows -> (dim,)."""
    _check_2d(emb)
    return np.asarray(emb.mean(axis=0), dtype=np.float32)


def median_pool(emb: npt.NDArray[np.float32]) -> npt.NDArray[np.float32]:
    """Element-wise median over windows -> (dim,); robust to outlier windows."""
    _check_2d(emb)
    return np.asarray(np.median(emb, axis=0), dtype=np.float32)


def pool(emb: npt.NDArray[np.float32], method: Pooling) -> npt.NDArray[np.float32]:
    if method == "mean":
        return mean_pool(emb)
    if method == "median":
        return median_pool(emb)
    raise ValueError(f"unknown pooling method {method!r}")


def l2_normalize(x: npt.NDArray[np.float32]) -> npt.NDArray[np.float32]:
    """Row-wise (or vector) L2 normalisation; zero vectors stay zero."""
    norm = np.linalg.norm(x, axis=-1, keepdims=True)
    return np.asarray(x / np.maximum(norm, _EPS), dtype=np.float32)


def cosine(a: npt.NDArray[np.float32], b: npt.NDArray[np.float32]) -> float | None:
    """Cosine of two vectors. Returns None if either is (near) zero: undefined, not 0."""
    if a.shape != b.shape or a.ndim != 1:
        raise ValueError(f"cosine expects two equal 1-D vectors, got {a.shape} and {b.shape}")
    na = float(np.linalg.norm(a))
    nb = float(np.linalg.norm(b))
    if na < _EPS or nb < _EPS:
        return None
    return float(np.clip(np.dot(a, b) / (na * nb), -1.0, 1.0))


def cosine_matrix(
    a: npt.NDArray[np.float32], b: npt.NDArray[np.float32]
) -> npt.NDArray[np.float32]:
    """Window-to-window cosine matrix: (n_a, dim) x (n_b, dim) -> (n_a, n_b)."""
    _check_2d(a)
    _check_2d(b)
    if a.shape[1] != b.shape[1]:
        raise ValueError(f"dimension mismatch: {a.shape[1]} vs {b.shape[1]}")
    sim = l2_normalize(a) @ l2_normalize(b).T
    return np.asarray(np.clip(sim, -1.0, 1.0), dtype=np.float32)
