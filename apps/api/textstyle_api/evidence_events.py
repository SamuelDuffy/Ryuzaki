"""Case evidence events and the audited message view (roadmap Phase 01 foundation).

- `GET /v1/cases/{case_id}/evidence/events`: bounded metadata pages (no message text) over a
  normalized `EvidenceScope` of the case's current snapshot. The projection is rebuilt from the
  case's own bytes on each request through the same parse path as the case file preview
  (`routes._parse`, with the approved mapping read from the saved exhibit), so nothing derived
  is stored. Order is UTC time (undated last), exhibit number, then source ordinal; the cursor
  names the snapshot, the scope digest and which sources were readable, so a changed case,
  query or source availability never continues a page.
- `POST /v1/cases/{case_id}/evidence/message-view`: the text of one message named by a
  `MessageRef`. The ref must belong to this case and to the exhibit's exact bytes and parse
  revision. The viewing is recorded (`content_viewed`, ids, hashes and the ref's row only)
  before any text is returned, and the response is `no-store`.

Errors use the repository envelope with fixed codes; no label, text or query value is echoed.
"""

from __future__ import annotations

import base64
import binascii
import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Any, cast, get_args

from fastapi import Query, Response
from pydantic import ValidationError
from textstyle_core.ingest import PARSER_VERSION, ParseResult, artifact_readers
from textstyle_core.ingest.parsers import MessageRecipients
from textstyle_core.ingest.projection import (
    PROJECTION_REVISION,
    coverage_counts,
    parse_revision,
    project_events,
)
from textstyle_core.schemas import (
    AnalysisResult,
    CaseSnapshot,
    EvidenceEvent,
    EvidenceScope,
    SnapshotSource,
    UndatedPolicy,
)
from textstyle_core.schemas.evidence import (
    DIGEST_ID_PATTERN,
    SCOPE_ACCOUNTS_MAX,
    SCOPE_FILES_MAX,
    exhibit_number,
)
from textstyle_core.schemas.relationships import ConversationKind

from .audit import canonical, sha256_hex
from .cases import CaseIdPath, CaseStore, Store, _get, artifact_entries, cases_router
from .errors import ApiError, error_responses
from .routes import Services, Svc, _parse
from .transport import (
    EVIDENCE_PAGE_MAX,
    EVIDENCE_VIEW_MAX_CHARS,
    ChatFormat,
    EvidenceEventsPage,
    EvidenceMessageView,
    EvidenceMessageViewRequest,
    EvidenceSourceProblem,
    EvidenceSourceStatus,
    FieldMapping,
)

COVERAGE_FEATURE = "import_coverage"
_CURSOR_VERSION = 1
_UNDATED_LAST = datetime.max.replace(tzinfo=UTC)


# -- snapshot ---------------------------------------------------------------------------------


def _importer(f: dict[str, Any]) -> str:
    """The format the case reads the exhibit as: `mapped` with an approved mapping, else the
    format its preview recorded when it was added."""
    return "mapped" if f.get("mapping") is not None else str(f["preview"]["format"])


def snapshot_source(f: dict[str, Any]) -> SnapshotSource:
    importer = _importer(f)
    raw = f.get("mapping")
    mapping_sha256 = None if raw is None else sha256_hex(canonical(raw))
    return SnapshotSource(
        file_id=f["file_id"],
        file_sha256=f["preview"]["sha256"],
        importer=importer,
        parse_revision=parse_revision(importer, mapping_sha256),
        mapping_sha256=mapping_sha256,
    )


def artifact_source(entry: dict[str, Any]) -> SnapshotSource:
    """A non-message exhibit (RP01): `importer` is the reader, `mapping_sha256` the digest of
    the examiner's declaration (its field mapping), and the revision the reader's."""
    reader = artifact_readers.READERS[entry["reader"]]
    raw = entry.get("declaration")
    declaration_sha256 = None if raw is None else sha256_hex(canonical(raw))
    return SnapshotSource(
        file_id=entry["file_id"],
        file_sha256=entry["sha256"],
        importer=reader.name,
        parse_revision=artifact_readers.parse_revision(reader, declaration_sha256),
        mapping_sha256=declaration_sha256,
    )


