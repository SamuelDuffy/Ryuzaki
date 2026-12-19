"""Case text reuse contracts (roadmap Phase 03, handoffs 1 and 2).

A reuse result is an `AnalysisResult` (feature `text_reuse`, class `algorithmic_candidate`:
every listed match is verified, but the set is the output of a bounded search) whose payload
is a `ReusePayload`. `ReuseResult` is that envelope with the payload typed; it serializes
exactly like the generic envelope and has the same `result_id`.

No contract here holds message text. A match is a pair of `MessageRef`s with token-aligned
spans: half-open code-point intervals (and the same bounds in UTF-16 code units for web
rendering) into the `parsed` view the audited message-view route returns for that ref. The
span reproduces the exact displayed substring; reading it goes through that route.

Semantics:
- `exact`: the displayed substrings are equal. `normalized`: equal after the versioned
  normalization (NFC, case fold, whitespace collapse; punctuation, digits, URLs, diacritics
  and emoji kept), not exactly. `near_copy`: aligned under the near-copy policy with token
  edits (`n_token_edits > 0`).
- `first_observed` uses explicit source times only. Assumed (zoneless, read as UTC) and
  unknown times are counted apart and never decide it; equal earliest explicit times are a
  tie. It describes the available exports: it says nothing about authorship, transmission or
  direction.
- `template`: the canonical passage recurs in many messages (a stock text, disclaimer or
  signature). Template matches stay available under their own filter.
- `partial_recall`: the search skipped high-frequency postings or hit its seed budget, so a
  match may be missing. A capped result says so; it is never presented as complete.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field, field_validator, model_validator

from .evidence import (
    DIGEST_ID_PATTERN,
    AnalysisResult,
    MessageRef,
    Timestamp,
    _aware_utc,
    _Frozen,
    exhibit_number,
)

REUSE_PAYLOAD_VERSION: Literal["reuse-v1"] = "reuse-v1"
REUSE_FEATURE = "text_reuse"
REUSE_PAIRS_MAX = 500
REUSE_GROUPS_MAX = 200
REUSE_GROUP_OCCURRENCES_MAX = 500

ReuseMatchClass = Literal["exact", "normalized", "near_copy"]
ReuseExtent = Literal["whole_message", "passage"]
ReuseTemplateFilter = Literal["include", "exclude", "only"]
ReuseTemplateBasis = Literal["high_frequency_shingles", "repeated_passage"]


class ReuseSpan(_Frozen):
    """A token-aligned half-open interval of one message's parsed view."""

    token_start: int = Field(ge=0)
    token_end: int = Field(ge=1)
    start: int = Field(ge=0)
    """Code points."""
    end: int = Field(ge=1)
    start_utf16: int = Field(ge=0)
    end_utf16: int = Field(ge=1)

    @model_validator(mode="after")
    def _check(self) -> ReuseSpan:
        if not (self.token_start < self.token_end and self.start < self.end):
            raise ValueError("a span is non-empty and half-open")
        if self.start_utf16 < self.start or self.end_utf16 < self.end:
            raise ValueError("UTF-16 offsets are never below code-point offsets")
        if self.end - self.start < self.token_end - self.token_start:
            raise ValueError("a span has at least one code point per token")
        return self


class ReuseOccurrence(_Frozen):
    """One message's side of a match."""

    ref: MessageRef
    account_ref: str = Field(pattern=DIGEST_ID_PATTERN)
    timestamp: Timestamp
    span: ReuseSpan


