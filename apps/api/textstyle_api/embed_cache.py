"""In-memory window-embedding cache in front of an Encoder.

A cross-comparison scores the same account against many others; without a cache every pair
re-encodes both sides. Keyed by a SHA-256 of the window's message texts (the encoder's whole
input), so a hit returns exactly what encoding again would. Holds vectors and digests only,
never text, and lives only in this process. Bounded: oldest entries are dropped first.
"""

from __future__ import annotations

import hashlib
import threading
from collections import OrderedDict
from collections.abc import Mapping, Sequence

import numpy as np
import numpy.typing as npt
from textstyle_core.schemas import Encoder, Message, Window


class CachingEncoder:
    def __init__(self, inner: Encoder, max_entries: int = 50_000) -> None:
        self.inner = inner
        self.name: str = inner.name
        self.revision: str = inner.revision
        self.max_entries = max_entries
        self._cache: OrderedDict[bytes, npt.NDArray[np.float32]] = OrderedDict()
        self._lock = threading.Lock()
        self.hits = 0
        self.misses = 0

    @staticmethod
    def _key(window: Window, messages: Mapping[str, Message]) -> bytes:
        h = hashlib.sha256()
        for mid in window.message_ids:
            h.update(messages[mid].text.encode("utf-8"))
            h.update(b"\x1f")
        return h.digest()

    def encode(
        self, windows: Sequence[Window], messages: Mapping[str, Message]
    ) -> npt.NDArray[np.float32]:
        if not windows:
            return self.inner.encode(windows, messages)
        keys = [self._key(w, messages) for w in windows]
        with self._lock:
            found = {k: self._cache[k] for k in keys if k in self._cache}
            for k in found:
                self._cache.move_to_end(k)
        todo = [i for i, k in enumerate(keys) if k not in found]
        fresh: dict[bytes, npt.NDArray[np.float32]] = {}
        if todo:
            vecs = self.inner.encode([windows[i] for i in todo], messages)
            fresh = {keys[i]: vecs[j] for j, i in enumerate(todo)}
            with self._lock:
                for k, v in fresh.items():
                    self._cache[k] = v
                while len(self._cache) > self.max_entries:
                    self._cache.popitem(last=False)
        with self._lock:
            self.hits += len(keys) - len(todo)
            self.misses += len(todo)
        rows = [found[k] if k in found else fresh[k] for k in keys]
        return np.stack(rows).astype(np.float32)
