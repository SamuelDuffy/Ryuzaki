"""Observed communication network contracts (roadmap Phase 05, handoff 1).

A communications result is an `AnalysisResult` (feature `communication_edges`, class
`observed_fact`) whose payload is a `CommunicationsPayload`: the one-hop ego view of one
focus account, built only from explicit source metadata and observed postings.

Edge rules (descriptive observations, never relationship, membership or identity claims):
- `direct`: sender -> the other participant of a conversation the export itself marks as a
  two-party direct conversation, when exactly two accounts are observed posting in it. Counted
  per direction as distinct supporting message refs. Two observed posters alone never make a
  conversation direct; an export with no recognised conversation kind gives no direct edge.
- `recipient`: sender -> an address the message itself lists in To, Cc or Bcc (email only: the
  importer must read recipient headers). Counted per direction as distinct messages; the record
  names the header field. A recipient's account ref is exhibit-scoped, built from the lowercased
  address exactly like a sender's, so a recipient who also writes in the exhibit is the same
  account. Groups, malformed headers and addresses without a domain are counted as unreadable,
  never guessed; a repeated address in one message counts once. No merge with another exhibit or
  a chat account.
- `reply`: reply author -> author of the referenced message, when the native reply id resolves
  to exactly one message inside the same exhibit (the foundation's `ReplyLink`). Counted as
  reply events, filtered by the reply's time; the parent is labelled context even when it is
  outside the scope. Ambiguous or missing targets are unresolved counts, never an edge.
  Self-replies are counted, never a neighbour.
- `co_post`: undirected, the focus and another account both posted (under the active filters)
  in a conversation the export marks as a group. Counted as shared conversations, with each
  account's posts. It says nothing about simultaneous presence, membership or interaction.

Account refs are exhibit-scoped (foundation): equal labels or native ids in two exhibits are
two accounts, and edges never cross an exhibit. Reviewed account links are case assertions and
are not consumed here (the snapshot keeps `links_sha256=None`).
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field, field_validator, model_validator

from .evidence import (
    DIGEST_ID_PATTERN,
    EVIDENCE_FILE_ID_PATTERN,
    AccountRef,
    AnalysisResult,
    ConversationRef,
    EvidenceEvent,
    _aware_utc,
    _Frozen,
)

COMMUNICATIONS_FEATURE = "communication_edges"
COMMUNICATIONS_PAYLOAD_VERSION: Literal["communications-v1"] = "communications-v1"
GRAPH_NEIGHBORS_MAX = 50
"""Most neighbours one ego graph returns; the rest are counted and paged through the table."""
CO_POST_CONVERSATIONS_MAX = 200
"""Most per-conversation rows one co-posting drilldown returns (the total is always given)."""

ConversationKind = Literal["direct", "group"]
"""A conversation kind the export states explicitly (importer `RawMessage.conversation_kind`):
`direct` a two-party direct conversation, `group` a multi-party one."""
EdgeType = Literal["direct", "recipient", "reply", "co_post"]
EDGE_TYPES: tuple[EdgeType, ...] = ("direct", "recipient", "reply", "co_post")
DEFAULT_EDGE_TYPES: tuple[EdgeType, ...] = ("direct", "reply")
"""The API default when a request names no edge types. Group co-posting and explicit recipients
are selected separately (a default that included them would make every non-email exhibit
`partial`); the case view asks for recipients itself."""
RecipientField = Literal["To", "Cc", "Bcc"]
"""The message header an explicit recipient was read from."""
EdgeDirection = Literal["outgoing", "incoming", "undirected"]
"""Relative to the focus account."""
CountUnit = Literal["message", "reply_event", "shared_conversation"]
_UNIT: dict[str, str] = {
    "direct": "message",
    "recipient": "message",
    "reply": "reply_event",
    "co_post": "shared_conversation",
}
TimeScope = Literal["dated_range", "all_observations"]
"""`dated_range`: a start or end was given, so undated records are excluded from every count.
`all_observations`: no range, every record counts and undated ones are labelled."""
EdgeSort = Literal["evidence", "count", "recent"]
"""Table order: by edge type and direction, by count (descending) or by the most recent
observation (descending; undated-only edges last). Ties fall back to the edge type, direction
and the neighbour's exhibit number, label and ref, so the order is total and stable."""
SupportStatus = Literal["available", "unavailable"]
UnavailableReason = Literal[
    "importer_has_no_reply_ids",
    "importer_has_no_conversation_kind",
    "importer_has_no_recipient_field",
    "recipients_not_stated",
    "conversation_kind_unknown",
    "not_a_direct_conversation",
    "not_a_group_conversation",
    "source_unavailable",
]
"""Why an exhibit cannot produce an edge type: its importer never reads the field, the export
did not state a recognised conversation kind, the stated kind is the other one, or the exhibit
could not be read. `recipients_not_stated`: the importer reads recipient headers but no
message of the exhibit has a readable recipient."""
RecordRole = Literal[
    "sent", "received", "reply_child", "reply_parent", "focus_post", "neighbor_post"
]