class ReuseFirstObserved(_Frozen):
    """The earliest explicit source time among the occurrences (within the scope only)."""

    basis: Literal["explicit_times_only"] = "explicit_times_only"
    state: Literal["single", "tied", "none"]
    """`none`: no occurrence has an explicit time."""
    utc: datetime | None
    refs: tuple[MessageRef, ...]
    """The occurrences at that time (two or more when tied)."""
    n_explicit: int = Field(ge=0)
    n_assumed: int = Field(ge=0)
    n_undated: int = Field(ge=0)

    _utc = field_validator("utc")(_aware_utc)

    @model_validator(mode="after")
    def _check(self) -> ReuseFirstObserved:
        if (self.state == "none") != (self.utc is None) or (self.state == "none") != (
            not self.refs
        ):
            raise ValueError("only `none` has no time and no refs")
        if self.state == "single" and len(self.refs) != 1:
            raise ValueError("a single earliest observation has one ref")
        if self.state == "tied" and len(self.refs) < 2:
            raise ValueError("a tie has two or more refs")
        if len(self.refs) > self.n_explicit:
            raise ValueError("earliest refs are explicit occurrences")
        return self


def _source_order(ref: MessageRef) -> tuple[int, int]:
    return exhibit_number(ref.file_id), ref.row_index


class ReusePair(_Frozen):
    """One verified match edge between two messages (left before right in source order)."""

    pair_id: str = Field(pattern=DIGEST_ID_PATTERN)
    match_class: ReuseMatchClass
    extent: ReuseExtent
    left: ReuseOccurrence
    right: ReuseOccurrence
    n_tokens_left: int = Field(ge=1)
    n_tokens_right: int = Field(ge=1)
    n_token_edits: int = Field(ge=0)
    """Token edit distance between the two spans' normalized tokens."""
    longest_exact_run: int = Field(ge=1)
    """Longest run of aligned identical normalized tokens inside the spans."""
    template: bool
    group_id: str | None = Field(default=None, pattern=DIGEST_ID_PATTERN)
    """The canonical passage group of an exact or normalized edge."""
    first_observed: ReuseFirstObserved

    @model_validator(mode="after")
    def _check(self) -> ReusePair:
        if _source_order(self.left.ref) >= _source_order(self.right.ref):
            raise ValueError("left precedes right in source order")
        if (self.match_class == "near_copy") != (self.n_token_edits > 0):
            raise ValueError("only a near copy has token edits")
        if self.match_class == "near_copy" and self.group_id is not None:
            raise ValueError("near copies are pair edges, not canonical groups")
        if self.longest_exact_run > min(self.n_tokens_left, self.n_tokens_right):
            raise ValueError("the exact run lies inside both spans")
        return self


class ReuseGroup(_Frozen):
    """Occurrences of one canonical (normalized) passage or whole message."""

    group_id: str = Field(pattern=DIGEST_ID_PATTERN)
    match_class: Literal["exact", "normalized"]
    """`exact` when every occurrence displays the same substring."""
    extent: ReuseExtent
    n_tokens: int = Field(ge=1)
    template: bool
    template_basis: ReuseTemplateBasis | None
    pairs_enumerated: bool
    """False for a high-frequency template: its occurrences were found from the template
    run, and its pair edges are implied rather than verified one by one."""
    occurrences: tuple[ReuseOccurrence, ...] = Field(max_length=REUSE_GROUP_OCCURRENCES_MAX)
    n_occurrences: int = Field(ge=2)
    occurrences_truncated: bool
    n_sources: int = Field(ge=1)
    n_accounts: int = Field(ge=1)
    first_observed: ReuseFirstObserved

    @model_validator(mode="after")
    def _check(self) -> ReuseGroup:
        if self.template != (self.template_basis is not None):
            raise ValueError("a template states its basis")
        if not self.pairs_enumerated and self.template_basis != "high_frequency_shingles":
            raise ValueError("only high-frequency templates leave pairs unenumerated")
        if len(self.occurrences) > self.n_occurrences:
            raise ValueError("more occurrences listed than counted")
        if self.occurrences_truncated != (len(self.occurrences) < self.n_occurrences):
            raise ValueError("truncation matches the listed and counted occurrences")
        return self


