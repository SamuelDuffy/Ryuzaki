"""Context views (review platform RP06): message threads with attachments, and case-local
contact and call records. Metadata only, never message text.

- `POST /v1/cases/{case_id}/context/thread {ref, snapshot_id}`: the selected message's thread
  inside its exhibit (`message_thread`, `observed_fact`).
  - Email: the messages the importer files under one thread key. A key that is another
    message's native id (the References root) is that message's thread too, so a root with no
    References joins its replies; a root id several messages hold brings in each of them,
    marked `duplicate`.
  - Chat exports: the messages joined to the selected one by resolved native reply ids.
  - Each item keeps its Phase 01 `ReplyLink` (a `target_missing` reply is a missing parent),
    lists its resolved children, the Phase 05 recipients an email states and its attachments.
- `GET /v1/cases/{case_id}/context/contacts`: exhibit-scoped contacts and explicit calls of
  the scoped exhibits (`case_contacts`, `observed_fact`).

Every link resolves by native id inside the exhibit; a name never links records, and no
contact or account is merged across exhibits (`textstyle_core.schemas.context`). The ref
checks follow RP01's order: other case 422, exhibit gone 409, other revision 409, unreadable
409, not a message exhibit 422, unknown row 404.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Annotated, Any

from fastapi import Query, Response
from textstyle_core.ingest import PARSER_VERSION
from textstyle_core.ingest.context_readers import (
    CONTEXT_IMPORTERS,
    CONTEXT_READER_VERSION,
    ExhibitContext,
    SourceAttachment,
    SourceCall,
    SourceRecord,
    read_context,
)
from textstyle_core.ingest.importers import account_labels
from textstyle_core.ingest.parsers import MessageRecipients, ParseError
from textstyle_core.ingest.projection import PROJECTION_REVISION, account_ref
from textstyle_core.relationships import capability
from textstyle_core.schemas import AnalysisResult, CaseSnapshot, EvidenceEvent, EvidenceScope
from textstyle_core.schemas.context import (
    THREAD_ITEMS_MAX,
    AttachmentEntry,
    CallRecord,
    ContactAmbiguity,
    ContactRecord,
    ContactsPayload,
    ContactsResult,
    ExhibitContextSupport,
    NativeIdStatus,
    ThreadBasis,
    ThreadItem,
    ThreadPayload,
    ThreadRecipient,
    ThreadResult,
    UnsupportedField,
)
from textstyle_core.schemas.evidence import (
    DIGEST_ID_PATTERN,
    AccountRef,
    CoverageCount,
    MessageRef,
    Timestamp,
    digest_id,
    exhibit_number,
)

from .audit import canonical, sha256_hex
from .cases import CaseIdPath, CaseStore, Store, _get, artifact_entries, cases_router
from .errors import ApiError, error_responses
from .evidence_events import _Loaded, _snapshot_changed, _sort_key, _status, load_scope
from .evidence_events import resolve_scope as _resolve_scope
from .routes import Svc
from .timeline import FileIds, _cached_load
from .transport_context import CaseContactsResponse, CaseThreadResponse, ThreadRequest

THREAD_FEATURE = "message_thread"
CONTACTS_FEATURE = "case_contacts"
CONTEXT_REVISION = "1"
"""Bump when a thread, link or contact rule changes."""

Snapshot = Annotated[
    str | None,
    Query(pattern=DIGEST_ID_PATTERN, description="The snapshot being read (409 if it changed)."),
]


def _config() -> str:
    return sha256_hex(
        canonical(
            {
                "context": CONTEXT_REVISION,
                "context_reader": CONTEXT_READER_VERSION,
                "projection": PROJECTION_REVISION,
                "parser_version": PARSER_VERSION,
            }
        )
    )


# -- one exhibit's context --------------------------------------------------------------------


@dataclass
class _Exhibit:
    """One readable exhibit: its events, Phase 05 recipients and serialized context."""

    case_id: str
    loaded: _Loaded
    context: ExhibitContext | None
    unreadable: bool = False
    by_native: dict[str, list[int]] = field(default_factory=dict)
    conversations: set[str] = field(default_factory=set)

    def __post_init__(self) -> None:
        for e in self.loaded.events:
            if e.native_message_id is not None:
                self.by_native.setdefault(e.native_message_id, []).append(e.ref.row_index)
            if e.native_conversation_id is not None:
                self.conversations.add(e.native_conversation_id)

    @property
    def file_id(self) -> str:
        return self.loaded.source.file_id

    @property
    def importer(self) -> str:
        return self.loaded.source.importer

    def ref(self, row: int) -> MessageRef:
        return next(e.ref for e in self.loaded.events if e.ref.row_index == row)


def _exhibit(store: CaseStore, case_id: str, loaded: _Loaded) -> _Exhibit:
    src = loaded.source
    if src.importer not in CONTEXT_IMPORTERS:
        return _Exhibit(case_id, loaded, None)
    try:
        data = store.file_bytes(case_id, src.file_id)
    except OSError:
        data = None
    if data is None or sha256_hex(data) != src.file_sha256:
        return _Exhibit(case_id, loaded, None, unreadable=True)
    try:
        return _Exhibit(case_id, loaded, read_context(src.importer, data, source_id=src.file_id))
    except ParseError:
        return _Exhibit(case_id, loaded, None, unreadable=True)


def _support(x: _Exhibit) -> ExhibitContextSupport:
    has = x.context is not None
    chat = has and x.importer != "email"
    return ExhibitContextSupport(
        file_id=x.file_id,
        importer=x.importer,
        attachments="available" if has else "unsupported_by_reader",
        calls="available" if chat else "unsupported_by_reader",
        native_user_ids="available" if chat else "unsupported_by_reader",
        recipients="available"
        if capability(x.importer).explicit_recipient
        else "unsupported_by_reader",
    )


def _unsupported(x: _Exhibit) -> tuple[UnsupportedField, ...]:
    if x.context is None:
        return ()
    return tuple(
        UnsupportedField(file_id=x.file_id, name=n, n_records=c) for n, c in x.context.unsupported
    )


def _attachment(x: _Exhibit, rec: SourceRecord, a: SourceAttachment) -> AttachmentEntry:
    """An attachment linked to its parent by the parent record's native id, inside the exhibit."""
    src = x.loaded.source
    found = x.by_native.get(rec.native_id, []) if rec.native_id is not None else []
    link = (
        "parent_id_absent"
        if rec.native_id is None
        else "linked"
        if len(found) == 1
        else "parent_ambiguous"
        if found
        else "parent_not_imported"
    )
    return AttachmentEntry(
        attachment_id=digest_id(
            {
                "case": x.case_id,
                "file": src.file_id,
                "sha": src.file_sha256,
                "kind": "attachment",
                "item": rec.item,
                "ordinal": a.ordinal,
            }
        ),
        file_id=src.file_id,
        source_item=rec.item,
        ordinal=a.ordinal,
        basis=a.basis,
        parent_native_id=rec.native_id,
        link=link,
        parent=x.ref(found[0]) if link == "linked" else None,
        n_candidates=len(found),
        filename=a.filename,
        media_type=a.media_type,
        content=a.content,
        n_bytes=a.n_bytes,
        sha256=a.sha256,
    )