class ImporterCapability(_Frozen):
    """What one importer reads that relationship edges need. A field the importer does not read
    disables the edge types that depend on it (reported, never guessed)."""

    importer: str = Field(min_length=1, max_length=64)
    reply_ids: bool
    reply_field: str | None = Field(default=None, max_length=80)
    """The export field the native reply id comes from (e.g. `reference.messageId`)."""
    explicit_recipient: bool
    recipient_field: str | None = Field(default=None, max_length=80)
    conversation_kind: bool
    conversation_kind_field: str | None = Field(default=None, max_length=80)
    """The export field that states whether a conversation is direct or a group."""

    @model_validator(mode="after")
    def _check(self) -> ImporterCapability:
        for flag, name in (
            (self.reply_ids, self.reply_field),
            (self.explicit_recipient, self.recipient_field),
            (self.conversation_kind, self.conversation_kind_field),
        ):
            if flag != (name is not None):
                raise ValueError("a capability names its source field, a missing one does not")
        return self


class EdgeSupport(_Frozen):
    edge_type: EdgeType
    status: SupportStatus
    reason: UnavailableReason | None = None

    @model_validator(mode="after")
    def _check(self) -> EdgeSupport:
        if (self.status == "available") != (self.reason is None):
            raise ValueError("an unavailable edge type says why, an available one does not")
        return self


class SourceCapability(_Frozen):
    """One scoped exhibit: its importer's capability and what the exhibit can produce."""

    file_id: str = Field(pattern=EVIDENCE_FILE_ID_PATTERN)
    importer: str = Field(min_length=1, max_length=64)
    capability: ImporterCapability | None
    """None when the exhibit could not be read."""
    conversation_kinds: tuple[ConversationKind, ...] = ()
    """The distinct conversation kinds the export states (sorted)."""
    support: tuple[EdgeSupport, ...]
    """One entry per edge type, in `EDGE_TYPES` order."""

    @model_validator(mode="after")
    def _check(self) -> SourceCapability:
        if tuple(s.edge_type for s in self.support) != EDGE_TYPES:
            raise ValueError("support lists every edge type once, in order")
        return self


class EdgeTypeStatus(_Frozen):
    """Whether the focus account's exhibit can produce an edge type, and how many edges of it
    the view holds. An unavailable type has no edges: its empty table is not an observation
    of no communication."""

    edge_type: EdgeType
    requested: bool
    status: SupportStatus
    reason: UnavailableReason | None = None
    n_edges: int = Field(ge=0)

    @model_validator(mode="after")
    def _check(self) -> EdgeTypeStatus:
        if (self.status == "available") != (self.reason is None):
            raise ValueError("an unavailable edge type says why, an available one does not")
        if self.n_edges and (self.status != "available" or not self.requested):
            raise ValueError("only a requested, available edge type has edges")
        return self


class CommunicationAccount(_Frozen):
    """An exhibit-scoped account with its display label (case data, never logged)."""

    account: AccountRef
    label: str = Field(max_length=300)
    file_id: str = Field(pattern=EVIDENCE_FILE_ID_PATTERN)
    importer: str = Field(min_length=1, max_length=64)


