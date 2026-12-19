"""Observed communication edges around one focus account (roadmap Phase 05, handoff 1).

Pure functions over the foundation's metadata-only `EvidenceEvent`s plus the conversation
kinds each export states (`RawMessage.conversation_kind`). The edge rules are in
`ryuzaki_core.schemas.relationships`. Accounts are exhibit-scoped, so every edge lies inside
the focus account's exhibit; the other selected exhibits contribute only scope-level reply
resolution counts.

Cost: one pass over the focus exhibit's events plus one over each selected exhibit's reply
events. Co-posting enumerates, for each group conversation the focus posted in, the other
accounts posting there: a group of n accounts adds at most n - 1 candidates and no pair of two
non-focus accounts is ever formed (no all-pairs expansion).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from ryuzaki_core.ingest.parsers import MessageRecipients
from ryuzaki_core.ingest.projection import account_ref
from ryuzaki_core.schemas.evidence import (
    EvidenceEvent,
    EvidenceScope,
    Timestamp,
    digest_id,
    exhibit_number,
)
from ryuzaki_core.schemas.relationships import (
    EDGE_TYPES,
    CommunicationAccount,
    CommunicationEdge,
    CommunicationRecord,
    ConversationKind,
    CoPostConversation,
    CountUnit,
    DirectCounts,
    EdgeDirection,
    EdgeSort,
    EdgeSupport,
    EdgeType,
    EdgeTypeStatus,
    FocusCounts,
    GraphNeighbor,
    ImporterCapability,
    RecipientCounts,
    RecipientField,
    RecordRole,
    ReplyCounts,
    SourceCapability,
    UnavailableReason,
)

RELATIONSHIPS_REVISION = "3"
"""Bump when an edge rule, count or order changes. 2: explicit recipient edge type.
3: a dated range follows the case time policy (`TimeWindow`)."""


@dataclass(frozen=True)
class TimeWindow:
    """The scope with the case time policy, as the Timeline applies it. In a dated range (a
    start or end), a time read as UTC from a zoneless source (`assumed`) is admitted only when
    the policy includes assumed times. With no range, every observation counts."""

    scope: EvidenceScope
    include_assumed: bool = True

    def admits(self, file_id: str, account_ref: str, ts: Timestamp) -> bool:
        dated = self.scope.start is not None or self.scope.end is not None
        if dated and ts.status == "assumed" and not self.include_assumed:
            return False
        return self.scope.admits(file_id, account_ref, ts)


_NONE = ImporterCapability(
    importer="none", reply_ids=False, explicit_recipient=False, conversation_kind=False
)
IMPORTER_CAPABILITIES: dict[str, ImporterCapability] = {
    "discord": ImporterCapability(
        importer="discord",
        reply_ids=True,
        reply_field="reference.messageId",
        explicit_recipient=False,
        conversation_kind=True,
        conversation_kind_field="channel.type",
    ),
    "telegram": ImporterCapability(
        importer="telegram",
        reply_ids=True,
        reply_field="reply_to_message_id",
        explicit_recipient=False,
        conversation_kind=True,
        conversation_kind_field="type",
    ),
    "email": ImporterCapability(
        importer="email",
        reply_ids=True,
        reply_field="In-Reply-To",
        explicit_recipient=True,
        recipient_field="To, Cc, Bcc",
        conversation_kind=False,
    ),
    **{
        name: _NONE.model_copy(update={"importer": name})
        for name in ("whatsapp", "txt", "json", "mapped")
    },
}
"""Per-importer capability, confirmed against each adapter (`ryuzaki_core.ingest.importers`):
only email reads explicit recipients (`To`, `Cc` and, when the stored message has one, `Bcc`),
only Discord `channel.type` and the Telegram export `type` state a conversation kind, and
Discord, Telegram and email carry native reply ids. An importer missing here has no capability."""

_FIELD_ORDER: tuple[RecipientField, ...] = ("To", "Cc", "Bcc")
_TYPE_ORDER = {t: i for i, t in enumerate(EDGE_TYPES)}
_DIRECTION_ORDER: dict[EdgeDirection, int] = {"outgoing": 0, "incoming": 1, "undirected": 2}
_Key = tuple[str, int]  # (file_id, row_index)


def capability(importer: str) -> ImporterCapability:
    return IMPORTER_CAPABILITIES.get(importer) or _NONE.model_copy(update={"importer": importer})


@dataclass(frozen=True)
class SourceEvents:
    """One readable exhibit: its events and the conversation kinds its export states, keyed by
    native conversation id."""

    file_id: str
    importer: str
    events: Sequence[EvidenceEvent]
    conversation_kinds: Mapping[str, ConversationKind] = field(default_factory=dict)
    recipients: Mapping[int, MessageRecipients] = field(default_factory=dict)
    """Row index -> the recipients the message states (only messages with a recipient header)."""


def _support(
    edge_type: EdgeType, cap: ImporterCapability, kinds: set[ConversationKind], has_recipients: bool
) -> EdgeSupport:
    reason: UnavailableReason | None = None
    if edge_type == "recipient":
        if not cap.explicit_recipient:
            reason = "importer_has_no_recipient_field"
        elif not has_recipients:
            reason = "recipients_not_stated"
    elif edge_type == "reply":
        reason = None if cap.reply_ids else "importer_has_no_reply_ids"
    else:
        wanted: ConversationKind = "direct" if edge_type == "direct" else "group"
        if not cap.conversation_kind:
            reason = "importer_has_no_conversation_kind"
        elif not kinds:
            reason = "conversation_kind_unknown"
        elif wanted not in kinds:
            reason = (
                "not_a_direct_conversation" if wanted == "direct" else "not_a_group_conversation"
            )
    return EdgeSupport(
        edge_type=edge_type, status="available" if reason is None else "unavailable", reason=reason
    )


def source_capability(src: SourceEvents) -> SourceCapability:
    cap = capability(src.importer)
    kinds = set(src.conversation_kinds.values()) if cap.conversation_kind else set()
    has_recipients = cap.explicit_recipient and any(r.recipients for r in src.recipients.values())
    return SourceCapability(
        file_id=src.file_id,
        importer=src.importer,
        capability=cap,
        conversation_kinds=tuple(sorted(kinds)),
        support=tuple(_support(t, cap, kinds, has_recipients) for t in EDGE_TYPES),
    )


def unreadable_capability(file_id: str, importer: str) -> SourceCapability:
    return SourceCapability(
        file_id=file_id,
        importer=importer,
        capability=None,
        support=tuple(
            EdgeSupport(edge_type=t, status="unavailable", reason="source_unavailable")
            for t in EDGE_TYPES
        ),
    )


def edge_id(edge_type: EdgeType, source: str, target: str) -> str:
    """Digest of the edge type and its scoped endpoints: directed edges keep their order, a
    co-posting pair is sorted."""
    a, b = sorted((source, target)) if edge_type == "co_post" else (source, target)
    return digest_id({"v": 1, "type": edge_type, "from": a, "to": b})


@dataclass
class _Acc:
    edge_type: EdgeType
    direction: EdgeDirection
    neighbor: str
    counted: list[EvidenceEvent] = field(default_factory=list)
    """Direct messages, reply children, or both accounts' co-posts."""
    parents: list[EvidenceEvent] = field(default_factory=list)
    conversations: dict[str, tuple[list[EvidenceEvent], list[EvidenceEvent]]] = field(
        default_factory=dict
    )
    """Co-posting: conversation ref -> (focus posts, neighbour posts)."""
    header_fields: dict[int, tuple[RecipientField, ...]] = field(default_factory=dict)
    """Recipient edges: message row index -> the header fields listing the recipient."""


