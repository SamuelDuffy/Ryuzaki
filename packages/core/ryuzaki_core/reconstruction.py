"""Conversation reconstruction (roadmap Phase 08, first slice): pure reconciliation.

Input is metadata of every observed message of the scoped exhibits (no text: the caller passes
an opaque content key and account key per message, computed inside its request and dropped).
Output is the partial chronology of `ryuzaki_core.schemas.reconstruction`.

Rules (each one a refusal to guess):
1. Occurrences join only by an equal native message id inside one grounded namespace, or by an
   active examiner decision. A shared id with different content, time, account or reply target,
   or repeated inside one exhibit, is a `conflict` record: kept, never silently combined.
2. Equal content without a shared proven id is a `PossibleDuplicate`, never joined.
3. A record's time is what its occurrences observed. An undated record is bounded only by the
   nearest dated rows of exports whose dated rows are in time order, each bound cited; bounds
   that disagree are withheld.
4. Replies resolve by native id in the namespace (else by the exhibit's own Phase 01 link). A
   missing target stays missing; nothing is created for it, and a reply the export places in
   another conversation is never resolved inside this one.

Identity rules per format (`read_namespaces`). A namespace is one native conversation, read
from the export itself, whose message ids the export states; equal ids join only inside one:
- `discord` (DiscordChatExporter JSON): the export's `channel.id`. Not grounded when the export
  states no channel id. A reply whose `reference.channelId` names another channel is outside.
- `telegram` (Telegram Desktop single-chat JSON): the export's chat `id`, only for chat types
  whose message ids are numbered per chat (supergroups and channels). In personal chats, basic
  groups, saved messages and bot chats the ids are numbered per exporting account, which the
  export does not state, so equal ids in two exports need not be one message: those exports
  are `no_conversation_id` and join nothing. A reply with `reply_to_peer_id` is outside.
- `email` (.mbox / .eml): the Message-ID header, inside the thread root the message's own
  headers state (the first References id, else In-Reply-To, else its own Message-ID). The
  subject is never used. A message with no Message-ID joins nothing.
- Every other format (WhatsApp text export, Slack, chat text, JSON chat, mapped) gives no
  stable message id the reconstruction accepts: `format_not_supported`, it joins nothing
  across exhibits (equal contents are still listed as possible duplicates).
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from itertools import combinations, pairwise
from typing import Literal

from .ingest.parsers import ParseResult, RawMessage
from .schemas.evidence import (
    EvidenceEvent,
    MessageRef,
    ObservationClass,
    ReplyLink,
    digest_id,
    exhibit_number,
)
from .schemas.reconstruction import (
    NATIVE_ID_MAX,
    ORDER_CONFLICTS_MAX,
    POSSIBLE_DUPLICATES_MAX,
    CheckResult,
    NamespaceState,
    Occurrence,
    OrderConflict,
    PossibleDuplicate,
    ReconstructedRecord,
    ReconstructionCounts,
    ReconstructionDecision,
    RecordCheck,
    RecordKind,
    RecordReply,
    RecordTime,
    SourceOrder,
)

RECONSTRUCTION_REVISION = "2"
"""Bump when a grouping, time, reply or ordering rule changes."""
GROUNDED_FORMATS = ("discord", "telegram", "email")
"""Importers whose export states the conversation its native message ids belong to (see the
module docstring for each rule). Other formats join nothing across exhibits."""
TELEGRAM_CHAT_SCOPED = (
    "private_supergroup",
    "public_supergroup",
    "private_channel",
    "public_channel",
)
"""Telegram export chat types whose message ids are numbered per chat (not per account)."""
EMAIL_NAMESPACE = "email:message-id"
"""The exhibit-level id scope of a grounded email export; each message joins inside its own
thread root (`email:thread:<root>`)."""


@dataclass(frozen=True)
class ObservedMessage:
    """One parsed message as the reconstruction reads it."""

    occurrence: Occurrence
    namespace: str | None
    """The grounded conversation namespace, or None (its native id then joins nothing)."""
    content_key: str
    """Opaque digest of the message content (never returned)."""
    account_key: str
    """Opaque digest of the account's label and native id (never returned)."""
    local_reply: ReplyLink | None = None
    """The Phase 01 projection's reply link inside the exhibit."""
    reply_outside: bool = False
    """The export places this message's reply target in another conversation."""