class CommunicationEdge(_Frozen):
    """One edge of the ego view with its counts. `edge_id` is the digest of the edge type and
    its scoped endpoints (direction preserved; a co-posting pair is unordered), so it is the
    same from either end and stable across filter changes."""

    edge_id: str = Field(pattern=DIGEST_ID_PATTERN)
    edge_type: EdgeType
    direction: EdgeDirection
    neighbor: CommunicationAccount
    count: int = Field(ge=1)
    """Distinct supporting messages in this direction (`direct`), reply events (`reply`) or
    shared group conversations (`co_post`)."""
    count_unit: CountUnit
    n_records: int = Field(ge=1)
    """Distinct records the drilldown lists: the supporting messages, reply children plus their
    parents, or both accounts' posts in the shared conversations."""
    n_focus_posts: int | None = Field(default=None, ge=1)
    n_neighbor_posts: int | None = Field(default=None, ge=1)
    """Co-posting only: each account's counted posts across the shared conversations."""
    n_parents_outside_scope: int = Field(default=0, ge=0)
    """Replies only: parents shown as context although the scope excludes them."""
    header_fields: tuple[RecipientField, ...] = ()
    """Recipient edges only: the header fields the recipient was read from (To, Cc, Bcc)."""
    first_utc: datetime | None
    last_utc: datetime | None
    """Bounds of the counted dated records (reply children, not parents). None when every
    counted record is undated."""
    n_time_assumed: int = Field(ge=0)
    n_time_unknown: int = Field(ge=0)
    """Counted records with an assumed (zoneless) or unknown time."""

    _utc = field_validator("first_utc", "last_utc")(_aware_utc)

    @model_validator(mode="after")
    def _check(self) -> CommunicationEdge:
        if self.count_unit != _UNIT[self.edge_type]:
            raise ValueError("the count unit follows the edge type")
        co_post = self.edge_type == "co_post"
        if co_post != (self.direction == "undirected"):
            raise ValueError("only co-posting is undirected")
        if co_post != (self.n_focus_posts is not None) or co_post != (
            self.n_neighbor_posts is not None
        ):
            raise ValueError("post counts belong to co-posting edges")
        if self.n_parents_outside_scope and self.edge_type != "reply":
            raise ValueError("only replies have parents")
        if self.header_fields and self.edge_type != "recipient":
            raise ValueError("only recipient edges have header fields")
        if (self.first_utc is None) != (self.last_utc is None):
            raise ValueError("time bounds come in pairs")
        if (
            self.first_utc is not None
            and self.last_utc is not None
            and (self.first_utc > self.last_utc)
        ):
            raise ValueError("first observation after the last")
        return self


class GraphNeighbor(_Frozen):
    """One neighbour shown in the capped ego graph, with every edge it has to the focus."""

    rank: int = Field(ge=1)
    neighbor: CommunicationAccount
    edges: tuple[CommunicationEdge, ...] = Field(min_length=1, max_length=len(EDGE_TYPES) * 2)


class ReplyCounts(_Frozen):
    """Native replies recorded by the selected exhibits in the selected period (every author:
    an unresolved target could belong to any account, so these are not focus-specific except
    `n_focus_unresolved`). Only exhibits whose importer reads reply ids contribute."""

    n_reply_events: int = Field(ge=0)
    n_resolved: int = Field(ge=0)
    n_ambiguous: int = Field(ge=0)
    """The target id matches several messages in the exhibit."""
    n_target_missing: int = Field(ge=0)
    """No message in the exhibit has the target id."""
    n_self_replies: int = Field(ge=0)
    """Resolved replies to the author's own message (no neighbour edge)."""
    n_focus_unresolved: int = Field(ge=0)
    """The focus account's own replies whose target is ambiguous or missing."""

    @model_validator(mode="after")
    def _check(self) -> ReplyCounts:
        if self.n_resolved + self.n_ambiguous + self.n_target_missing != self.n_reply_events:
            raise ValueError("reply statuses partition the reply events")
        if self.n_self_replies > self.n_resolved:
            raise ValueError("self-replies are resolved replies")
        if self.n_focus_unresolved > self.n_ambiguous + self.n_target_missing:
            raise ValueError("focus unresolved replies exceed the unresolved ones")
        return self


class DirectCounts(_Frozen):
    """The focus account's messages in conversations its export marks as direct."""

    n_focus_messages: int = Field(ge=0)
    """Counted focus messages in direct conversations."""
    n_recipient_unobserved: int = Field(ge=0)
    """Of those, messages whose other participant never posts in the export (no edge: the
    recipient is not identified by the source)."""
    n_conflicting_conversations: int = Field(ge=0)
    """Direct-marked conversations of the focus exhibit with more than two observed posters;
    the metadata contradicts itself, so none of their messages gives a direct edge."""

    @model_validator(mode="after")
    def _check(self) -> DirectCounts:
        if self.n_recipient_unobserved > self.n_focus_messages:
            raise ValueError("unobserved recipients exceed the focus messages")
        return self


class RecipientCounts(_Frozen):
    """The focus account's own messages (under the scope) in an exhibit whose importer reads
    recipient headers. Absent from the payload when the focus exhibit cannot state recipients."""

    n_focus_messages: int = Field(ge=0)
    n_with_recipients: int = Field(ge=0)
    """Of those, messages with at least one readable recipient."""
    n_unreadable_entries: int = Field(ge=0)
    """Group addresses, malformed headers and addresses without a domain in those messages
    (counted, never read as recipients)."""
    n_duplicate_entries: int = Field(ge=0)
    """Repeated addresses within one message (counted once)."""
    n_self_addressed: int = Field(ge=0)
    """Messages that list the sender's own address (no edge)."""

    @model_validator(mode="after")
    def _check(self) -> RecipientCounts:
        if self.n_with_recipients > self.n_focus_messages:
            raise ValueError("messages with recipients exceed the focus messages")
        return self