@dataclass(frozen=True)
class EgoView:
    """Every edge of one focus account under one scope, with what the payload reports and the
    exact records behind each edge."""

    focus: CommunicationAccount
    sources: tuple[SourceCapability, ...]
    edge_types: tuple[EdgeTypeStatus, ...]
    edges: tuple[CommunicationEdge, ...]
    """Canonical order (`sort_edges(..., "evidence")`)."""
    neighbors: tuple[GraphNeighbor, ...]
    """Every neighbour, ranked (the graph is a prefix)."""
    n_distinct_records: int
    focus_counts: FocusCounts
    replies: ReplyCounts
    direct: DirectCounts
    recipients: RecipientCounts | None
    """None when the focus exhibit's importer reads no recipients (unavailable, not zero)."""
    _accs: Mapping[str, _Acc]
    _scope: TimeWindow

    def records(self, edge: str) -> list[CommunicationRecord]:
        """The distinct records behind an edge (`n_records` of them), in a fixed order: direct
        by time; replies child then its parent, by child time; co-posts by conversation, then
        time."""
        acc = self._accs[edge]
        out: list[CommunicationRecord] = []
        seen: set[_Key] = set()

        def add(
            e: EvidenceEvent,
            role: RecordRole,
            outside: bool = False,
            fields: tuple[RecipientField, ...] = (),
        ) -> None:
            key = (e.ref.file_id, e.ref.row_index)
            if key not in seen:
                seen.add(key)
                out.append(
                    CommunicationRecord(
                        role=role, event=e, outside_scope=outside, header_fields=fields
                    )
                )

        if acc.edge_type in ("direct", "recipient"):
            for e in sorted(acc.counted, key=event_order):
                add(
                    e,
                    "sent" if acc.direction == "outgoing" else "received",
                    fields=acc.header_fields.get(e.ref.row_index, ()),
                )
        elif acc.edge_type == "reply":
            parent_of = {(p.ref.file_id, p.ref.row_index): p for p in acc.parents}
            for child in sorted(acc.counted, key=event_order):
                add(child, "reply_child")
                target = child.reply.target if child.reply is not None else None
                assert target is not None
                parent = parent_of[(target.file_id, target.row_index)]
                add(parent, "reply_parent", not _admitted(self._scope, parent))
        else:
            for conv in sorted(acc.conversations, key=lambda c: _conv_order(acc, c)):
                focus_posts, neighbor_posts = acc.conversations[conv]
                roles: list[tuple[EvidenceEvent, RecordRole]] = [
                    *((x, "focus_post") for x in focus_posts),
                    *((x, "neighbor_post") for x in neighbor_posts),
                ]
                for e, role in sorted(roles, key=lambda p: event_order(p[0])):
                    add(e, role)
        return out

    def conversations(self, edge: str) -> list[CoPostConversation]:
        """Co-posting only: the shared conversations in the drilldown order."""
        acc = self._accs[edge]
        out: list[CoPostConversation] = []
        for conv in sorted(acc.conversations, key=lambda c: _conv_order(acc, c)):
            focus_posts, neighbor_posts = acc.conversations[conv]
            first, last = _bounds([*focus_posts, *neighbor_posts])
            ref = focus_posts[0].conversation
            assert ref is not None
            out.append(
                CoPostConversation(
                    conversation=ref,
                    n_focus_posts=len(focus_posts),
                    n_neighbor_posts=len(neighbor_posts),
                    first_utc=first,
                    last_utc=last,
                )
            )
        return out