@dataclass(frozen=True)
class Reconstruction:
    records: tuple[ReconstructedRecord, ...]
    possible_duplicates: tuple[PossibleDuplicate, ...]
    order_conflicts: tuple[OrderConflict, ...]
    source_order: dict[str, SourceOrder]
    counts: ReconstructionCounts


@dataclass(frozen=True)
class Namespaces:
    """How one readable message exhibit's native ids may join (`read_namespaces`)."""

    state: NamespaceState
    namespace: str | None
    """The exhibit's id scope when grounded (`discord:channel:<id>`, `telegram:chat:<id>`,
    `email:message-id`), else None."""
    per_message: tuple[str | None, ...]
    """The namespace each parsed message joins in (None: it joins nothing)."""
    reply_outside: frozenset[str] = frozenset()
    """Native ids of messages whose reply target the export places in another conversation."""

    def namespaces(self) -> set[str]:
        return {n for n in self.per_message if n is not None}


def _payload(data: bytes) -> dict[str, object]:
    try:
        doc = json.loads(data)
    except ValueError:  # includes UnicodeDecodeError and JSONDecodeError
        return {}
    return doc if isinstance(doc, dict) else {}


def _raw_messages(doc: Mapping[str, object]) -> list[dict[str, object]]:
    raw = doc.get("messages")
    return [m for m in raw if isinstance(m, dict)] if isinstance(raw, list) else []


def _one_conversation(parsed: ParseResult) -> str | None:
    """The one conversation id the adapter read from the export (not the fallback to the
    exhibit's own id), else None."""
    convs = {m.conversation_id for m in parsed.messages}
    conv = next(iter(convs)) if len(convs) == 1 else None
    if conv is None or conv == parsed.source_id or len(conv) > NATIVE_ID_MAX:
        return None
    return conv


def _whole(
    state: NamespaceState, ns: str | None, parsed: ParseResult, outside: frozenset[str]
) -> Namespaces:
    return Namespaces(state, ns, (ns,) * len(parsed.messages), outside)


def _discord(parsed: ParseResult, data: bytes) -> Namespaces:
    conv = _one_conversation(parsed)
    if conv is None:
        return _whole("no_conversation_id", None, parsed, frozenset())
    outside = set()
    for m in _raw_messages(_payload(data)):
        ref = m.get("reference")
        chan = ref.get("channelId") if isinstance(ref, dict) else None
        if chan not in (None, "") and str(chan) != conv and m.get("id") is not None:
            outside.add(str(m["id"]))
    return _whole("grounded", f"discord:channel:{conv}", parsed, frozenset(outside))


def _telegram(parsed: ParseResult, data: bytes) -> Namespaces:
    doc = _payload(data)
    conv = _one_conversation(parsed)
    if conv is None or doc.get("type") not in TELEGRAM_CHAT_SCOPED or str(doc.get("id")) != conv:
        return _whole("no_conversation_id", None, parsed, frozenset())
    outside = frozenset(
        str(m["id"])
        for m in _raw_messages(doc)
        if m.get("reply_to_peer_id") not in (None, "") and m.get("id") is not None
    )
    return _whole("grounded", f"telegram:chat:{conv}", parsed, outside)


def _email_thread(m: RawMessage) -> str | None:
    """`email:thread:<root>`, the root the message's own headers state (the first References
    id, else In-Reply-To, else its own Message-ID). The importer's subject fallback is never
    used. None without a Message-ID."""
    if m.source_message_id is None:
        return None
    conv = m.conversation_id
    root = conv if conv is not None and not conv.startswith("subject:") else m.source_message_id
    return f"email:thread:{root}" if len(root) <= NATIVE_ID_MAX else None


