"""Evidence discovery breadcrumbs (review platform RP04, shared by RP05 and RP09).

A `DiscoveryBreadcrumb` records how an item was found by case search, with enough to run the
search again: the exact query, the scope and facet filters, the sort, the snapshot, the index
revision and the approved derivatives the index held, plus the item's rank. RP04 makes them,
RP05 keeps one on each bookmark made from search results, and RP09 exports them in an exhibit
package (the query text only when the examiner opts in; its hash and length otherwise).

The query is examiner input that may repeat case content, so it stays in case storage: it is
never logged and the audit trail holds its SHA-256 and length only.

Moved here from `apps/api/textstyle_api/transport_search.py` (which re-exports these names) so
the exhibit package can depend on it without depending on the search routes. The wire shape
and the OpenAPI names are unchanged.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .artifacts import ArtifactKind
from .evidence import UndatedPolicy, _Frozen

SearchSort = Literal["evidence_order"]
"""Hits follow the Evidence table: undated last, then UTC, exhibit number, locator ordinal."""


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SearchScope(_Strict):
    """The workspace's shared scope (exhibits, accounts, UTC bounds, undated policy, kinds)."""

    file_ids: list[str] = Field(default_factory=list, max_length=200)
    account_refs: list[str] = Field(default_factory=list, max_length=200)
    start: datetime | None = None
    end: datetime | None = None
    undated: UndatedPolicy = "include"
    kinds: list[ArtifactKind] = Field(default_factory=list, max_length=7)


class SearchFilters(_Strict):
    """Facet filters: keep only hits from these match sources or fields (empty: all)."""

    match_sources: list[str] = Field(default_factory=list, max_length=20)
    fields: list[str] = Field(default_factory=list, max_length=20)


class DiscoveryBreadcrumb(_Frozen):
    """How an item was found, enough to run the search again: the exact query (kept in case
    storage only), scope, facet filters, sort, snapshot and index revision, and the item's rank
    in the results (None for the run itself). RP05 attaches it to bookmarks, RP09 exports it."""

    search_id: str
    query: str
    scope: SearchScope
    filters: SearchFilters
    sort: SearchSort
    snapshot_id: str
    index_revision: str
    derivatives: list[str]
    """The approved derivatives the index held for the run."""
    rank: int | None = None
    """1-based position of the artifact among the artifacts hit."""
    artifact_id: str | None = None
    created_at: datetime