_UNDATED_LAST = datetime.max.replace(tzinfo=UTC)


def event_order(e: EvidenceEvent) -> tuple[bool, datetime, int, int]:
    """The evidence order: UTC time (undated last), exhibit number, source ordinal."""
    utc = e.timestamp.utc
    return (utc is None, utc or _UNDATED_LAST, exhibit_number(e.ref.file_id), e.ref.row_index)


def _conv_order(acc: _Acc, conv: str) -> tuple[Any, ...]:
    focus_posts, neighbor_posts = acc.conversations[conv]
    return (min(event_order(e) for e in (*focus_posts, *neighbor_posts)), conv)


def _admitted(scope: TimeWindow, e: EvidenceEvent) -> bool:
    return scope.admits(e.ref.file_id, e.account.account_ref, e.timestamp)


def _bounds(events: Iterable[EvidenceEvent]) -> tuple[datetime | None, datetime | None]:
    times = [e.timestamp.utc for e in events if e.timestamp.utc is not None]
    return (min(times), max(times)) if times else (None, None)


def _account(e: EvidenceEvent) -> CommunicationAccount:
    return CommunicationAccount(
        account=e.account, label=e.account_label, file_id=e.ref.file_id, importer=e.importer
    )


@dataclass(frozen=True)
class _Stats:
    """Time statistics of a list of counted records."""

    first: datetime | None
    last: datetime | None
    n_assumed: int
    n_unknown: int

    @classmethod
    def of(cls, events: Sequence[EvidenceEvent]) -> _Stats:
        first, last = _bounds(events)
        return cls(
            first,
            last,
            sum(e.timestamp.status == "assumed" for e in events),
            sum(e.timestamp.status == "unknown" for e in events),
        )

    def __add__(self, other: _Stats) -> _Stats:
        firsts = [t for t in (self.first, other.first) if t is not None]
        lasts = [t for t in (self.last, other.last) if t is not None]
        return _Stats(
            min(firsts) if firsts else None,
            max(lasts) if lasts else None,
            self.n_assumed + other.n_assumed,
            self.n_unknown + other.n_unknown,
        )