def read_namespaces(importer: str, parsed: ParseResult, data: bytes) -> Namespaces:
    """The identity rule of one readable message exhibit (module docstring). `data` is its
    stored bytes, read for the chat type and reply scope only, never for text."""
    if importer == "discord":
        return _discord(parsed, data)
    if importer == "telegram":
        return _telegram(parsed, data)
    if importer == "email":
        per = tuple(_email_thread(m) for m in parsed.messages)
        if not any(per):
            return Namespaces("no_conversation_id", None, per)
        return Namespaces("grounded", EMAIL_NAMESPACE, per)
    return _whole("format_not_supported", None, parsed, frozenset())


def _digest(*parts: str | None) -> str:
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()


def observed_messages(
    parsed: ParseResult, events: Sequence[EvidenceEvent], ns: Namespaces
) -> list[ObservedMessage]:
    """One exhibit's messages (its parse and its Phase 01 events, in source order) as the
    reconstruction reads them. Text is reduced to an opaque digest here and dropped."""
    return [
        ObservedMessage(
            occurrence=Occurrence(
                ref=ev.ref,
                native_message_id=ev.native_message_id,
                account_ref=ev.account.account_ref,
                timestamp=ev.timestamp,
                reply_to=raw.reply_to,
            ),
            namespace=namespace,
            content_key=_digest(raw.text),
            account_key=_digest(raw.speaker, raw.speaker_id),
            local_reply=ev.reply,
            reply_outside=raw.reply_to is not None and raw.source_message_id in ns.reply_outside,
        )
        for raw, ev, namespace in zip(parsed.messages, events, ns.per_message, strict=True)
    ]


def _rkey(r: MessageRef) -> tuple[str, int]:
    return (r.file_id, r.row_index)


def source_orders(msgs: Sequence[ObservedMessage]) -> dict[str, SourceOrder]:
    """Per exhibit: are its dated rows in time order?"""
    times: dict[str, list[tuple[int, datetime]]] = defaultdict(list)
    files: set[str] = set()
    for m in msgs:
        o = m.occurrence
        files.add(o.ref.file_id)
        if o.timestamp.utc is not None:
            times[o.ref.file_id].append((o.ref.row_index, o.timestamp.utc))
    out: dict[str, SourceOrder] = {}
    for f in files:
        seq = [t for _, t in sorted(times[f])]
        if len(seq) < 2:
            out[f] = "undetermined"
        else:
            ok = all(a <= b for a, b in pairwise(seq))
            out[f] = "chronological" if ok else "not_chronological"
    return out


class _Groups:
    """Occurrence groups as rules and decisions build them."""

    def __init__(self, n: int) -> None:
        self.of = list(range(n))
        self.members: dict[int, list[int]] = {i: [i] for i in range(n)}
        self.decisions: dict[int, list[str]] = defaultdict(list)
        self.mark: dict[int, RecordKind] = {}
        self._next = n

    def join(self, idxs: Sequence[int]) -> int:
        gs = sorted({self.of[i] for i in idxs})
        keep = gs[0]
        for g in gs[1:]:
            for i in self.members.pop(g):
                self.of[i] = keep
                self.members[keep].append(i)
            self.decisions[keep] += self.decisions.pop(g, [])
            self.mark.pop(g, None)
        return keep

    def split(self, i: int) -> None:
        """Move occurrence `i` to a group of its own."""
        g = self.of[i]
        if len(self.members[g]) == 1:
            return
        self.members[g].remove(i)
        new = self._next
        self._next += 1
        self.members[new] = [i]
        self.of[i] = new


def _check(values: Sequence[object | None], *, none_blocks: bool = True) -> CheckResult:
    present = [v for v in values if v is not None]
    if (none_blocks and len(present) < len(values)) or len(present) < 2:
        return "not_comparable"
    return "agree" if len(set(present)) == 1 else "differ"