def _attachments(x: _Exhibit) -> list[tuple[SourceRecord, AttachmentEntry]]:
    if x.context is None:
        return []
    return [(r, _attachment(x, r, a)) for r in x.context.records for a in r.attachments]


# -- threads ----------------------------------------------------------------------------------


def _email_key(x: _Exhibit, conv: str | None, native: str | None) -> str | None:
    """The thread key: the importer's conversation id, or the record's own native id when that
    id is another message's conversation (the References root)."""
    if native is not None and native in x.conversations:
        return native
    return conv


def _email_members(x: _Exhibit, focus: EvidenceEvent) -> set[int]:
    key = _email_key(x, focus.native_conversation_id, focus.native_message_id)
    if key is None:
        return {focus.ref.row_index}
    return {
        e.ref.row_index
        for e in x.loaded.events
        if _email_key(x, e.native_conversation_id, e.native_message_id) == key
    }


def _parents(events: Iterable[EvidenceEvent]) -> dict[int, int]:
    return {
        e.ref.row_index: e.reply.target.row_index
        for e in events
        if e.reply is not None and e.reply.target is not None
    }


def _reply_members(parents: Mapping[int, int], focus: int) -> set[int]:
    links: dict[int, set[int]] = defaultdict(set)
    for child, parent in parents.items():
        links[child].add(parent)
        links[parent].add(child)
    seen, todo = {focus}, [focus]
    while todo:
        for n in links[todo.pop()] - seen:
            seen.add(n)
            todo.append(n)
    return seen