_EMPTY = _Stats(None, None, 0, 0)
_UNIT: dict[EdgeType, CountUnit] = {
    "direct": "message",
    "recipient": "message",
    "reply": "reply_event",
    "co_post": "shared_conversation",
}


def _edge(
    acc: _Acc,
    focus: str,
    neighbor: CommunicationAccount,
    scope: TimeWindow,
    focus_stats: Mapping[str, _Stats],
) -> CommunicationEdge:
    """One edge's counts. Co-posting reads the focus posts' statistics per conversation from
    `focus_stats` (computed once per conversation, not once per neighbour)."""
    them = neighbor.account.account_ref
    src, dst = (them, focus) if acc.direction == "incoming" else (focus, them)
    if acc.edge_type == "co_post":
        stats = _EMPTY
        n_focus = n_neighbor = 0
        for conv, (focus_posts, posts) in acc.conversations.items():
            stats = stats + focus_stats[conv] + _Stats.of(posts)
            n_focus += len(focus_posts)
            n_neighbor += len(posts)
        count, n_records = len(acc.conversations), n_focus + n_neighbor
        posts_focus: int | None = n_focus
        posts_neighbor: int | None = n_neighbor
    else:
        stats = _Stats.of(acc.counted)
        count = len(acc.counted)
        n_records = len({(e.ref.file_id, e.ref.row_index) for e in (*acc.counted, *acc.parents)})
        posts_focus = posts_neighbor = None
    return CommunicationEdge(
        edge_id=edge_id(acc.edge_type, src, dst),
        edge_type=acc.edge_type,
        direction=acc.direction,
        neighbor=neighbor,
        count=count,
        count_unit=_UNIT[acc.edge_type],
        n_records=n_records,
        n_focus_posts=posts_focus,
        n_neighbor_posts=posts_neighbor,
        header_fields=tuple(
            f for f in _FIELD_ORDER if any(f in fs for fs in acc.header_fields.values())
        ),
        n_parents_outside_scope=len(
            {(p.ref.file_id, p.ref.row_index) for p in acc.parents if not _admitted(scope, p)}
        ),
        first_utc=stats.first,
        last_utc=stats.last,
        n_time_assumed=stats.n_assumed,
        n_time_unknown=stats.n_unknown,
    )


def _neighbor_key(a: CommunicationAccount) -> tuple[int, str, str]:
    return (exhibit_number(a.file_id), a.label, a.account.account_ref)


def _edge_tiebreak(e: CommunicationEdge) -> tuple[Any, ...]:
    return (_TYPE_ORDER[e.edge_type], _DIRECTION_ORDER[e.direction], *_neighbor_key(e.neighbor))


def _recent(t: datetime | None) -> tuple[bool, float]:
    return (t is None, -(t.timestamp() if t is not None else 0.0))


_PRIMARY: dict[str, Callable[[CommunicationEdge], tuple[Any, ...]]] = {
    "evidence": lambda _: (),
    "count": lambda e: (-e.count,),
    "recent": lambda e: _recent(e.last_utc),
}


def sort_edges(edges: Iterable[CommunicationEdge], sort: EdgeSort) -> list[CommunicationEdge]:
    """A total, stable table order (see `EdgeSort`)."""
    primary = _PRIMARY[sort]
    return sorted(edges, key=lambda e: (*primary(e), *_edge_tiebreak(e)))


def _rank_key(edges: Sequence[CommunicationEdge]) -> tuple[Any, ...]:
    directed = sum(e.count for e in edges if e.edge_type != "co_post")
    shared = sum(e.count for e in edges if e.edge_type == "co_post")
    last = max((e.last_utc for e in edges if e.last_utc is not None), default=None)
    return (-directed, -shared, *_recent(last), *_neighbor_key(edges[0].neighbor))


