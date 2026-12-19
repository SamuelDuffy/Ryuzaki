"""Deterministic, dependency-free encoder for tests.

Each window is embedded by hashing its character trigrams into `dim` buckets
(signed feature hashing, blake2b keyed by `seed`), then L2-normalised. Similar
text gives similar vectors, so pooling/scoring logic can be tested meaningfully.
It is NOT a style model and must never be reported as one.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence

import numpy as np
import numpy.typing as npt

from ..schemas import Message, Window
from ._common import window_texts
from .pooling import l2_normalize


class MockEncoder:
    revision = "mock-v1"

    def __init__(self, dim: int = 64, seed: int = 0) -> None:
        if dim < 1:
            raise ValueError("dim must be >= 1")
        self.dim = dim
        self.seed = seed
        self.name = "mock"

    def _bucket(self, gram: str) -> tuple[int, float]:
        h = hashlib.blake2b(
            gram.encode("utf-8"), digest_size=8, key=self.seed.to_bytes(8, "little")
        ).digest()
        v = int.from_bytes(h, "little")
        return v % self.dim, 1.0 if (v >> 63) & 1 else -1.0

    def encode(
        self, windows: Sequence[Window], messages: Mapping[str, Message]
    ) -> npt.NDArray[np.float32]:
        out = np.zeros((len(windows), self.dim), dtype=np.float32)
        for i, w in enumerate(windows):
            text = "\n".join(window_texts(w, messages))
            padded = f"  {text}  "
            for j in range(len(padded) - 2):
                idx, sign = self._bucket(padded[j : j + 3])
                out[i, idx] += sign
        return l2_normalize(out)
