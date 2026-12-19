"""Process-memory caches behind the manifest, artifact table and search (perf-artifacts-search).

Two layers, both metadata only (ids, revisions, times, counts; never message text, cell values
or OCR words), both per case store (one per app, so a new app starts cold), both bounded LRU:

- **Per exhibit revision** (`exhibit_cache`): what a reader derived from one exhibit's exact
  bytes, keyed by case, exhibit, file SHA-256, parse revision and the entry fields the reading
  uses. A hit is only served after the caller has re-read the kept bytes and checked their hash
  (`kept_bytes_problem`), so a deleted, expired or changed source is never served from memory.
  Values that are derived from an object another cache holds (the rows of a message exhibit
  from its projected events) are tied to that object's identity and rebuilt when it changes.
- **Per scope** (`scope_cache`): the sorted rows, facets and coverage of one artifact scope,
  keyed by snapshot id, scope digest, search run and source availability. The snapshot id
  binds every exhibit's bytes and parse revision, and the availability token binds which of
  them could be read now; both are computed fresh on every request (after the hash checks), so
  a changed case never reuses a scope entry. The review state is not part of the key: anything
  that depends on it is computed per request from the cached rows.

Nothing is written to disk, nothing is logged.
"""

from __future__ import annotations

import threading
import weakref
from collections import OrderedDict
from collections.abc import Callable, Hashable
from typing import Generic, TypeVar

from .audit import sha256_hex
from .cases import CaseStore

EXHIBIT_CACHE_MAX_ROWS = 400_000
"""Most rows (records, messages) held across cached exhibit revisions."""
SCOPE_CACHE_MAX_ROWS = 800_000
"""Most row references held across cached scopes (rows are shared with the exhibit cache)."""

V = TypeVar("V")


class Lru(Generic[V]):
    """A thread-safe LRU bounded by the summed weight of its values."""

    def __init__(self, max_weight: int) -> None:
        self.max_weight = max_weight
        self._items: OrderedDict[Hashable, tuple[V, int]] = OrderedDict()
        self._weight = 0
        self._lock = threading.Lock()

    def get(self, key: Hashable) -> V | None:
        with self._lock:
            hit = self._items.get(key)
            if hit is None:
                return None
            self._items.move_to_end(key)
            return hit[0]

    def put(self, key: Hashable, value: V, weight: int) -> None:
        weight = max(1, weight)
        if weight > self.max_weight:
            return
        with self._lock:
            self._drop(key)
            self._items[key] = (value, weight)
            self._weight += weight
            while self._weight > self.max_weight:
                self._drop(next(iter(self._items)))

    def discard(self, key: Hashable) -> None:
        with self._lock:
            self._drop(key)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()
            self._weight = 0

    def _drop(self, key: Hashable) -> None:
        old = self._items.pop(key, None)
        if old is not None:
            self._weight -= old[1]


_REGISTRY: weakref.WeakKeyDictionary[CaseStore, dict[str, Lru[object]]] = (
    weakref.WeakKeyDictionary()
)
_REGISTRY_LOCK = threading.Lock()
_LIMITS = {"exhibit": EXHIBIT_CACHE_MAX_ROWS, "scope": SCOPE_CACHE_MAX_ROWS}


def _cache(store: CaseStore, name: str) -> Lru[object]:
    with _REGISTRY_LOCK:
        caches = _REGISTRY.setdefault(store, {})
        cache = caches.get(name)
        if cache is None:
            cache = caches[name] = Lru(_LIMITS[name])
        return cache


def exhibit_cache(store: CaseStore) -> Lru[object]:
    return _cache(store, "exhibit")


def scope_cache(store: CaseStore) -> Lru[object]:
    return _cache(store, "scope")


def clear(store: CaseStore) -> None:
    """Drop both caches of a store (tests use it to compare cold and warm answers)."""
    exhibit_cache(store).clear()
    scope_cache(store).clear()


def kept_bytes_problem(
    store: CaseStore, case_id: str, file_id: str, file_sha256: str
) -> str | None:
    """Why the kept bytes of an exhibit can't be served from a cache entry for `file_sha256`
    (the same states, in the same order, as reading them uncached), or None if they match."""
    try:
        data = store.file_bytes(case_id, file_id)
    except OSError:
        return "source_inaccessible"
    if data is None:
        return "source_missing"
    if sha256_hex(data) != file_sha256:
        return "source_changed"
    return None


T = TypeVar("T")


def derived(store: CaseStore, key: Hashable, owner: object, build: Callable[[], T], n: int) -> T:
    """A value derived from `owner` (an object another cache holds, already checked against the
    kept bytes this request), cached while that same object is the one served for `key`."""
    cache = exhibit_cache(store)
    hit = cache.get(key)
    if isinstance(hit, tuple) and hit[0] is owner:
        return hit[1]  # type: ignore[no-any-return]
    value = build()
    cache.put(key, (owner, value), n)
    return value