def support_of(cap: SourceCapability, edge_type: EdgeType) -> EdgeSupport | None:
    """The exhibit's support for an edge type when available, else None."""
    s = next(x for x in cap.support if x.edge_type == edge_type)
    return s if s.status == "available" else None


@dataclass
class _ReplyTally:
    n_events: int = 0
    n_resolved: int = 0
    n_ambiguous: int = 0
    n_missing: int = 0
    n_self: int = 0
    n_focus_unresolved: int = 0

    def counts(self) -> ReplyCounts:
        return ReplyCounts(
            n_reply_events=self.n_events,
            n_resolved=self.n_resolved,
            n_ambiguous=self.n_ambiguous,
            n_target_missing=self.n_missing,
            n_self_replies=self.n_self,
            n_focus_unresolved=self.n_focus_unresolved,
        )


@dataclass
class _RecipientTally:
    n_focus: int = 0
    n_with: int = 0
    n_unreadable: int = 0
    n_duplicates: int = 0
    n_self: int = 0

    def counts(self) -> RecipientCounts:
        return RecipientCounts(
            n_focus_messages=self.n_focus,
            n_with_recipients=self.n_with,
            n_unreadable_entries=self.n_unreadable,
            n_duplicate_entries=self.n_duplicates,
            n_self_addressed=self.n_self,
        )