def _checks(ms: Sequence[ObservedMessage]) -> tuple[RecordCheck, ...]:
    if len(ms) < 2:
        return ()
    occ = [m.occurrence for m in ms]
    out = [
        RecordCheck(name="native_id", result=_check([o.native_message_id for o in occ])),
        RecordCheck(name="payload", result=_check([m.content_key for m in ms])),
        RecordCheck(name="time", result=_check([o.timestamp.utc for o in occ], none_blocks=False)),
        RecordCheck(name="account", result=_check([m.account_key for m in ms])),
    ]
    replies = [o.reply_to for o in occ]
    if any(r is not None for r in replies):
        out.append(RecordCheck(name="reply_target", result=_check(replies)))
    files = [o.ref.file_id for o in occ]
    out.append(
        RecordCheck(
            name="one_per_exhibit", result="agree" if len(set(files)) == len(files) else "differ"
        )
    )
    return tuple(out)


def _observed_time(ms: Sequence[ObservedMessage]) -> RecordTime | None:
    stamps = [m.occurrence.timestamp for m in ms if m.occurrence.timestamp.utc is not None]
    if not stamps:
        return None
    lo = min(s.utc for s in stamps if s.utc is not None)
    hi = max(s.utc for s in stamps if s.utc is not None)
    if lo != hi:
        status = "conflicting"
    else:
        status = "explicit" if any(s.status == "explicit" for s in stamps) else "assumed"
    return RecordTime(status=status, earliest=lo, latest=hi, basis="observed")


def _bounded_time(
    ms: Sequence[ObservedMessage],
    rows: Mapping[str, Sequence[ObservedMessage]],
    order: Mapping[str, SourceOrder],
) -> RecordTime:
    after: tuple[datetime, MessageRef] | None = None
    before: tuple[datetime, MessageRef] | None = None
    usable = False
    for m in ms:
        ref = m.occurrence.ref
        if order.get(ref.file_id) != "chronological":
            continue
        usable = True
        seq = rows[ref.file_id]
        pos = next(k for k, x in enumerate(seq) if x.occurrence.ref.row_index == ref.row_index)
        prev = next((x for x in reversed(seq[:pos]) if x.occurrence.timestamp.utc), None)
        nxt = next((x for x in seq[pos + 1 :] if x.occurrence.timestamp.utc), None)
        if prev is not None and prev.occurrence.timestamp.utc is not None:
            t = prev.occurrence.timestamp.utc
            if after is None or t > after[0]:
                after = (t, prev.occurrence.ref)
        if nxt is not None and nxt.occurrence.timestamp.utc is not None:
            t = nxt.occurrence.timestamp.utc
            if before is None or t < before[0]:
                before = (t, nxt.occurrence.ref)
    if not usable:
        return RecordTime(status="unknown", basis="none", withheld="no_chronological_source")
    if after is None and before is None:
        return RecordTime(status="unknown", basis="none", withheld="no_dated_neighbour")
    if after is not None and before is not None and after[0] > before[0]:
        return RecordTime(status="unknown", basis="none", withheld="bounds_disagree")
    cited = tuple(x[1] for x in (after, before) if x is not None)
    return RecordTime(
        status="bounded",
        earliest=None if after is None else after[0],
        latest=None if before is None else before[0],
        basis="source_order",
        cited=cited,
    )


def _anchor(t: RecordTime) -> datetime | None:
    return t.earliest if t.earliest is not None else t.latest


Distinct = list[tuple[frozenset[tuple[str, int]], str]]
_CLASSES: dict[RecordKind, ObservationClass] = {
    "single": "observed_fact",
    "combined": "derived_measurement",
    "conflict": "derived_measurement",
    "examiner_combined": "examiner_assertion",
    "examiner_split": "examiner_assertion",
}


@dataclass
class _Draft:
    gid: int
    ms: list[ObservedMessage]
    kind: RecordKind
    checks: tuple[RecordCheck, ...]
    time: RecordTime
    record_id: str

    def first_pos(self) -> tuple[int, int]:
        r = self.ms[0].occurrence.ref
        return (exhibit_number(r.file_id), r.row_index)


