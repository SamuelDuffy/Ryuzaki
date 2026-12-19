"""Dataset-level records returned by DatasetAdapter (outline 05A.10, 05A.11)."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from .data import Corpus, Split


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class DatasetAudit(_Frozen):
    """Integrity counts gathered before any evaluation. Counts only, no text."""

    dataset_id: str = Field(min_length=1)
    n_messages: int = Field(ge=0)
    n_authors: int = Field(ge=0)
    n_exact_duplicates: int = Field(ge=0)
    n_near_duplicates: int = Field(ge=0)
    n_bot_or_deleted_authors: int = Field(ge=0)
    n_low_text_authors: int = Field(ge=0)
    author_id_semantics: str
    warnings: list[str] = Field(default_factory=list)


class AuthorSummary(_Frozen):
    author_id: str = Field(min_length=1)
    n_messages: int = Field(ge=0)
    n_tokens: int = Field(ge=0)
    topics: tuple[str, ...] = ()
    n_conversations: int = Field(ge=0)


class CorporaIndex(_Frozen):
    """Corpora built from one dataset under one seed, keyed by split."""

    dataset_id: str = Field(min_length=1)
    seed: int
    corpora: dict[Split, tuple[Corpus, ...]]


class DatasetManifest(_Frozen):
    dataset_id: str = Field(min_length=1)
    dataset_version: str | None
    source_rights_decision_id: str | None
    seed: int | None
    split_manifest_hash: str | None
    pair_manifest_hash: str | None
    authors_per_split: dict[Split, int]
    messages_per_split: dict[Split, int]
    pairs_per_split: dict[Split, int]