class _Builder:
    """Accumulates one focus account's edges (see `ego_view`). `edges` holds the edge types to
    build: requested and producible by the home exhibit."""

    def __init__(
        self, home: SourceEvents, focus_ref: str, scope: TimeWindow, edges: set[EdgeType]
    ) -> None:
        self.home, self.focus_ref, self.scope, self.edges = home, focus_ref, scope, edges
        self.accounts: dict[str, CommunicationAccount] = {}
        for e in home.events:
            if e.account.account_ref not in self.accounts:
                self.accounts[e.account.account_ref] = _account(e)
        self.accs: dict[tuple[EdgeType, EdgeDirection, str], _Acc] = {}
        self.focus_group_posts: dict[str, list[EvidenceEvent]] = {}
        self.replies = _ReplyTally()
        self.n_focus = self.n_focus_assumed = self.n_focus_unknown = 0
        self.n_direct_focus = self.n_unobserved = self.n_conflicting = 0
        self.rcpt = _RecipientTally()
        self.address_refs: dict[str, str] = {}

    def acc(self, t: EdgeType, d: EdgeDirection, neighbor: str) -> _Acc:
        key = (t, d, neighbor)
        a = self.accs.get(key)
        if a is None:
            a = self.accs[key] = _Acc(t, d, neighbor)
        return a

    def reply_pass(self, src: SourceEvents) -> None:
        """Resolution counts for one reply-capable exhibit; reply edges from the home one."""
        t, focus = self.replies, self.focus_ref
        rows: dict[int, EvidenceEvent] | None = None
        build = "reply" in self.edges and src is self.home
        for e in src.events:
            if e.reply is None or not _admitted(self.scope, e):
                continue
            t.n_events += 1
            me = e.account.account_ref
            if e.reply.target is None:
                t.n_ambiguous += e.reply.status == "ambiguous"
                t.n_missing += e.reply.status == "target_missing"
                t.n_focus_unresolved += me == focus
                continue
            t.n_resolved += 1
            if rows is None:
                rows = {x.ref.row_index: x for x in src.events}
            parent = rows[e.reply.target.row_index]
            them = parent.account.account_ref
            if them == me:
                t.n_self += 1
            elif build and focus in (me, them):
                a = (
                    self.acc("reply", "outgoing", them)
                    if me == focus
                    else self.acc("reply", "incoming", me)
                )
                a.counted.append(e)
                a.parents.append(parent)

    def recipient_pass(self) -> None:
        """Explicit recipients from the home exhibit: the focus account's counts always, and
        edges when asked for. A recipient is an exhibit-scoped account from its lowercased
        address (the same key a sender gets), so one who also writes here is that account."""
        focus = self.focus_ref
        for e in self.home.events:
            if not _admitted(self.scope, e):
                continue
            rec = self.home.recipients.get(e.ref.row_index)
            me = e.account.account_ref
            if me == focus:
                self.rcpt.n_focus += 1
                if rec is not None:
                    self.rcpt.n_unreadable += rec.n_unreadable
                    self.rcpt.n_duplicates += rec.n_duplicates
                    self.rcpt.n_with += bool(rec.recipients)
            if rec is None or not rec.recipients:
                continue
            targets: dict[str, set[RecipientField]] = {}
            for r in rec.recipients:
                targets.setdefault(self._address_ref(e, r.address), set()).update(r.fields)
            self.rcpt.n_self += me == focus and me in targets
            if "recipient" not in self.edges:
                continue
            if me == focus:
                for ref, fields in targets.items():
                    if ref != me:
                        self._recipient_edge("outgoing", ref, e, fields)
            elif focus in targets:
                self._recipient_edge("incoming", me, e, targets[focus])

    def _recipient_edge(
        self, direction: EdgeDirection, neighbor: str, e: EvidenceEvent, fields: set[RecipientField]
    ) -> None:
        a = self.acc("recipient", direction, neighbor)
        a.counted.append(e)
        a.header_fields[e.ref.row_index] = tuple(f for f in _FIELD_ORDER if f in fields)

    def _address_ref(self, e: EvidenceEvent, address: str) -> str:
        label = address.casefold()
        ref = self.address_refs.get(label)
        if ref is None:
            account = account_ref(e.ref.case_id, e.ref.file_id, e.ref.file_sha256, label)
            ref = self.address_refs[label] = account.account_ref
            if ref not in self.accounts:
                self.accounts[ref] = CommunicationAccount(
                    account=account, label=label, file_id=e.ref.file_id, importer=e.importer
                )
        return ref

    def conversation_pass(self, kinds: Mapping[str, ConversationKind]) -> None:
        """Focus counts, direct edges and co-posting from the home exhibit."""
        participants, focus_groups = self._focus_pass(kinds)
        self.n_conflicting = sum(len(p) > 2 for p in participants.values())
        groups: dict[str, dict[str, list[EvidenceEvent]]] = {}
        for e in self.home.events:
            kind = kinds.get(e.native_conversation_id or "")
            if kind is None or not _admitted(self.scope, e):
                continue
            if kind == "direct":
                self._direct(e, participants[e.native_conversation_id or ""])
            elif e.conversation is not None and e.conversation.conversation_ref in focus_groups:
                groups.setdefault(e.conversation.conversation_ref, {}).setdefault(
                    e.account.account_ref, []
                ).append(e)
        if "co_post" in self.edges:
            self._co_post(groups)

    def _focus_pass(
        self, kinds: Mapping[str, ConversationKind]
    ) -> tuple[dict[str, set[str]], set[str]]:
        """Observed posters of each direct conversation (whole exhibit, any time), the focus
        account's counts and the group conversations it posted in under the scope."""
        participants: dict[str, set[str]] = {}
        focus_groups: set[str] = set()
        for e in self.home.events:
            kind = kinds.get(e.native_conversation_id or "")
            if kind == "direct":
                participants.setdefault(e.native_conversation_id or "", set()).add(
                    e.account.account_ref
                )
            if e.account.account_ref == self.focus_ref and _admitted(self.scope, e):
                self.n_focus += 1
                self.n_focus_assumed += e.timestamp.status == "assumed"
                self.n_focus_unknown += e.timestamp.status == "unknown"
                if kind == "group" and e.conversation is not None:
                    focus_groups.add(e.conversation.conversation_ref)
        return participants, focus_groups

    def _co_post(self, groups: Mapping[str, Mapping[str, list[EvidenceEvent]]]) -> None:
        """One candidate per other poster of each group conversation the focus posted in."""
        for conv, by_account in groups.items():
            if len(by_account) < 2:  # the focus posted alone: no co-posting
                continue
            focus_posts = by_account[self.focus_ref]
            self.focus_group_posts[conv] = focus_posts
            for ref, posts in by_account.items():
                if ref != self.focus_ref:
                    self.acc("co_post", "undirected", ref).conversations[conv] = (
                        focus_posts,
                        posts,
                    )

    def _direct(self, e: EvidenceEvent, people: set[str]) -> None:
        focus, me = self.focus_ref, e.account.account_ref
        if len(people) > 2 or focus not in people:
            return
        if me == focus:
            self.n_direct_focus += 1
            if len(people) == 1:
                self.n_unobserved += 1
            elif "direct" in self.edges:
                other = next(p for p in people if p != focus)
                self.acc("direct", "outgoing", other).counted.append(e)
        elif "direct" in self.edges:
            self.acc("direct", "incoming", me).counted.append(e)

    def view(
        self,
        sources: tuple[SourceCapability, ...],
        support: Mapping[EdgeType, EdgeSupport],
        requested: set[EdgeType],
    ) -> EgoView:
        focus_stats = {c: _Stats.of(p) for c, p in self.focus_group_posts.items()}
        acc_by_id: dict[str, _Acc] = {}
        by_id: dict[str, CommunicationEdge] = {}
        for a in self.accs.values():
            edge = _edge(a, self.focus_ref, self.accounts[a.neighbor], self.scope, focus_stats)
            by_id[edge.edge_id] = edge
            acc_by_id[edge.edge_id] = a
        edges = sort_edges(by_id.values(), "evidence")
        grouped: dict[str, list[CommunicationEdge]] = {}
        for edge in edges:
            grouped.setdefault(edge.neighbor.account.account_ref, []).append(edge)
        neighbors = tuple(
            GraphNeighbor(rank=i + 1, neighbor=es[0].neighbor, edges=tuple(es))
            for i, es in enumerate(sorted(grouped.values(), key=_rank_key))
        )
        keys: set[_Key] = set()
        for a in acc_by_id.values():
            for x in (*a.counted, *a.parents):
                keys.add((x.ref.file_id, x.ref.row_index))
            for _, posts in a.conversations.values():
                keys.update((x.ref.file_id, x.ref.row_index) for x in posts)
        for posts in self.focus_group_posts.values():
            keys.update((x.ref.file_id, x.ref.row_index) for x in posts)
        return EgoView(
            focus=self.accounts[self.focus_ref],
            sources=sources,
            edge_types=tuple(
                EdgeTypeStatus(
                    edge_type=t,
                    requested=t in requested,
                    status=support[t].status,
                    reason=support[t].reason,
                    n_edges=sum(e.edge_type == t for e in edges),
                )
                for t in EDGE_TYPES
            ),
            edges=tuple(edges),
            neighbors=neighbors,
            n_distinct_records=len(keys),
            focus_counts=FocusCounts(
                n_records=self.n_focus,
                n_time_assumed=self.n_focus_assumed,
                n_time_unknown=self.n_focus_unknown,
            ),
            replies=self.replies.counts(),
            direct=DirectCounts(
                n_focus_messages=self.n_direct_focus,
                n_recipient_unobserved=self.n_unobserved,
                n_conflicting_conversations=self.n_conflicting,
            ),
            recipients=None
            if not capability(self.home.importer).explicit_recipient
            else self.rcpt.counts(),
            _accs=acc_by_id,
            _scope=self.scope,
        )