def _group(
    msgs: Sequence[ObservedMessage], decisions: Sequence[ReconstructionDecision]
) -> tuple[_Groups, Distinct]:
    """Join equal native ids per grounded namespace, then apply active decisions in audit
    order. Returns the groups and the occurrence sets the examiner declared distinct."""
    at = {_rkey(m.occurrence.ref): i for i, m in enumerate(msgs)}
    g = _Groups(len(msgs))
    by_id: dict[tuple[str, str], list[int]] = defaultdict(list)
    for i, m in enumerate(msgs):
        if m.namespace is not None and m.occurrence.native_message_id is not None:
            by_id[(m.namespace, m.occurrence.native_message_id)].append(i)
    for idxs in by_id.values():
        if len(idxs) > 1:
            g.join(idxs)
    distinct: Distinct = []
    for dec in sorted(decisions, key=lambda x: x.declared_seq):
        idxs = [at[k] for k in (_rkey(r) for r in dec.refs) if k in at]
        if dec.state != "active" or len(idxs) < 2:
            continue
        if dec.kind == "same_record":
            keep = g.join(idxs)
            g.decisions[keep].append(dec.decision_id)
            g.mark[keep] = "examiner_combined"
            continue
        distinct.append((frozenset(_rkey(msgs[i].occurrence.ref) for i in idxs), dec.decision_id))
        was_joined = [len(g.members[g.of[i]]) > 1 for i in idxs]
        for i in idxs:
            g.split(i)
        # What is left of a split group stays as the rules group it. Occurrences that were
        # already apart stay `single`; the decision then only settles a possible duplicate.
        for i, joined in zip(idxs, was_joined, strict=True):
            if joined:
                g.decisions[g.of[i]].append(dec.decision_id)
                g.mark[g.of[i]] = "examiner_split"
    return g, distinct


def _kind(g: _Groups, gid: int, n: int, checks: Sequence[RecordCheck]) -> RecordKind:
    mark = g.mark.get(gid)
    if mark is not None and g.decisions.get(gid):
        return mark
    if n == 1:
        return "single"
    return "conflict" if any(c.result == "differ" for c in checks) else "combined"


def _drafts(msgs: Sequence[ObservedMessage], g: _Groups) -> list[_Draft]:
    """The records in chronological order: dated (observed or bounded) by time, then undated,
    ties in exhibit and row order."""
    order = source_orders(msgs)
    rows: dict[str, list[ObservedMessage]] = defaultdict(list)
    for m in msgs:
        rows[m.occurrence.ref.file_id].append(m)
    drafts = []
    for gid, idxs in g.members.items():
        ms = [msgs[i] for i in sorted(idxs)]
        checks = _checks(ms)
        time = _observed_time(ms) or _bounded_time(ms, rows, order)
        rid = digest_id(sorted([m.occurrence.ref.model_dump(mode="json") for m in ms], key=str))
        drafts.append(_Draft(gid, ms, _kind(g, gid, len(ms), checks), checks, time, rid))
    dated = [(a, d) for d in drafts if (a := _anchor(d.time)) is not None]
    dated.sort(key=lambda x: (x[0], x[1].first_pos()))
    undated = sorted((d for d in drafts if _anchor(d.time) is None), key=_Draft.first_pos)
    return [d for _, d in dated] + undated


def _namespace_of(ms: Sequence[ObservedMessage]) -> str | None:
    ns = {m.namespace for m in ms}
    return next(iter(ns)) if len(ns) == 1 else None


def _after(reply: RecordTime, target: RecordTime) -> bool | None:
    """Whether the reply is dated after its target; None when either time is not observed."""
    if reply.basis != "observed" or target.basis != "observed":
        return None
    assert reply.earliest and reply.latest and target.earliest and target.latest
    if reply.earliest >= target.latest:
        return True
    return False if reply.latest < target.earliest else None


