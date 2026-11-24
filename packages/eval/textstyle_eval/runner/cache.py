"""Embedding cache keyed by encoder name + revision + window content hash.

Stored under data/ (gitignored). Holds derived vectors only, never text. Outline 05A.12:
cache only where dataset retention terms permit; all current datasets are local-only.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from pathlib import Path

import numpy as np
import numpy.typing as npt
from textstyle_core.schemas import Encoder, Message, Window


def window_key(encoder_id: str, window: Window, messages: Mapping[str, Message]) -> str:
    h = hashlib.sha256(encoder_id.encode())
    for mid in window.message_ids:
        h.update(b"\x1e")
        h.update(messages[mid].text.encode("utf-8"))
    return h.hexdigest()


class CachingEncoder:
    """Wraps an Encoder; satisfies the Encoder protocol. Call `save()` to persist."""

    def __init__(self, inner: Encoder, cache_dir: Path) -> None:
        self.inner = inner
        self.name = inner.name
        self.revision = inner.revision
        self._id = f"{inner.name}@{inner.revision}"
        safe = hashlib.sha256(self._id.encode()).hexdigest()[:16]
        self.path = cache_dir / f"{safe}.npz"
        self._store: dict[str, npt.NDArray[np.float32]] = {}
        if self.path.exists():
            with np.load(self.path) as z:
                self._store = {k: z[k] for k in z.files}
        self.hits = 0
        self.misses = 0

    def encode(
        self, windows: Sequence[Window], messages: Mapping[str, Message]
    ) -> npt.NDArray[np.float32]:
        keys = [window_key(self._id, w, messages) for w in windows]
        todo = [i for i, k in enumerate(keys) if k not in self._store]
        self.hits += len(keys) - len(todo)
        self.misses += len(todo)
        if todo:
            new = self.inner.encode([windows[i] for i in todo], messages)
            for row, i in enumerate(todo):
                self._store[keys[i]] = np.asarray(new[row], dtype=np.float32)
        if not keys:
            return np.zeros((0, 0), dtype=np.float32)
        return np.stack([self._store[k] for k in keys]).astype(np.float32)

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp.npz")
        np.savez(tmp, **self._store)  # type: ignore[arg-type]
        tmp.replace(self.path)