def case_snapshot(case: dict[str, Any]) -> CaseSnapshot:
    """The base snapshot: every exhibit as the case recorded it, message or not (RP01: one
    snapshot). A message-only case has the same snapshot as before RP01. Notes, tags, names,
    links and comparisons are not consumed, so editing them keeps the snapshot."""
    return CaseSnapshot.build(
        case["case_id"],
        [snapshot_source(f) for f in case["files"]]
        + [artifact_source(a) for a in artifact_entries(case)],
    )


# -- loading one exhibit ----------------------------------------------------------------------


@dataclass(frozen=True)
class _Loaded:
    source: SnapshotSource
    problem: EvidenceSourceProblem | None = None
    data: bytes = b""
    parsed: ParseResult | None = None
    events: tuple[EvidenceEvent, ...] = ()
    n_unparsed: int = 0
    """Source rows the importer could not read or skipped (`ParseResult.n_unparsed_lines`)."""
    conversation_kinds: tuple[tuple[str, ConversationKind], ...] = ()
    """(native conversation id, kind) the export states explicitly, sorted (Phase 05)."""
    recipients: tuple[tuple[int, MessageRecipients], ...] = ()
    """(row index, recipients) of messages with a recipient header (Phase 05, email only)."""


def message_recipients(parsed: ParseResult) -> tuple[tuple[int, MessageRecipients], ...]:
    """Row index -> the recipients the message states (only messages with a recipient header)."""
    return tuple((m.index, m.recipients) for m in parsed.messages if m.recipients is not None)


def conversation_kinds(parsed: ParseResult) -> tuple[tuple[str, ConversationKind], ...]:
    """The kind each conversation's export states; a conversation whose messages disagree (or
    state none) has no kind."""
    seen: dict[str, set[ConversationKind | None]] = {}
    for m in parsed.messages:
        if m.conversation_id is not None:
            seen.setdefault(m.conversation_id, set()).add(m.conversation_kind)
    return tuple(
        sorted(
            (conv, kind)
            for conv, kinds in seen.items()
            if len(kinds) == 1 and (kind := next(iter(kinds))) is not None
        )
    )


def _load(svc: Services, store: CaseStore, case_id: str, f: dict[str, Any]) -> _Loaded:
    """One exhibit's events from its kept bytes, or why they can't be read."""
    src = snapshot_source(f)
    try:
        data = store.file_bytes(case_id, src.file_id)
    except OSError:  # permissions or I/O: unavailable, never a server error
        return _Loaded(src, "source_inaccessible")
    if data is None:
        return _Loaded(src, "source_missing")
    if sha256_hex(data) != src.file_sha256:
        return _Loaded(src, "source_changed")
    importer = src.importer
    if importer not in get_args(ChatFormat):
        return _Loaded(src, "source_unreadable")
    raw = f.get("mapping")
    try:
        mapping = None if raw is None else FieldMapping.model_validate(raw)
        parsed = _parse(svc, data, cast(ChatFormat, importer), src.file_id, mapping)
    except (ApiError, ValidationError):
        return _Loaded(src, "source_unreadable")
    try:
        events = project_events(
            parsed,
            case_id=case_id,
            file_id=src.file_id,
            file_sha256=src.file_sha256,
            importer=importer,
            revision=src.parse_revision,
        )
    except ValidationError:  # metadata the importer accepts but the event contract refuses
        return _Loaded(src, "source_unreadable")
    return _Loaded(
        src,
        None,
        data,
        parsed,
        events,
        parsed.n_unparsed_lines,
        conversation_kinds(parsed),
        message_recipients(parsed),
    )