@dataclass
class _Replies:
    """Reply resolution over the grouped records."""

    msgs: Sequence[ObservedMessage]
    g: _Groups
    by_gid: dict[int, _Draft]

    def __post_init__(self) -> None:
        self.at = {_rkey(m.occurrence.ref): i for i, m in enumerate(self.msgs)}
        self.by_nsid: dict[tuple[str, str], set[int]] = defaultdict(set)
        for i, m in enumerate(self.msgs):
            if m.namespace is not None and m.occurrence.native_message_id is not None:
                self.by_nsid[(m.namespace, m.occurrence.native_message_id)].add(self.g.of[i])

    def _local_targets(self, replying: Sequence[ObservedMessage], target: str) -> set[int]:
        out: set[int] = set()
        for m in replying:
            link = m.local_reply
            if link is None or link.native_target_id != target:
                continue
            if link.status == "ambiguous":
                out.update({-1, -2})  # several candidates: never pick one
            elif link.target is not None and _rkey(link.target) in self.at:
                out.add(self.g.of[self.at[_rkey(link.target)]])
        return out

    def of(self, d: _Draft) -> RecordReply | None:
        replying = [m for m in d.ms if m.occurrence.reply_to is not None]
        if not replying:
            return None
        target = min(m.occurrence.reply_to for m in replying if m.occurrence.reply_to)
        cited = [m.occurrence.ref for m in replying if m.occurrence.reply_to == target]
        if any(m.reply_outside for m in replying if m.occurrence.reply_to == target):
            # The export places the target in another conversation: never resolved here.
            return RecordReply(
                native_target_id=target,
                status="target_missing",
                observation_class="observed_fact",
                cited=tuple(cited),
            )
        ns = _namespace_of(replying)
        targets = (
            self.by_nsid.get((ns, target), set())
            if ns is not None
            else self._local_targets(replying, target)
        )
        if len(targets) != 1 or next(iter(targets)) not in self.by_gid:
            return RecordReply(
                native_target_id=target,
                status="ambiguous" if targets else "target_missing",
                observation_class="observed_fact",
                cited=tuple(cited),
            )
        t = self.by_gid[next(iter(targets))]
        files = {r.file_id for r in cited}
        same = any(m.occurrence.ref.file_id in files for m in t.ms)
        return RecordReply(
            native_target_id=target,
            status="resolved_same_exhibit" if same else "resolved_across_exhibits",
            target_record_id=t.record_id,
            observation_class="observed_fact" if same else "derived_measurement",
            cited=(*cited, *(m.occurrence.ref for m in t.ms)),
            target_conflicting=t.kind == "conflict",
            after_target=_after(d.time, t.time),
        )


def _relation(
    prev: RecordTime | None, cur: RecordTime
) -> Literal["determined", "overlaps", "first"]:
    if prev is None:
        return "first"
    if prev.latest is not None and cur.earliest is not None and prev.latest < cur.earliest:
        return "determined"
    return "overlaps"


def _counts(
    n_obs: int,
    records: Sequence[ReconstructedRecord],
    dups: Sequence[PossibleDuplicate],
    conflicts: Sequence[OrderConflict],
) -> ReconstructionCounts:
    def n(pred: Callable[[ReconstructedRecord], bool]) -> int:
        return sum(1 for r in records if pred(r))

    def reply(status: str) -> Callable[[ReconstructedRecord], bool]:
        return lambda r: r.reply is not None and r.reply.status == status

    return ReconstructionCounts(
        n_observations=n_obs,
        n_records=len(records),
        n_single=n(lambda r: r.kind == "single"),
        n_combined=n(lambda r: r.kind == "combined"),
        n_conflict=n(lambda r: r.kind == "conflict"),
        n_examiner=n(lambda r: r.kind.startswith("examiner")),
        n_possible_duplicates=len(dups),
        n_order_conflicts=len(conflicts),
        n_time_unknown=n(lambda r: r.time.status == "unknown"),
        n_time_bounded=n(lambda r: r.time.status == "bounded"),
        n_replies=n(lambda r: r.reply is not None),
        n_replies_across=n(reply("resolved_across_exhibits")),
        n_replies_missing=n(reply("target_missing")),
    )


