"""Interfaces implemented by later tasks. No implementations live here."""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping, Sequence
from typing import Any, Protocol, runtime_checkable

import numpy as np
import numpy.typing as npt

from .data import Corpus, Message, Split, Window
from .datasets import AuthorSummary, CorporaIndex, DatasetAudit, DatasetManifest
from .reports import ComponentScore


@runtime_checkable
class Encoder(Protocol):
    """Maps windows to one embedding row each: shape (len(windows), dim), float32."""

    name: str
    revision: str

    def encode(
        self, windows: Sequence[Window], messages: Mapping[str, Message]
    ) -> npt.NDArray[np.float32]: ...


@runtime_checkable
class Scorer(Protocol):
    def score(self, corpus_a: Corpus, corpus_b: Corpus) -> ComponentScore: ...


@runtime_checkable
class DatasetAdapter(Protocol):
    dataset_id: str

    def inspect_source(self) -> DatasetAudit: ...

    def iter_messages(self, split: Split | None = None) -> Iterator[Message]: ...

    def enumerate_authors(self) -> Iterable[AuthorSummary]: ...

    def build_corpora(self, config: Mapping[str, Any], seed: int) -> CorporaIndex: ...

    def emit_manifest(self) -> DatasetManifest: ...