class ReuseConfig(_Frozen):
    """Every setting that changes the result, versioned together (its digest is the
    envelope's `config_sha256` input with the source revisions)."""

    reuse_revision: str = Field(min_length=1, max_length=20)
    normalization: str = Field(min_length=1, max_length=60)
    tokenizer: str = Field(min_length=1, max_length=60)
    min_index_tokens: int = Field(ge=1)
    shingle_tokens: int = Field(ge=1)
    near_min_tokens: int = Field(ge=1)
    near_max_edit_ratio: float = Field(ge=0, lt=1)
    mismatch_penalty: int = Field(ge=0)
    band: int = Field(ge=0)
    margin: int = Field(ge=0)
    posting_cap: int = Field(ge=2)
    seed_pair_budget: int = Field(ge=1)
    template_min_occurrences: int = Field(ge=2)
    near_copy_enabled: bool
    """False while near-copy matching is held behind its gate; exact and normalized
    passages are still searched."""


class ReuseWork(_Frozen):
    """What the search looked at and what it skipped (no text)."""

    n_messages: int = Field(ge=0)
    """Messages in scope."""
    n_below_floor: int = Field(ge=0)
    """Messages with fewer tokens than `min_index_tokens`: not indexed (filtered, not missed)."""
    n_indexed: int = Field(ge=0)
    n_distinct_shingles: int = Field(ge=0)
    max_shingle_df: int = Field(ge=0)
    """Most messages sharing one shingle."""
    n_high_frequency_shingles: int = Field(ge=0)
    n_postings_skipped: int = Field(ge=0)
    n_seed_pairs: int = Field(ge=0)
    n_candidate_pairs: int = Field(ge=0)
    n_candidate_regions: int = Field(ge=0)
    n_verified_hits: int = Field(ge=0)
    seed_budget_exhausted: bool
    partial_recall: bool
    partial_reasons: tuple[str, ...] = ()

    @model_validator(mode="after")
    def _check(self) -> ReuseWork:
        if self.n_below_floor + self.n_indexed != self.n_messages:
            raise ValueError("every message is indexed or below the floor")
        if self.partial_recall != bool(self.partial_reasons):
            raise ValueError("partial recall states its reasons")
        return self


class ReuseFilters(_Frozen):
    match_classes: tuple[ReuseMatchClass, ...]
    templates: ReuseTemplateFilter
    anchor: MessageRef | None = None
    """`Find matches for this message`: only edges and groups involving it."""


class ReusePayload(_Frozen):
    """The reuse feature's payload inside `AnalysisResult`."""

    payload_version: Literal["reuse-v1"] = REUSE_PAYLOAD_VERSION
    text_view: Literal["parsed"] = "parsed"
    """Spans index the parsed view returned by the message-view route."""
    view_notes: tuple[str, ...] = ()
    """e.g. `email_quotes_and_signatures_trimmed`: the email view omits quoted text and
    signatures, so reuse inside them is not searched."""
    config: ReuseConfig
    filters: ReuseFilters
    work: ReuseWork
    groups: tuple[ReuseGroup, ...] = Field(max_length=REUSE_GROUPS_MAX)
    n_groups: int = Field(ge=0)
    """Groups matching the filters (listed or not)."""
    pairs: tuple[ReusePair, ...] = Field(max_length=REUSE_PAIRS_MAX)
    n_pairs: int = Field(ge=0)
    """Pair edges matching the filters (listed or not). High-frequency template edges are
    not counted here: see the group's `pairs_enumerated`."""
    truncated: bool
    """Fewer groups or pairs are listed than match (the response caps); narrow the scope."""

    @model_validator(mode="after")
    def _check(self) -> ReusePayload:
        if len(self.groups) > self.n_groups or len(self.pairs) > self.n_pairs:
            raise ValueError("more listed than counted")
        if any(p.match_class not in self.filters.match_classes for p in self.pairs):
            raise ValueError("a listed pair is outside the class filter")
        if self.truncated != (len(self.groups) < self.n_groups or len(self.pairs) < self.n_pairs):
            raise ValueError("truncation matches the listed and counted items")
        return self


class ReuseResult(AnalysisResult):
    """`AnalysisResult` with the reuse payload typed (same JSON and `result_id`)."""

    payload: ReusePayload  # type: ignore[assignment]