def reconstruct(
    msgs: Sequence[ObservedMessage],
    decisions: Sequence[ReconstructionDecision],
    sources: Mapping[str, tuple[str, ...]],
) -> Reconstruction:
    """The partial chronology of `msgs` (any order), with `decisions` applied in audit order
    (stale ones are skipped) and ER09 `sources` per exhibit."""
    msgs = sorted(
        msgs, key=lambda m: (exhibit_number(m.occurrence.ref.file_id), m.occurrence.ref.row_index)
    )
    g, distinct = _group(msgs, decisions)
    ordered = _drafts(msgs, g)
    replies = _Replies(msgs, g, {d.gid: d for d in ordered})
    records: list[ReconstructedRecord] = []
    prev: RecordTime | None = None
    for pos, d in enumerate(ordered):
        exhibits = tuple(sorted({m.occurrence.ref.file_id for m in d.ms}, key=exhibit_number))
        srcs = {s for f in exhibits for s in sources.get(f, (f,))}
        examiner = d.kind.startswith("examiner")
        records.append(
            ReconstructedRecord(
                record_id=d.record_id,
                position=pos,
                kind=d.kind,
                observation_class=_CLASSES[d.kind],
                namespace=_namespace_of(d.ms),
                native_message_id=_one({m.occurrence.native_message_id for m in d.ms}),
                occurrences=tuple(m.occurrence for m in d.ms),
                checks=d.checks,
                exhibits=exhibits,
                sources=tuple(sorted(srcs, key=exhibit_number)),
                time=d.time,
                order_after_previous=_relation(prev, d.time),
                reply=replies.of(d),
                decision_ids=tuple(g.decisions.get(d.gid, ())) if examiner else (),
            )
        )
        prev = d.time
    dups = _possible_duplicates(msgs, g, {d.gid: d.record_id for d in ordered}, distinct)
    conflicts = _order_conflicts(records)
    return Reconstruction(
        records=tuple(records),
        possible_duplicates=tuple(dups[:POSSIBLE_DUPLICATES_MAX]),
        order_conflicts=tuple(conflicts[:ORDER_CONFLICTS_MAX]),
        source_order=source_orders(msgs),
        counts=_counts(len(msgs), records, dups, conflicts),
    )


def _one(values: set[str | None]) -> str | None:
    return next(iter(values)) if len(values) == 1 else None


def _possible_duplicates(
    msgs: Sequence[ObservedMessage],
    g: _Groups,
    rec_of_gid_ids: Mapping[int, str],
    distinct: Distinct,
) -> list[PossibleDuplicate]:
    by_key: dict[tuple[str, str], list[int]] = defaultdict(list)
    for i, m in enumerate(msgs):
        by_key[(m.content_key, m.account_key)].append(i)
    out: list[PossibleDuplicate] = []
    for idxs in by_key.values():
        gids = {g.of[i] for i in idxs}
        files = {msgs[i].occurrence.ref.file_id for i in idxs}
        if len(gids) < 2 or len(files) < 2:
            continue
        refs = tuple(msgs[i].occurrence.ref for i in idxs)
        keys = frozenset(_rkey(r) for r in refs)
        covering = [did for ks, did in distinct if keys <= ks]
        record_ids = tuple(sorted({rec_of_gid_ids[x] for x in gids}))
        out.append(
            PossibleDuplicate(
                group_id=digest_id(sorted(keys)),
                record_ids=record_ids,
                refs=refs,
                reason="same_content_no_shared_id",
                status="examiner_distinct" if covering else "unresolved",
                decision_ids=tuple(covering),
            )
        )
    out.sort(key=lambda p: (exhibit_number(p.refs[0].file_id), p.refs[0].row_index))
    return out


def _order_conflicts(records: Sequence[ReconstructedRecord]) -> list[OrderConflict]:
    """Adjacent inversions: records in two exhibits whose relative row order differs."""
    row: dict[str, dict[str, int]] = defaultdict(dict)
    for r in records:
        for o in r.occurrences:
            cur = row[o.ref.file_id].get(r.record_id)
            if cur is None or o.ref.row_index < cur:
                row[o.ref.file_id][r.record_id] = o.ref.row_index
    out: list[OrderConflict] = []
    for e1, e2 in combinations(sorted(row, key=exhibit_number), 2):
        common = sorted(set(row[e1]) & set(row[e2]), key=lambda rid: row[e1][rid])
        for a, b in pairwise(common):
            if row[e2][a] > row[e2][b]:
                out.append(OrderConflict(record_a=a, record_b=b, a_first_in=e1, b_first_in=e2))
                if len(out) >= ORDER_CONFLICTS_MAX:
                    return out
    return out