def ego_view(
    sources: Sequence[SourceEvents],
    unreadable: Sequence[SourceCapability],
    focus_ref: str,
    scope: EvidenceScope,
    edge_types: Iterable[EdgeType],
    include_assumed: bool = True,
) -> EgoView | None:
    """The focus account's edges under `scope` (its `account_refs` must be empty: neighbours
    are other accounts), or None when no readable source has the focus account. `unreadable`
    lists the scoped exhibits that could not be read. Edge types not in `edge_types`, or that
    the focus exhibit cannot produce, have no edges."""
    caps = {s.file_id: source_capability(s) for s in sources}
    home = next(
        (s for s in sources if any(e.account.account_ref == focus_ref for e in s.events)), None
    )
    if home is None:
        return None
    support = {x.edge_type: x for x in caps[home.file_id].support}
    requested = set(edge_types)
    build = {t for t in requested if support[t].status == "available"}
    b = _Builder(home, focus_ref, TimeWindow(scope, include_assumed), build)
    for src in sources:
        if support_of(caps[src.file_id], "reply") is not None:
            b.reply_pass(src)
    if capability(home.importer).explicit_recipient:
        b.recipient_pass()
    kinds = home.conversation_kinds if capability(home.importer).conversation_kind else {}
    b.conversation_pass(kinds)
    all_sources = sorted([*caps.values(), *unreadable], key=lambda s: exhibit_number(s.file_id))
    return b.view(tuple(all_sources), support, requested)