def _status(loaded: _Loaded) -> EvidenceSourceStatus:
    if loaded.problem is not None:
        return EvidenceSourceStatus(
            file_id=loaded.source.file_id, status="unavailable", reason=loaded.problem
        )
    return EvidenceSourceStatus(
        file_id=loaded.source.file_id, status="available", n_events=len(loaded.events)
    )


# -- cursor -----------------------------------------------------------------------------------


def _availability(loaded: list[_Loaded]) -> str:
    """Which selected sources were readable (and why not): the offsets of a cursor count only
    the events of available sources, so a cursor is only valid while this is unchanged."""
    return sha256_hex(canonical([[x.source.file_id, x.problem] for x in loaded]))[:32]


def _encode_cursor(snapshot_id: str, scope_digest: str, availability: str, position: int) -> str:
    body = canonical(
        {
            "v": _CURSOR_VERSION,
            "s": snapshot_id,
            "q": scope_digest,
            "a": availability,
            "p": position,
        }
    )
    return base64.urlsafe_b64encode(body.encode()).decode().rstrip("=")


def _decode_cursor(cursor: str) -> tuple[str, str, str | None, int]:
    """The cursor's snapshot, scope digest, source availability (None in a cursor made before
    availability was bound: it never matches, so it gives 409) and offset."""
    try:
        body = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
        if not isinstance(body, dict) or body.get("v") != _CURSOR_VERSION:
            raise ValueError
        s, q, a, p = body["s"], body["q"], body.get("a"), body["p"]
        if not (isinstance(s, str) and isinstance(q, str) and isinstance(p, int) and p >= 0):
            raise ValueError
        if a is not None and not isinstance(a, str):
            raise ValueError
    except (ValueError, KeyError, binascii.Error, UnicodeDecodeError):
        raise ApiError(400, "invalid_cursor", "The page cursor is not valid.") from None
    return s, q, a, p


def _sort_key(e: EvidenceEvent) -> tuple[bool, datetime, int, int]:
    utc = e.timestamp.utc
    return (utc is None, utc or _UNDATED_LAST, exhibit_number(e.ref.file_id), e.ref.row_index)


def _snapshot_changed() -> ApiError:
    return ApiError(
        409,
        "snapshot_changed",
        "The case's sources changed since this snapshot: open the evidence again.",
    )


def resolve_scope(
    case: dict[str, Any],
    snapshot_id: str | None,
    file_id: list[str] | None,
    account_ref: list[str] | None,
    *,
    start: datetime | None,
    end: datetime | None,
    undated: UndatedPolicy,
) -> tuple[CaseSnapshot, EvidenceScope]:
    """The case's current snapshot and the normalized scope of a query (400/409/422 errors)."""
    snapshot = case_snapshot(case)
    if snapshot_id is not None and snapshot_id != snapshot.snapshot_id:
        raise _snapshot_changed()
    if len(file_id or []) > SCOPE_FILES_MAX or len(account_ref or []) > SCOPE_ACCOUNTS_MAX:
        raise ApiError(400, "scope_too_large", "Too many exhibits or accounts in one scope.")
    try:
        scope = EvidenceScope(
            case_id=case["case_id"],
            snapshot_id=snapshot.snapshot_id,
            file_ids=tuple(file_id or ()),
            account_refs=tuple(account_ref or ()),
            start=start,
            end=end,
            undated=undated,
        )
    except ValidationError as e:
        loc = ".".join(str(p) for p in e.errors()[0]["loc"]) if e.errors() else "scope"
        raise ApiError(400, "invalid_scope", f"The evidence scope is not valid ({loc}).") from None
    known = {s.file_id for s in snapshot.sources}
    if any(f not in known for f in scope.file_ids):
        raise ApiError(422, "unknown_file", "A selected exhibit is not a file of this case.")
    return snapshot, scope


def cursor_position(cursor: str, snapshot_id: str, query_digest: str) -> tuple[int, str | None]:
    """The offset a cursor names, if it was issued for this snapshot and this exact query, and
    the source availability it was issued under (checked by `check_availability`)."""
    c_snapshot, c_scope, c_availability, position = _decode_cursor(cursor)
    if c_snapshot != snapshot_id:
        raise _snapshot_changed()
    if c_scope != query_digest:
        raise ApiError(400, "cursor_mismatch", "The cursor belongs to another selection.")
    return position, c_availability