class FocusCounts(_Frozen):
    n_records: int = Field(ge=0)
    """The focus account's records admitted by the scope."""
    n_time_assumed: int = Field(ge=0)
    n_time_unknown: int = Field(ge=0)


class CommunicationsPayload(_Frozen):
    """The communications feature's payload inside `AnalysisResult`."""

    payload_version: Literal["communications-v1"] = COMMUNICATIONS_PAYLOAD_VERSION
    focus: CommunicationAccount
    time_scope: TimeScope
    edge_types_requested: tuple[EdgeType, ...] = Field(min_length=1)
    sources: tuple[SourceCapability, ...]
    """Every scoped exhibit in exhibit order, readable or not."""
    edge_types: tuple[EdgeTypeStatus, ...]
    """One entry per edge type, in `EDGE_TYPES` order, for the focus account's exhibit."""
    count_policy: Literal["each_ref_counted"] = "each_ref_counted"
    """Each record ref counts once; repeated content in two exhibits stays two records."""
    n_neighbors: int = Field(ge=0)
    n_edges: int = Field(ge=0)
    n_distinct_records: int = Field(ge=0)
    """Distinct records behind all the edges (a row supporting a direct and a reply edge counts
    once)."""
    graph_limit: int = Field(ge=1, le=GRAPH_NEIGHBORS_MAX)
    graph: tuple[GraphNeighbor, ...] = Field(max_length=GRAPH_NEIGHBORS_MAX)
    """The top-ranked neighbours: directed (direct + reply) evidence count, then shared
    conversations, then the most recent observation, then exhibit number, label and ref."""
    n_neighbors_omitted: int = Field(ge=0)
    """Neighbours not in the graph (available through the paged table)."""
    focus_counts: FocusCounts
    replies: ReplyCounts
    direct: DirectCounts
    recipients: RecipientCounts | None = None
    """None (unavailable, not zero) when the focus exhibit's importer reads no recipients."""

    @model_validator(mode="after")
    def _check(self) -> CommunicationsPayload:
        if tuple(s.edge_type for s in self.edge_types) != EDGE_TYPES:
            raise ValueError("edge_types lists every edge type once, in order")
        requested = tuple(t for t in EDGE_TYPES if t in self.edge_types_requested)
        if requested != self.edge_types_requested:
            raise ValueError("requested edge types are unique and in order")
        if any(s.requested != (s.edge_type in requested) for s in self.edge_types):
            raise ValueError("edge type status disagrees with the request")
        if sum(s.n_edges for s in self.edge_types) != self.n_edges:
            raise ValueError("edge counts by type add up to n_edges")
        if len(self.graph) > self.graph_limit:
            raise ValueError("the graph exceeds its limit")
        if self.n_neighbors_omitted != self.n_neighbors - len(self.graph):
            raise ValueError("omitted neighbours are the neighbours not in the graph")
        if [g.rank for g in self.graph] != list(range(1, len(self.graph) + 1)):
            raise ValueError("graph ranks run from 1")
        return self


class CommunicationsResult(AnalysisResult):
    """`AnalysisResult` with the communications payload typed (same JSON and `result_id`)."""

    payload: CommunicationsPayload  # type: ignore[assignment]


class CommunicationRecord(_Frozen):
    """One record behind an edge (metadata only, no text) and the part it plays. A reply child
    names its parent through `event.reply.target`."""

    role: RecordRole
    event: EvidenceEvent
    outside_scope: bool = False
    """A reply parent shown as context although the scope (range or undated policy) excludes
    it."""
    header_fields: tuple[RecipientField, ...] = ()
    """Recipient edges: the header fields that list the recipient in this message."""

    @model_validator(mode="after")
    def _check(self) -> CommunicationRecord:
        if self.outside_scope and self.role != "reply_parent":
            raise ValueError("only a reply parent is shown outside the scope")
        return self


class CoPostConversation(_Frozen):
    """One group conversation shared by the focus and a neighbour under the active filters."""

    conversation: ConversationRef
    n_focus_posts: int = Field(ge=1)
    n_neighbor_posts: int = Field(ge=1)
    first_utc: datetime | None
    last_utc: datetime | None
    """Bounds of both accounts' counted dated posts in the conversation (None if all undated).
    A window of observed posts, not a claim that both were present at once."""

    _utc = field_validator("first_utc", "last_utc")(_aware_utc)


class CommunicationAccountSummary(_Frozen):
    """One account for the focus picker: exhibit-scoped, with its records under the scope.
    Accounts with the same label in different exhibits are separate rows."""

    account: CommunicationAccount
    n_records: int = Field(ge=0)