def _depth(row: int, parents: Mapping[int, int], members: set[int]) -> int:
    depth, seen = 0, {row}
    while (p := parents.get(row)) is not None and p in members and p not in seen:
        depth, row = depth + 1, p
        seen.add(p)
    return depth


def _recipients(
    x: _Exhibit, rec: MessageRecipients | None, e: EvidenceEvent
) -> tuple[ThreadRecipient, ...] | None:
    if rec is None:
        return None
    return tuple(
        ThreadRecipient(
            account=account_ref(e.ref.case_id, x.file_id, e.ref.file_sha256, r.address.casefold()),
            address=r.address,
            fields=r.fields,
            display_name=r.display_name,
        )
        for r in rec.recipients
    )


def _native_status(x: _Exhibit, native: str | None) -> NativeIdStatus:
    if native is None:
        return "absent"
    return "duplicate" if len(x.by_native.get(native, [])) > 1 else "unique"


def _window(ordered: Sequence[EvidenceEvent], focus_row: int) -> Sequence[EvidenceEvent]:
    if len(ordered) <= THREAD_ITEMS_MAX:
        return ordered
    at = next(i for i, e in enumerate(ordered) if e.ref.row_index == focus_row)
    start = max(0, min(at - THREAD_ITEMS_MAX // 2, len(ordered) - THREAD_ITEMS_MAX))
    return ordered[start : start + THREAD_ITEMS_MAX]


def _in_thread(x: _Exhibit, rec: SourceRecord, members: set[int], email_key: str | None) -> bool:
    """Whether an unlinked attachment's record belongs to this thread, by native ids only."""
    if x.importer == "email":
        return email_key is not None and _email_key(x, rec.conversation_id, rec.native_id) == (
            email_key
        )
    own = x.by_native.get(rec.native_id or "", [])
    parent = x.by_native.get(rec.reply_to or "", [])
    return any(r in members for r in own) or (len(parent) == 1 and parent[0] in members)


def _thread_items(
    x: _Exhibit,
    shown: Sequence[EvidenceEvent],
    members: set[int],
    parents: Mapping[int, int],
    linked: Mapping[int, list[AttachmentEntry]],
    focus_row: int,
) -> tuple[ThreadItem, ...]:
    children: dict[int, list[MessageRef]] = defaultdict(list)
    for e in sorted(x.loaded.events, key=_sort_key):
        p = parents.get(e.ref.row_index)
        if p is not None:
            children[p].append(e.ref)
    recips = dict(x.loaded.recipients)
    items = []
    for e in shown:
        row = e.ref.row_index
        rec = recips.get(row)
        items.append(
            ThreadItem(
                ref=e.ref,
                account=e.account,
                account_label=e.account_label,
                timestamp=e.timestamp,
                native_message_id=e.native_message_id,
                native_id_status=_native_status(x, e.native_message_id),
                reply=e.reply,
                children=tuple(children[row]),
                depth=_depth(row, parents, members),
                selected=row == focus_row,
                recipients=_recipients(x, rec, e),
                n_unreadable_recipients=rec.n_unreadable if rec is not None else 0,
                attachments=tuple(linked.get(row, ())),
            )
        )
    return tuple(items)


def build_thread(x: _Exhibit, focus: EvidenceEvent) -> ThreadPayload:
    parents = _parents(x.loaded.events)
    email_key = None
    basis: ThreadBasis
    if x.importer == "email":
        email_key = _email_key(x, focus.native_conversation_id, focus.native_message_id)
        members = _email_members(x, focus)
        basis = "email_thread" if email_key is not None else "single_message"
    else:
        members = _reply_members(parents, focus.ref.row_index)
        basis = "reply_links" if len(members) > 1 else "single_message"
    ordered = sorted((e for e in x.loaded.events if e.ref.row_index in members), key=_sort_key)
    linked: dict[int, list[AttachmentEntry]] = defaultdict(list)
    unlinked: list[AttachmentEntry] = []
    for rec, a in _attachments(x):
        if a.parent is not None:
            linked[a.parent.row_index].append(a)
        elif _in_thread(x, rec, members, email_key):
            unlinked.append(a)
    shown = _window(ordered, focus.ref.row_index)
    replies = [e.reply for e in ordered if e.reply is not None]
    return ThreadPayload(
        focus=focus.ref,
        namespace=f"exhibit:{x.file_id}",
        basis=basis,
        native_conversation_id=focus.native_conversation_id,
        items=_thread_items(x, shown, members, parents, linked, focus.ref.row_index),
        n_items=len(ordered),
        n_missing_parents=sum(r.status == "target_missing" for r in replies),
        n_ambiguous_parents=sum(r.status == "ambiguous" for r in replies),
        unlinked_attachments=tuple(unlinked),
        support=_support(x),
        unsupported_fields=_unsupported(x),
    )


def _focus(
    svc: Svc, store: CaseStore, case: dict[str, Any], ref: MessageRef
) -> tuple[_Loaded, EvidenceEvent]:
    """RP01's ref check order, then the focus event (module docstring)."""
    if ref.case_id != case["case_id"]:
        raise ApiError(422, "ref_other_case", "The reference belongs to another case.")
    f = next((x for x in case["files"] if x["file_id"] == ref.file_id), None)
    if f is None:
        if any(a["file_id"] == ref.file_id for a in artifact_entries(case)):
            raise ApiError(422, "locator_unsupported", "Only a message has a thread.")
        raise ApiError(409, "source_deleted", "The referenced exhibit is no longer in the case.")
    loaded = _cached_load(svc, store, case["case_id"], f)
    src = loaded.source
    if (ref.file_sha256, ref.parse_revision) != (src.file_sha256, src.parse_revision):
        raise ApiError(
            409,
            "revision_incompatible",
            "The reference names another revision of this exhibit (its bytes or reading differ).",
        )
    if loaded.problem is not None:
        raise ApiError(
            409, "source_unavailable", f"The referenced exhibit can't be read ({loaded.problem})."
        )
    event = next((e for e in loaded.events if e.ref.row_index == ref.row_index), None)
    if event is None:
        raise ApiError(404, "ref_not_found", "No message has that reference.")
    return loaded, event


def _seal_thread(snapshot: CaseSnapshot, x: _Exhibit, payload: ThreadPayload) -> AnalysisResult:
    n_attachments = sum(len(i.attachments) for i in payload.items)
    return ThreadResult.seal(
        feature=THREAD_FEATURE,
        feature_revision=CONTEXT_REVISION,
        case_id=snapshot.case_id,
        snapshot_id=snapshot.snapshot_id,
        scope=EvidenceScope(
            case_id=snapshot.case_id, snapshot_id=snapshot.snapshot_id, file_ids=(x.file_id,)
        ),
        config_sha256=_config(),
        status="partial" if x.unreadable else "ready",
        reasons=("context_unreadable",) if x.unreadable else (),
        observation_class="observed_fact",
        coverage=(
            CoverageCount(name="thread_messages", count=payload.n_items, unit="messages"),
            CoverageCount(
                name="thread_messages_listed",
                count=len(payload.items),
                unit="messages",
                denominator=payload.n_items,
                denominator_name="thread_messages",
            ),
            CoverageCount(name="attachments_linked", count=n_attachments, unit="attachments"),
            CoverageCount(
                name="attachments_unlinked",
                count=len(payload.unlinked_attachments),
                unit="attachments",
            ),
        ),
        evidence_refs=tuple(i.ref for i in payload.items),
        payload=payload,
    )


@cases_router.post(
    "/{case_id}/context/thread",
    response_model=CaseThreadResponse,
    responses=error_responses(400, 404, 409, 422),
    summary="The selected message's thread in its exhibit: replies, recipients, attachments",
)
def case_thread(
    case_id: CaseIdPath, body: ThreadRequest, response: Response, svc: Svc, store: Store
) -> CaseThreadResponse:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    snapshot, _ = _resolve_scope(case, None, None, None, start=None, end=None, undated="include")
    if body.ref.case_id == case_id and body.snapshot_id != snapshot.snapshot_id:
        raise _snapshot_changed()
    loaded, focus = _focus(svc, store, case, body.ref)
    x = _exhibit(store, case_id, loaded)
    payload = build_thread(x, focus)
    return CaseThreadResponse(
        snapshot=snapshot, sources=[_status(loaded)], result=_seal_thread(snapshot, x, payload)
    )


# -- contacts and calls -----------------------------------------------------------------------


@dataclass
class _Contact:
    label: str
    account: AccountRef
    display_names: set[str] = field(default_factory=set)
    native_ids: set[str] = field(default_factory=set)
    n: dict[str, int] = field(default_factory=lambda: defaultdict(int))

    def names(self) -> set[str]:
        return {self.label.casefold(), *(d.casefold() for d in self.display_names)}


def _senders(x: _Exhibit) -> dict[tuple[str, str | None], tuple[str, AccountRef]]:
    """(name as written, native user id) of each context-reader sender -> the Phase 01 account
    (label, ref) it is: the imported account of the message with its native message id, else
    the importer's own rule (`account_labels`, and the native id in `account_ref`), so a
    sender seen only in calls or service records gets the ref its messages would have."""
    src = x.loaded.source
    recs = [s for s in (x.context.records if x.context is not None else ()) if s.sender_label]
    labels = account_labels((str(s.sender_label), s.sender_native_id) for s in recs)
    by_row = {e.ref.row_index: e for e in x.loaded.events}
    out: dict[tuple[str, str | None], tuple[str, AccountRef]] = {}
    for s in recs:
        key = (str(s.sender_label), s.sender_native_id)
        rows = x.by_native.get(s.native_id, []) if s.native_id is not None else []
        e = by_row.get(rows[0]) if len(rows) == 1 else None
        if e is not None:
            out[key] = (e.account_label, e.account)
        elif key not in out:
            name, native = key
            label = name if native is None else labels.get((name, native), name)
            account = account_ref(x.case_id, src.file_id, src.file_sha256, label, native)
            out[key] = (label, account)
    return out


def _gather(x: _Exhibit) -> dict[str, _Contact]:
    """Contacts keyed by the exhibit-scoped account ref (Phase 01 senders, Phase 05
    recipients, context-reader senders and callers). An account is never split or joined; a
    sender's name as written is kept as a display name when its label carries an id suffix."""
    src = x.loaded.source
    found: dict[str, _Contact] = {}

    def get(label: str, account: AccountRef | None = None) -> _Contact:
        if account is None:
            account = account_ref(x.case_id, src.file_id, src.file_sha256, label)
        return found.setdefault(account.account_ref, _Contact(label, account))

    for e in x.loaded.events:
        get(e.account_label, e.account).n["sent"] += 1
    for _, rec in x.loaded.recipients:
        for r in rec.recipients:
            c = get(r.address.casefold())
            if r.display_name:
                c.display_names.add(r.display_name)
            for f in r.fields:
                c.n[f] += 1
    _add_senders(x, get)
    return found


def _add_senders(x: _Exhibit, get: Callable[[str, AccountRef], _Contact]) -> None:
    senders = _senders(x)
    for s in x.context.records if x.context is not None else ():
        if not s.sender_label:
            continue
        c = get(*senders[(s.sender_label, s.sender_native_id)])
        if s.sender_native_id is not None:
            c.native_ids.add(s.sender_native_id)
        if s.sender_display_name:
            c.display_names.add(s.sender_display_name)
        if s.sender_label != c.label:
            c.display_names.add(s.sender_label)
        if s.call is not None:
            c.n["calls"] += 1


def _ambiguity(c: _Contact, shared: Mapping[str, set[str]]) -> tuple[ContactAmbiguity, ...]:
    out: list[ContactAmbiguity] = []
    if len(c.native_ids) > 1:
        out.append("name_has_several_native_ids")
    if any(len(shared[d.casefold()]) > 1 for d in c.display_names):
        out.append("display_name_shared")
    return tuple(out)


def _contacts(exhibits: Sequence[_Exhibit]) -> tuple[ContactRecord, ...]:
    per = [(x, _gather(x)) for x in exhibits]
    where: dict[str, set[str]] = defaultdict(set)
    for x, found in per:
        for c in found.values():
            for name in c.names():
                where[name].add(x.file_id)
    out = []
    for x, found in per:
        shared: dict[str, set[str]] = defaultdict(set)
        for c in found.values():
            for d in c.display_names:
                shared[d.casefold()].add(c.label)
        src = x.loaded.source
        for c in sorted(found.values(), key=lambda c: (c.label, c.account.account_ref)):
            account = c.account
            elsewhere = set().union(*(where[n] for n in c.names())) - {src.file_id}
            out.append(
                ContactRecord(
                    contact_id=digest_id({"kind": "contact", "account": account.account_ref}),
                    file_id=src.file_id,
                    namespace=account.namespace,
                    importer=src.importer,
                    account=account,
                    label=c.label,
                    display_names=tuple(sorted(c.display_names)),
                    native_ids=tuple(sorted(c.native_ids)),
                    ambiguity=_ambiguity(c, shared),
                    n_sent=c.n["sent"],
                    n_to=c.n["To"],
                    n_cc=c.n["Cc"],
                    n_bcc=c.n["Bcc"],
                    n_calls=c.n["calls"],
                    same_label_elsewhere=tuple(sorted(elsewhere, key=exhibit_number)),
                )
            )
    return tuple(out)


def _call_time(call: SourceCall) -> Timestamp:
    if call.time is None:
        return Timestamp(
            utc=None, status="unknown", reason="unreadable" if call.time_basis else "absent"
        )
    if call.time_basis == "zoneless":
        return Timestamp(utc=call.time, status="assumed", reason="zoneless_read_as_utc")
    return Timestamp(utc=call.time, status="explicit")


def _calls(exhibits: Sequence[_Exhibit], case_id: str) -> tuple[CallRecord, ...]:
    out = []
    for x in exhibits:
        src = x.loaded.source
        senders = _senders(x)
        for s in x.context.records if x.context is not None else ():
            if s.call is None:
                continue
            caller = senders[(s.sender_label, s.sender_native_id)] if s.sender_label else None
            out.append(
                CallRecord(
                    call_id=digest_id(
                        {
                            "case": case_id,
                            "file": src.file_id,
                            "sha": src.file_sha256,
                            "kind": "call",
                            "item": s.item,
                        }
                    ),
                    file_id=src.file_id,
                    source_item=s.item,
                    basis=s.call.basis,
                    native_id=s.native_id,
                    native_time=s.call.native_time,
                    timestamp=_call_time(s.call),
                    caller=None if caller is None else caller[1],
                    caller_label=None if caller is None else caller[0],
                    duration_s=s.call.duration_s,
                    outcome=s.call.outcome,
                    ended_native_time=s.call.ended_native_time,
                )
            )
    return tuple(out)


@cases_router.get(
    "/{case_id}/context/contacts",
    response_model=CaseContactsResponse,
    responses=error_responses(400, 404, 409, 422),
    summary="Exhibit-scoped contact records and explicit calls (never merged, no message text)",
)
def case_contacts(
    case_id: CaseIdPath,
    response: Response,
    svc: Svc,
    store: Store,
    file_id: FileIds = None,
    snapshot_id: Snapshot = None,
) -> CaseContactsResponse:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    snapshot, scope = _resolve_scope(
        case, snapshot_id, file_id, None, start=None, end=None, undated="include"
    )
    loaded, available = load_scope(svc, store, case, scope, _cached_load)
    exhibits = [_exhibit(store, case_id, x) for x in available]
    reasons = []
    if len(loaded) > len(available):
        reasons.append("source_unavailable")
    if any(x.unreadable for x in exhibits):
        reasons.append("context_unreadable")
    contacts = _contacts(exhibits)
    calls = _calls(exhibits, case_id)
    payload = ContactsPayload(
        contacts=contacts,
        calls=calls,
        support=tuple(_support(x) for x in exhibits),
        unsupported_fields=tuple(u for x in exhibits for u in _unsupported(x)),
    )
    result = ContactsResult.seal(
        feature=CONTACTS_FEATURE,
        feature_revision=CONTEXT_REVISION,
        case_id=case_id,
        snapshot_id=snapshot.snapshot_id,
        scope=scope,
        config_sha256=_config(),
        status="partial" if reasons else "ready",
        reasons=tuple(reasons),
        observation_class="observed_fact",
        coverage=(
            CoverageCount(name="contacts", count=len(contacts), unit="contacts"),
            CoverageCount(name="calls", count=len(calls), unit="calls"),
            CoverageCount(name="exhibits", count=len(exhibits), unit="exhibits"),
        ),
        payload=payload,
    )
    return CaseContactsResponse(
        snapshot=snapshot, sources=[_status(x) for x in loaded], result=result
    )