def check_availability(
    loaded: list[_Loaded], cursor: str | None, c_availability: str | None
) -> str:
    """The current source availability; 409 if a cursor was issued under a different one (a
    source became unreadable or readable again: its offset would skip or repeat events)."""
    availability = _availability(loaded)
    if cursor is not None and c_availability != availability:
        raise _snapshot_changed()
    return availability


Loader = Callable[[Services, CaseStore, str, dict[str, Any]], _Loaded]


def load_scope(
    svc: Services,
    store: CaseStore,
    case: dict[str, Any],
    scope: EvidenceScope,
    loader: Loader | None = None,
) -> tuple[list[_Loaded], list[_Loaded]]:
    """The scoped message exhibits (all, then the readable ones), in exhibit order. 409 when
    none can be read; 422 when a selected account is not in the (fully readable) exhibits.
    Non-message exhibits (RP01) are never loaded here: a scope naming one is valid and it
    contributes no events, so an image never makes a message module partial."""
    load = loader or _load
    scoped_files = [
        f for f in case["files"] if not scope.file_ids or f["file_id"] in scope.file_ids
    ]
    loaded = sorted(
        (load(svc, store, case["case_id"], f) for f in scoped_files),
        key=lambda x: exhibit_number(x.source.file_id),
    )
    available = [x for x in loaded if x.problem is None]
    if loaded and not available:
        raise ApiError(
            409,
            "source_unavailable",
            "No selected exhibit can be read: "
            + ", ".join(sorted({str(x.problem) for x in loaded}))
            + ".",
        )
    accounts = {e.account.account_ref for x in available for e in x.events}
    if len(available) == len(loaded) and any(a not in accounts for a in scope.account_refs):
        raise ApiError(422, "unknown_account_ref", "A selected account is not in these exhibits.")
    return loaded, available


def scoped_events(available: list[_Loaded], scope: EvidenceScope) -> list[EvidenceEvent]:
    """The readable exhibits' events the scope admits, in the evidence order."""
    return sorted(
        (
            e
            for x in available
            for e in x.events
            if scope.admits(e.ref.file_id, e.account.account_ref, e.timestamp)
        ),
        key=_sort_key,
    )


def coverage_result(
    snapshot: CaseSnapshot,
    scope: EvidenceScope,
    loaded: list[_Loaded],
    available: list[_Loaded],
    in_scope: list[EvidenceEvent],
) -> AnalysisResult:
    """`import_coverage` over a whole scope: observed facts, `partial` when a source is
    unreadable."""
    unavailable = len(loaded) - len(available)
    return AnalysisResult.seal(
        feature=COVERAGE_FEATURE,
        feature_revision=PROJECTION_REVISION,
        case_id=snapshot.case_id,
        snapshot_id=snapshot.snapshot_id,
        scope=scope,
        config_sha256=sha256_hex(
            canonical({"parser_version": PARSER_VERSION, "projection": PROJECTION_REVISION})
        ),
        status="partial" if unavailable else "ready",
        reasons=("source_unavailable",) if unavailable else (),
        observation_class="observed_fact",
        coverage=coverage_counts(in_scope, (x.n_unparsed for x in available)),
    )


# -- routes -----------------------------------------------------------------------------------


@cases_router.get(
    "/{case_id}/evidence/events",
    response_model=EvidenceEventsPage,
    responses=error_responses(400, 404, 409, 422),
    summary="A bounded page of the case's evidence events (metadata only, never message text)",
)
def evidence_events(
    case_id: CaseIdPath,
    response: Response,
    svc: Svc,
    store: Store,
    file_id: Annotated[
        list[str] | None, Query(description="Exhibits to include (repeat); omit for all.")
    ] = None,
    account_ref: Annotated[
        list[str] | None, Query(description="Account refs to include (repeat); omit for all.")
    ] = None,
    start: Annotated[
        datetime | None, Query(description="Inclusive UTC start (needs an offset).")
    ] = None,
    end: Annotated[
        datetime | None, Query(description="Exclusive UTC end (needs an offset).")
    ] = None,
    undated: Annotated[
        UndatedPolicy, Query(description="Undated events: include, exclude, or only them.")
    ] = "include",
    limit: Annotated[int, Query(ge=1, le=EVIDENCE_PAGE_MAX)] = 50,
    cursor: Annotated[str | None, Query(max_length=400)] = None,
    snapshot_id: Annotated[
        str | None,
        Query(
            pattern=DIGEST_ID_PATTERN,
            description="The snapshot the caller is reading; 409 snapshot_changed if the case's "
            "sources changed since.",
        ),
    ] = None,
) -> EvidenceEventsPage:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    snapshot, scope = resolve_scope(
        case, snapshot_id, file_id, account_ref, start=start, end=end, undated=undated
    )
    position = 0
    c_availability: str | None = None
    if cursor is not None:
        position, c_availability = cursor_position(cursor, snapshot.snapshot_id, scope.digest())
    loaded, available = load_scope(svc, store, case, scope)
    availability = check_availability(loaded, cursor, c_availability)

    in_scope = scoped_events(available, scope)
    page = in_scope[position : position + limit]
    end_pos = position + len(page)
    return EvidenceEventsPage(
        snapshot=snapshot,
        scope=scope,
        sources=[_status(x) for x in loaded],
        events=page,
        n_events_in_scope=len(in_scope),
        next_cursor=_encode_cursor(snapshot.snapshot_id, scope.digest(), availability, end_pos)
        if end_pos < len(in_scope)
        else None,
        coverage=coverage_result(snapshot, scope, loaded, available, in_scope),
    )


@cases_router.post(
    "/{case_id}/evidence/message-view",
    response_model=EvidenceMessageView,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="One message's text by its evidence ref (recorded as viewed before it is returned)",
)
def view_evidence_message(
    case_id: CaseIdPath,
    body: EvidenceMessageViewRequest,
    response: Response,
    svc: Svc,
    store: Store,
) -> EvidenceMessageView:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    ref = body.ref
    if ref.case_id != case_id:
        raise ApiError(422, "ref_other_case", "The reference belongs to another case.")
    f = next((x for x in case["files"] if x["file_id"] == ref.file_id), None)
    if f is None:
        raise ApiError(
            409, "source_unavailable", "The referenced exhibit is no longer in the case."
        )
    src = snapshot_source(f)
    if (ref.file_sha256, ref.parse_revision) != (src.file_sha256, src.parse_revision):
        raise ApiError(
            409,
            "revision_incompatible",
            "The reference names another revision of this exhibit (its bytes or parse differ).",
        )
    loaded = _load(svc, store, case_id, f)
    if loaded.problem is not None or loaded.parsed is None:
        raise ApiError(
            409, "source_unavailable", f"The referenced exhibit can't be read ({loaded.problem})."
        )
    event = next((e for e in loaded.events if e.ref.row_index == ref.row_index), None)
    raw = next((m for m in loaded.parsed.messages if m.index == ref.row_index), None)
    if event is None or raw is None:
        raise ApiError(404, "ref_not_found", "No message has that reference.")
    # Recorded before the text is returned: no unrecorded viewing (500 and no text on failure).
    store.record_view(
        case_id,
        ref.file_id,
        loaded.data,
        "evidence_message",
        1,
        account=raw.speaker,
        ref=(ref.parse_revision, ref.row_index),
    )
    return EvidenceMessageView(
        event=event,
        view_sha256=sha256_hex(raw.text),
        text=raw.text[:EVIDENCE_VIEW_MAX_CHARS],
        truncated=len(raw.text) > EVIDENCE_VIEW_MAX_CHARS,
    )
