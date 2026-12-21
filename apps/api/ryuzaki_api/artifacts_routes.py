"""The universal artifact table and the audited artifact content (review platform RP03).

- `GET /v1/cases/{case_id}/artifacts`: bounded metadata pages over every exhibit of the case
  (messages, device-log records, images, unsupported files) in the one case snapshot. The scope
  is the Phase 01 `EvidenceScope` plus kinds and field filters (`ArtifactScope`, own digest).
  A message row carries exactly the `/evidence/events` event, in the same relative order. A
  non-message row's time is placed by `ryuzaki_core.artifact_times` (RP11): an image's EXIF
  time (read by the `image_png` reader, the reading its manifest `time` capability states) with
  its offset is explicit, a device-local record time is assumed (read as UTC, as a
  zoneless message time is), a device counter is native only. Rows with no UTC time (undated
  messages, native-only device times, images without a readable EXIF time, unsupported files)
  are kept in the undated group, last. Facets count the whole scope. The cursor is the events
  route's (snapshot, scope digest, source availability), so a changed case, query or
  availability never continues a page.
- `POST /v1/cases/{case_id}/artifacts/content`: an image's original bytes (PNG or JPEG only),
  or a WAV recording's original bytes (BT03, the whole exhibit, never re-encoded), recorded as
  viewed (`content_viewed`, kind `artifact_image` / `artifact_audio`) before they are
  returned, sent `no-store`, `nosniff` and `CSP: sandbox`.
- `POST /v1/cases/{case_id}/artifacts/view`: the audited view of a record (its cells, kind
  `artifact_record`) or of a message (delegated unchanged to the Phase 01 message view).

Every ref goes through `case_manifest.resolve_ref` (fixed check order and codes). Nothing here
logs or echoes a filename, cell, label or text.
"""

from __future__ import annotations

import csv
import io
import re
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Annotated, Any, cast, get_args

from fastapi import Query, Response
from ryuzaki_core.artifact_times import (
    ARTIFACT_TIME_REVISION,
    PlacedTime,
    image_time,
    location_time,
    record_time,
)
from ryuzaki_core.ingest.artifact_readers import ARTIFACT_PROJECTION_REVISION, PNG_SIGNATURE
from ryuzaki_core.ingest.projection import PROJECTION_REVISION
from ryuzaki_core.schemas import (
    AnalysisResult,
    CaseSnapshot,
    EvidenceEvent,
    UndatedPolicy,
)
from ryuzaki_core.schemas.artifacts import (
    ArtifactKind,
    ArtifactRef,
    FieldCapability,
    FieldName,
    ImageLocator,
    MessageLocator,
    PageLocator,
    RecordLocator,
    WholeLocator,
)
from ryuzaki_core.schemas.clocks import DeviceLogDeclaration
from ryuzaki_core.schemas.evidence import (
    DIGEST_ID_PATTERN,
    CoverageCount,
    digest_id,
    exhibit_number,
)
from ryuzaki_core.schemas.file_checks import FileCheckFilter

from . import artifact_cache
from .audit import canonical, sha256_hex
from .case_manifest import (
    ExhibitRead,
    _message_fields,
    artifact_key,
    read_artifact_exhibit,
    resolve_ref,
    unit_native_id,
)
from .cases import CaseIdPath, CaseStore, Store, _audit_failed, _get, artifact_entries, cases_router
from .entities import mention_rows
from .errors import ApiError, error_responses
from .evidence_events import (
    _encode_cursor,
    _Loaded,
    check_availability,
    coverage_result,
    cursor_position,
    resolve_scope,
    scoped_events,
    view_evidence_message,
)
from .file_checks import file_check_filter
from .review_store import ReviewFilter, ReviewView, review_facets, review_view
from .routes import Services, Svc
from .timeline import _cached_load
from .transport import EvidenceMessageViewRequest
from .transport_artifacts import (
    ARTIFACT_PAGE_MAX,
    RECORD_CELL_MAX_CHARS,
    RECORD_CELLS_MAX,
    ArtifactContentRequest,
    ArtifactExhibitCount,
    ArtifactFacets,
    ArtifactKindCount,
    ArtifactRecordView,
    ArtifactRow,
    ArtifactScope,
    ArtifactSourceStatus,
    ArtifactsPage,
    ArtifactTimeCount,
    ArtifactTimeStatus,
    ArtifactView,
    ArtifactViewRequest,
    RecordCell,
)
from .transport_documents import DocumentUnitInfo
from .transport_entities import MENTION_FILTER_PATTERN
from .transport_review import ReviewFacets, ReviewStateFilter

if TYPE_CHECKING:
    from .search import SearchPageFilter

COVERAGE_FEATURE = "artifact_coverage"
FIELDS: tuple[FieldName, ...] = get_args(FieldName)
KINDS: tuple[ArtifactKind, ...] = get_args(ArtifactKind)
_UNDATED_LAST = datetime.max.replace(tzinfo=UTC)
_IMAGE_TYPES = ((PNG_SIGNATURE, "image/png"), (b"\xff\xd8\xff", "image/jpeg"))


@dataclass(frozen=True)
class _Exhibit:
    """One scoped exhibit as read now: its status, its rows (before scope filters) and its
    loaded form for the cursor's availability check."""

    status: ArtifactSourceStatus
    loaded: _Loaded
    rows: tuple[ArtifactRow, ...] = ()
    events: tuple[EvidenceEvent, ...] = ()


# -- rows -------------------------------------------------------------------------------------


def _field_split(
    caps: Iterable[FieldCapability], provided: set[str]
) -> tuple[tuple[FieldName, ...], tuple[FieldName, ...]]:
    """(missing, unsupported) of one row: unsupported = the reader can't read the field;
    missing = it can (or it is not established) but this row has none."""
    unsupported = {c.name for c in caps if c.status == "unsupported_by_reader"}
    return (
        tuple(f for f in FIELDS if f not in unsupported and f not in provided),
        tuple(f for f in FIELDS if f in unsupported),
    )


def _id_status(native: str | None, counts: Counter[str]) -> Any:
    if native is None:
        return "absent"
    return "duplicate" if counts[native] > 1 else "unique"


def _message_rows(events: tuple[EvidenceEvent, ...]) -> tuple[ArtifactRow, ...]:
    caps = _message_fields(events)
    ids = Counter(e.native_message_id for e in events if e.native_message_id is not None)
    out = []
    for e in events:
        provided = {"account", "text"}
        if e.timestamp.status != "unknown":
            provided.add("time")
        if e.conversation is not None:
            provided.add("conversation")
        if e.native_message_id is not None:
            provided.add("native_id")
        if e.reply is not None:
            provided.add("reply")
        missing, unsupported = _field_split(caps, provided)
        ref = ArtifactRef.from_message_ref(e.ref)
        ts = e.timestamp
        status: ArtifactTimeStatus = (
            ts.status if ts.status != "unknown" else cast(ArtifactTimeStatus, ts.reason)
        )
        out.append(
            ArtifactRow(
                ref=ref,
                artifact_id=ref.artifact_id(),
                kind="message",
                timestamp=ts,
                time_status=status,
                account=e.account,
                account_label=e.account_label,
                native_id=e.native_message_id,
                native_id_status=_id_status(e.native_message_id, ids),
                missing=missing,
                unsupported=unsupported,
                file_sha256=e.ref.file_sha256,
                event=e,
            )
        )
    return tuple(out)


def _time_status(placed: PlacedTime, none: ArtifactTimeStatus) -> ArtifactTimeStatus:
    """A placed time's status; `none` when it has no calendar time."""
    ts = placed.timestamp
    if ts is None:
        return none
    return ts.status if ts.status != "unknown" else cast(ArtifactTimeStatus, ts.reason)


def _artifact_exhibit(store: CaseStore, case: dict[str, Any], entry: dict[str, Any]) -> _Exhibit:
    read = read_artifact_exhibit(store, case["case_id"], entry)
    x = read.exhibit
    src = x.source
    base = {
        "file_id": src.file_id,
        "kind": x.artifact_kind,
        "filename": str(entry.get("filename") or ""),
    }
    if x.state not in ("readable", "unsupported"):
        problem = cast(Any, x.state)
        return _Exhibit(
            ArtifactSourceStatus(**base, status="unavailable", reason=x.state),
            _Loaded(src, problem),
        )
    # The rows are kept with the (hash-checked) read they come from: perf-artifacts-search.
    key = ("artifact-rows", *artifact_key(case["case_id"], entry))
    rows = artifact_cache.derived(
        store, key, read, lambda: _artifact_rows(case, entry, read), max(1, len(read.records))
    )
    status = "unsupported" if x.state == "unsupported" else "available"
    return _Exhibit(
        ArtifactSourceStatus(**base, status=status, n_rows=len(rows)),
        _Loaded(src, None),
        rows,
    )


def _artifact_rows(
    case: dict[str, Any], entry: dict[str, Any], read: ExhibitRead
) -> tuple[ArtifactRow, ...]:
    x = read.exhibit
    src = x.source
    caps = x.capabilities.fields

    def ref(locator: Any) -> ArtifactRef:
        return ArtifactRef(
            case_id=case["case_id"],
            file_id=src.file_id,
            file_sha256=src.file_sha256,
            parse_revision=src.parse_revision,
            locator=locator,
        )

    rows: list[ArtifactRow] = []
    if read.document is not None and read.document.units:
        return _document_rows(read, ref)
    if x.artifact_kind == "record":
        # A location CSV (RP08) has no declaration: its ISO time is placed by the same reading
        # the Map view uses (explicit with an offset, assumed without). A device log by its
        # declared format.
        decl = entry.get("declaration")
        fmt = None if decl is None else DeviceLogDeclaration.model_validate(decl).time_format
        located = entry.get("reader") == "location_csv"
        ids = Counter(r.native_record_id for r in read.records if r.native_record_id is not None)
        for r in read.records:
            placed = (
                location_time(r.native_time, r.time_status)
                if located
                else record_time(r.native_time, r.time_status, fmt)
            )
            provided = set()
            if r.time_status == "read":
                provided.add("time")
            if r.native_record_id is not None:
                provided.add("native_id")
            if r.has_location:
                provided.add("location")
            missing, unsupported = _field_split(caps, provided)
            a = ref(
                RecordLocator(
                    record_index=r.record_index,
                    source_line=r.source_line,
                    native_record_id=r.native_record_id,
                    native_time=r.native_time,
                )
            )
            rows.append(
                ArtifactRow(
                    ref=a,
                    artifact_id=a.artifact_id(),
                    kind="record",
                    timestamp=placed.timestamp,
                    time_status=_time_status(placed, "native_only"),
                    native_time=r.native_time,
                    source_line=r.source_line,
                    native_id=r.native_record_id,
                    native_id_status=_id_status(r.native_record_id, ids),
                    missing=missing,
                    unsupported=unsupported,
                    media_type=x.media_type,
                    file_sha256=src.file_sha256,
                )
            )
    else:
        image = x.artifact_kind == "image"
        locator = ImageLocator() if image else WholeLocator()
        meta = read.image
        placed = image_time(meta.time) if image and meta is not None else PlacedTime(None, None)
        provided = {"dimensions"} if x.dimensions is not None else set()
        if x.artifact_kind in ("video", "audio"):
            provided.add("streams")
        if placed.timestamp is not None and placed.timestamp.utc is not None:
            provided.add("time")
        if meta is not None and meta.location_field == "provided":
            provided.add("location")
        missing, unsupported = _field_split(caps, provided)
        a = ref(locator)
        doc = read.document
        rows.append(
            ArtifactRow(
                ref=a,
                artifact_id=a.artifact_id(),
                kind=x.artifact_kind,
                timestamp=placed.timestamp,
                time_status=_time_status(placed, "not_read"),
                native_time=placed.written,
                native_id_status="absent",
                missing=missing,
                unsupported=unsupported,
                dimensions=x.dimensions,
                media_type=x.media_type,
                n_bytes=x.n_bytes,
                file_sha256=src.file_sha256,
                document=None
                if doc is None
                else DocumentUnitInfo(
                    format=doc.format,
                    unit="whole",
                    status="encrypted" if doc.status == "encrypted" else "unreadable",
                    issues=list(doc.issues),
                    document_status=doc.status,
                ),
            )
        )
    return tuple(rows)


def _document_rows(read: ExhibitRead, ref: Any) -> tuple[ArtifactRow, ...]:
    """FF04: one row per unit of a document: a page or slide (`PageLocator`), a paragraph or
    cell (`RecordLocator` with its `sheet!A1` or `p<n>` id). Undated: no document time is read."""
    x = read.exhibit
    doc = read.document
    assert doc is not None
    caps = x.capabilities.fields
    rows = []
    for u in doc.units:
        loc: Any = (
            PageLocator(page_index=u.index)
            if u.kind in ("page", "slide")
            else RecordLocator(record_index=u.index, native_record_id=unit_native_id(u))
        )
        provided = {"pages"} | ({"text"} if u.status == "text" else set())
        missing, unsupported = _field_split(caps, provided)
        a = ref(loc)
        rows.append(
            ArtifactRow(
                ref=a,
                artifact_id=a.artifact_id(),
                kind="document",
                time_status="not_read",
                native_id=unit_native_id(u),
                native_id_status="absent" if unit_native_id(u) is None else "unique",
                missing=missing,
                unsupported=unsupported,
                media_type=x.media_type,
                n_bytes=x.n_bytes,
                file_sha256=x.source.file_sha256,
                document=DocumentUnitInfo(
                    format=doc.format,
                    unit=u.kind,
                    number=u.number,
                    address=u.address,
                    status=u.status,
                    issues=list(u.issues),
                    document_status=doc.status,
                ),
            )
        )
    return tuple(rows)


def _message_exhibit(svc: Services, store: CaseStore, case_id: str, f: dict[str, Any]) -> _Exhibit:
    loaded = _cached_load(svc, store, case_id, f)
    base = {"file_id": loaded.source.file_id, "kind": "message", "filename": f["filename"]}
    if loaded.problem is not None:
        return _Exhibit(
            ArtifactSourceStatus(**base, status="unavailable", reason=loaded.problem), loaded
        )
    src = loaded.source
    key = ("message-rows", case_id, src.file_id, src.file_sha256, src.parse_revision)
    rows = artifact_cache.derived(
        store, key, loaded.events, lambda: _message_rows(loaded.events), len(loaded.events)
    )
    return _Exhibit(
        ArtifactSourceStatus(**base, status="available", n_rows=len(loaded.events)),
        loaded,
        rows,
        loaded.events,
    )


def _ordinal(row: ArtifactRow) -> int:
    loc = row.ref.locator
    if isinstance(loc, MessageLocator):
        return loc.row_index
    if isinstance(loc, RecordLocator):
        return loc.record_index
    if isinstance(loc, PageLocator):
        return loc.page_index
    return 0


def _sort_key(row: ArtifactRow) -> tuple[bool, datetime, int, int]:
    utc = row.timestamp.utc if row.timestamp is not None else None
    return (utc is None, utc or _UNDATED_LAST, exhibit_number(row.ref.file_id), _ordinal(row))


def _provided(row: ArtifactRow) -> set[FieldName]:
    return set(FIELDS) - set(row.missing) - set(row.unsupported)


def _admits_base(scope: ArtifactScope, row: ArtifactRow) -> bool:
    """The Phase 01 scope on any row: a row with no account is outside an account filter;
    a row with no UTC time follows the undated policy."""
    b = scope.base
    if row.event is not None:
        e = row.event
        return b.admits(e.ref.file_id, e.account.account_ref, e.timestamp)
    if b.file_ids and row.ref.file_id not in b.file_ids:
        return False
    if b.account_refs:
        return False
    if row.timestamp is not None:
        return b.admits(row.ref.file_id, "", row.timestamp)
    return b.undated != "exclude"


def _admits_fields(scope: ArtifactScope, row: ArtifactRow) -> bool:
    have = _provided(row)
    return all(f in have for f in scope.has) and not any(f in have for f in scope.lacks)


def _facets(
    scope: ArtifactScope, unkinded: list[ArtifactRow], rows: list[ArtifactRow]
) -> ArtifactFacets:
    kinds = Counter(r.kind for r in unkinded)
    exhibits: Counter[tuple[str, str]] = Counter((r.ref.file_id, r.kind) for r in rows)
    times = Counter(r.time_status for r in rows)
    provided = dict.fromkeys(FIELDS, 0)
    missing = dict.fromkeys(FIELDS, 0)
    unsupported = dict.fromkeys(FIELDS, 0)
    for r in rows:
        for f in r.missing:
            missing[f] += 1
        for f in r.unsupported:
            unsupported[f] += 1
        for f in FIELDS:
            if f not in r.missing and f not in r.unsupported:
                provided[f] += 1
    return ArtifactFacets(
        n_exhibits=len({r.ref.file_id for r in rows}),
        n_rows=len(rows),
        kinds=[
            ArtifactKindCount(kind=k, n_rows=kinds[k])
            for k in KINDS
            if kinds[k] or k in scope.kinds
        ],
        exhibits=[
            ArtifactExhibitCount(file_id=f, kind=cast(ArtifactKind, k), n_rows=n)
            for (f, k), n in sorted(exhibits.items(), key=lambda x: exhibit_number(x[0][0]))
        ],
        time=[ArtifactTimeCount(status=s, n_rows=n) for s, n in sorted(times.items())],
        provided=provided,
        missing=missing,
        unsupported=unsupported,
    )


def _coverage(
    snapshot: CaseSnapshot, scope: ArtifactScope, unavailable: int, rows: list[ArtifactRow]
) -> AnalysisResult:
    kinds = Counter(r.kind for r in rows)
    counts = [
        CoverageCount(name="rows", count=len(rows), unit="artifacts"),
        CoverageCount(name="exhibits", count=len({r.ref.file_id for r in rows}), unit="exhibits"),
        *(
            CoverageCount(name=f"{k}_rows", count=kinds[k], unit="artifacts")
            for k in KINDS
            if kinds[k]
        ),
        CoverageCount(
            name="rows_undated",
            count=sum(1 for r in rows if r.timestamp is None or r.timestamp.utc is None),
            unit="artifacts",
        ),
    ]
    return AnalysisResult.seal(
        feature=COVERAGE_FEATURE,
        feature_revision=ARTIFACT_PROJECTION_REVISION,
        case_id=snapshot.case_id,
        snapshot_id=snapshot.snapshot_id,
        scope=scope.base,
        config_sha256=sha256_hex(
            canonical(
                {
                    "artifact_projection": ARTIFACT_PROJECTION_REVISION,
                    "artifact_time": ARTIFACT_TIME_REVISION,
                    "projection": PROJECTION_REVISION,
                    "kinds": list(scope.kinds),
                    "has": list(scope.has),
                    "lacks": list(scope.lacks),
                }
            )
        ),
        status="partial" if unavailable else "ready",
        reasons=("source_unavailable",) if unavailable else (),
        observation_class="observed_fact",
        coverage=tuple(counts),
    )


def _load_exhibits(
    svc: Services, store: CaseStore, case: dict[str, Any], scope: ArtifactScope
) -> list[_Exhibit]:
    """The scoped exhibits (all kinds), in exhibit order. 409 when none can be read; 422 when a
    selected account is not in the (fully readable) message exhibits."""
    ids = scope.base.file_ids
    out = [
        _message_exhibit(svc, store, case["case_id"], f)
        for f in case["files"]
        if not ids or f["file_id"] in ids
    ]
    out += [
        _artifact_exhibit(store, case, a)
        for a in artifact_entries(case)
        if not ids or a["file_id"] in ids
    ]
    out.sort(key=lambda x: exhibit_number(x.status.file_id))
    if out and all(x.status.status == "unavailable" for x in out):
        raise ApiError(
            409,
            "source_unavailable",
            "No selected exhibit can be read: "
            + ", ".join(sorted({str(x.status.reason) for x in out}))
            + ".",
        )
    messages = [x for x in out if x.status.kind == "message"]
    if scope.base.account_refs and all(x.status.status == "available" for x in messages):
        accounts = {e.account.account_ref for x in messages for e in x.events}
        if any(a not in accounts for a in scope.base.account_refs):
            raise ApiError(
                422, "unknown_account_ref", "A selected account is not in these exhibits."
            )
    return out


# -- one scope's rows, kept per snapshot and availability -------------------------------------


class ScopeRows:
    """One artifact scope's rows in table order, before the review filter: `based` (all kinds)
    and `in_scope` (kinds applied), with what is counted over them. Kept per (snapshot, scope
    digest, search run, source availability), so a changed case never reuses it; the facets
    and coverage are computed once, on first use (perf-artifacts-search)."""

    def __init__(
        self,
        snapshot: CaseSnapshot,
        scope: ArtifactScope,
        exhibits: list[_Exhibit],
        based: tuple[ArtifactRow, ...],
    ) -> None:
        self.snapshot, self.scope, self.based = snapshot, scope, based
        self.in_scope = tuple(r for r in based if r.kind in scope.kinds) if scope.kinds else based
        self.n_unavailable = sum(1 for x in exhibits if x.status.status == "unavailable")
        self._messages = [x.loaded for x in exhibits if x.status.kind == "message"]
        self._facets: ArtifactFacets | None = None
        self._coverage: AnalysisResult | None = None
        self._message_coverage: AnalysisResult | None = None
        self._positions: dict[str, tuple[int, ArtifactRow]] | None = None

    def facets(self) -> ArtifactFacets:
        if self._facets is None:
            self._facets = _facets(self.scope, list(self.based), list(self.in_scope))
        return self._facets

    def coverage(self) -> AnalysisResult:
        if self._coverage is None:
            self._coverage = _coverage(
                self.snapshot, self.scope, self.n_unavailable, list(self.in_scope)
            )
        return self._coverage

    def message_coverage(self) -> AnalysisResult:
        if self._message_coverage is None:
            available = [x for x in self._messages if x.problem is None]
            base = self.scope.base
            self._message_coverage = coverage_result(
                self.snapshot, base, self._messages, available, scoped_events(available, base)
            )
        return self._message_coverage

    def positions(self) -> dict[str, tuple[int, ArtifactRow]]:
        """The in-scope rows by artifact id, with their position in the table's order."""
        if self._positions is None:
            self._positions = {r.artifact_id: (i, r) for i, r in enumerate(self.in_scope)}
        return self._positions


def scope_rows(
    store: CaseStore,
    snapshot: CaseSnapshot,
    scope: ArtifactScope,
    exhibits: list[_Exhibit],
    availability: str,
    hits: SearchPageFilter | None = None,
) -> ScopeRows:
    """The scope's rows (only one search run's hits, with `hits`), sorted once per snapshot,
    scope, search run and source availability."""
    key = (
        "scope",
        snapshot.case_id,
        snapshot.snapshot_id,
        scope.digest(),
        hits.search_id if hits is not None else None,
        availability,
    )
    cache = artifact_cache.scope_cache(store)
    hit = cache.get(key)
    if isinstance(hit, ScopeRows):
        return hit
    based = tuple(
        sorted(
            (
                r
                for x in exhibits
                for r in x.rows
                if _admits_base(scope, r)
                and _admits_fields(scope, r)
                and (hits is None or r.artifact_id in hits.rows)
            ),
            key=_sort_key,
        )
    )
    entry = ScopeRows(snapshot, scope, exhibits, based)
    cache.put(key, entry, len(based))
    return entry


def _review_facets(rv: ReviewView, sr: ScopeRows, page: list[ArtifactRow]) -> ReviewFacets:
    """`review_facets` over the whole scope without walking it: the scope's rows that have a
    review record, in table order, are counted as they are; every other row is unreviewed."""
    pos = sr.positions()
    listed = sorted((pos[a] for a in rv.items if a in pos), key=lambda x: x[0])
    facets = review_facets(rv, [r for _, r in listed], page)
    rest = len(sr.in_scope) - len(listed)
    if not rest:
        return facets
    states = {**facets.states, "unreviewed": facets.states["unreviewed"] + rest}
    return facets.model_copy(update={"n_rows": len(sr.in_scope), "states": states})


# The `item` filter: an artifact's URL form (the web client's `x` key), at most this many.
ITEM_KEY = re.compile(
    r"^E[1-9][0-9]{0,3}\.[0-9a-f]{32}\."
    r"(m\d{1,7}|r\d{1,7}|p\d{1,5}|i|w|v\d{1,2}\.-?\d{1,15}|a\d{1,2}\.\d{1,12}-\d{1,12})$"
)
ITEM_KEYS_MAX = 20


def _item_keys(item: list[str] | None) -> frozenset[str]:
    keys = item or []
    if len(keys) > ITEM_KEYS_MAX or not all(ITEM_KEY.fullmatch(k) for k in keys):
        raise ApiError(
            400, "invalid_item", f"item: up to {ITEM_KEYS_MAX} artifact keys in their URL form."
        )
    return frozenset(keys)


def _item_key(r: ArtifactRow) -> str:
    return f"{r.ref.file_id}.{r.ref.parse_revision}.{r.ref.locator_key()}"


# -- routes -----------------------------------------------------------------------------------


@cases_router.get(
    "/{case_id}/artifacts",
    response_model=ArtifactsPage,
    responses=error_responses(400, 404, 409, 422),
    summary="A bounded page of every artifact of the case (metadata only, never content)",
)
def case_artifacts(
    case_id: CaseIdPath,
    response: Response,
    svc: Svc,
    store: Store,
    file_id: Annotated[
        list[str] | None, Query(description="Exhibits to include (repeat); omit for all.")
    ] = None,
    account_ref: Annotated[
        list[str] | None,
        Query(description="Account refs to include (repeat); rows with no account drop out."),
    ] = None,
    start: Annotated[
        datetime | None, Query(description="Inclusive UTC start (needs an offset).")
    ] = None,
    end: Annotated[
        datetime | None, Query(description="Exclusive UTC end (needs an offset).")
    ] = None,
    undated: Annotated[
        UndatedPolicy,
        Query(description="Rows with no UTC time: include, exclude, or only them."),
    ] = "include",
    kind: Annotated[
        list[ArtifactKind] | None, Query(description="Artifact kinds to include (repeat).")
    ] = None,
    has: Annotated[
        list[FieldName] | None, Query(description="Only rows that provide these fields.")
    ] = None,
    lacks: Annotated[
        list[FieldName] | None, Query(description="Only rows that provide none of these.")
    ] = None,
    review_state: Annotated[
        list[ReviewStateFilter] | None, Query(description="RP05: review states to include.")
    ] = None,
    bookmarked: Annotated[bool, Query(description="RP05: bookmarked rows only.")] = False,
    tag_id: Annotated[
        str | None, Query(pattern=DIGEST_ID_PATTERN, description="RP05: rows with this tag.")
    ] = None,
    limit: Annotated[int, Query(ge=1, le=ARTIFACT_PAGE_MAX)] = 50,
    cursor: Annotated[str | None, Query(max_length=400)] = None,
    snapshot_id: Annotated[
        str | None,
        Query(
            pattern=DIGEST_ID_PATTERN,
            description="The snapshot the caller is reading; 409 snapshot_changed if the case's "
            "sources changed since.",
        ),
    ] = None,
    search_id: Annotated[
        str | None,
        Query(pattern=DIGEST_ID_PATTERN, description="Only the hits of this search run (RP04)."),
    ] = None,
    mention: Annotated[
        str | None,
        Query(
            pattern=MENTION_FILTER_PATTERN,
            description="Optional 11: rows with a mention of this type, linked to this entity "
            "(e.<id>) or of this string group (g.<id>).",
        ),
    ] = None,
    file_check: Annotated[
        list[FileCheckFilter] | None,
        Query(description="file-triage: type mismatches, flag-set matches, hide known good."),
    ] = None,
    item: Annotated[
        list[str] | None,
        Query(
            description="Only these artifacts, by their URL form "
            "`<file_id>.<parse_revision>.<locator key>` (repeat, up to 20). The inspector "
            "reads the selected row this way in any section.",
        ),
    ] = None,
) -> ArtifactsPage:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    snapshot, base = resolve_scope(
        case, snapshot_id, file_id, account_ref, start=start, end=end, undated=undated
    )
    scope = ArtifactScope(
        base=base, kinds=tuple(kind or ()), has=tuple(has or ()), lacks=tuple(lacks or ())
    )
    # RP04: one search run's hits only (404/422/409 search_stale); the cursor is bound to it.
    hits = None
    digest = scope.digest()
    if search_id is not None:
        from .search import page_filter

        hits = page_filter(store, case, search_id)
        digest = digest_id({"scope": digest, "search_id": search_id})
    # RP05: the review filter (URL keys rv, bm, tg) also binds the cursor.
    rf = ReviewFilter.of(review_state, bookmarked, tag_id)
    digest = rf.digest(digest)
    if mention is not None:
        digest = digest_id({"scope": digest, "mention": mention})
    # file-triage: the file-check filter also binds the cursor (and the hash sets it read).
    fc = file_check_filter(svc, store, case, file_check)
    if fc is not None:
        digest = fc.digest(digest)
    items = _item_keys(item)
    if items:
        digest = digest_id({"scope": digest, "items": sorted(items)})
    position = 0
    c_availability: str | None = None
    if cursor is not None:
        position, c_availability = cursor_position(cursor, snapshot.snapshot_id, digest)
    exhibits = _load_exhibits(svc, store, case, scope)
    availability = check_availability([x.loaded for x in exhibits], cursor, c_availability)
    sr = scope_rows(store, snapshot, scope, exhibits, availability, hits)

    # RP05: review filter block (review facets count the scope without it).
    rv = review_view(store, case_id)
    in_scope: Sequence[ArtifactRow]
    # Optional 11: the mention filter (URL key mn) narrows the rows like the review filter.
    keep = None if mention is None else mention_rows(svc, store, case, mention)
    if rf.empty and keep is None and fc is None and not items:
        in_scope = sr.in_scope
        facets = sr.facets()
        coverage = sr.coverage()
    else:
        unkinded = [
            r
            for r in sr.based
            if rf.admits(rv, r.artifact_id)
            and (keep is None or r.artifact_id in keep)
            and (fc is None or fc.admits(r))
            and (not items or _item_key(r) in items)
        ]
        in_scope = [r for r in unkinded if not scope.kinds or r.kind in scope.kinds]
        facets = _facets(scope, unkinded, list(in_scope))
        coverage = _coverage(snapshot, scope, sr.n_unavailable, list(in_scope))
    page = list(in_scope[position : position + limit])
    end_pos = position + len(page)

    return ArtifactsPage(
        snapshot=snapshot,
        scope=scope,
        sources=[x.status for x in exhibits],
        rows=page,
        n_in_scope=len(in_scope),
        next_cursor=_encode_cursor(snapshot.snapshot_id, digest, availability, end_pos)
        if end_pos < len(in_scope)
        else None,
        facets=facets,
        coverage=coverage,
        message_coverage=sr.message_coverage(),
        search=hits.info(page) if hits is not None else None,
        review=_review_facets(rv, sr, page),
    )


def _content_unsupported() -> ApiError:
    return ApiError(422, "content_unsupported", "This artifact has no viewable content here.")


def _record_artifact_view(
    store: CaseStore, case_id: str, ref: ArtifactRef, data: bytes, kind: str
) -> None:
    """`content_viewed` for an artifact (ids and hashes only), before anything is returned."""
    try:
        store.record(
            case_id,
            "content_viewed",
            kind=kind,
            file_id=ref.file_id,
            file_sha256=sha256_hex(data),
            parse_revision=ref.parse_revision,
            artifact_id=ref.artifact_id(),
            n_shown=1,
        )
    except OSError:
        raise _audit_failed() from None


def _kept_bytes(store: CaseStore, case_id: str, ref: ArtifactRef) -> bytes:
    try:
        data = store.file_bytes(case_id, ref.file_id)
    except OSError:
        data = None
    if data is None or sha256_hex(data) != ref.file_sha256:
        raise ApiError(409, "source_unavailable", "The referenced exhibit can't be read now.")
    return data


@cases_router.post(
    "/{case_id}/artifacts/content",
    response_class=Response,
    responses={
        200: {
            "content": {"image/png": {}, "image/jpeg": {}, "audio/wav": {}},
            "description": "The image bytes, or the WAV recording's original bytes",
        },
        **error_responses(400, 404, 409, 422, 500),
    },
    summary="An image's or a WAV recording's original bytes by its ref (recorded as viewed "
    "before they are returned)",
)
def artifact_content(
    case_id: CaseIdPath, body: ArtifactContentRequest, svc: Svc, store: Store
) -> Response:
    case = _get(store, case_id)
    ref = body.ref
    read = resolve_ref(svc, store, case, ref)
    kind = read.exhibit.artifact_kind
    if kind not in ("image", "audio") or ref.derivative is not None:
        raise _content_unsupported()
    if kind == "audio" and not isinstance(ref.locator, WholeLocator):
        raise _content_unsupported()  # BT03: the whole original; a range plays inside it
    data = _kept_bytes(store, case_id, ref)
    media: str | None
    if kind == "audio":
        media = "audio/wav" if data[:4] == b"RIFF" and data[8:12] == b"WAVE" else None
    else:
        media = next((m for sig, m in _IMAGE_TYPES if data.startswith(sig)), None)
    if media is None:
        raise _content_unsupported()
    # Recorded before the bytes are returned: no unrecorded viewing (500 and no bytes on failure).
    _record_artifact_view(store, case_id, ref, data, f"artifact_{kind}")
    return Response(
        content=data,
        media_type=media,
        headers={
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "sandbox",
        },
    )


def _record_cells(data: bytes, index: int) -> tuple[list[str], list[str]]:
    """The header and the cells of record `index`, read the way the device-log reader reads
    them (header on line 1, blank rows skipped)."""
    reader = csv.reader(io.StringIO(data.decode("utf-8-sig"), newline=""))
    header = next(reader, None) or []
    i = 0
    for row in reader:
        if not row:
            continue
        if i == index:
            return header, row
        i += 1
    raise ApiError(404, "ref_not_found", "No artifact has that reference.")


@cases_router.post(
    "/{case_id}/artifacts/view",
    response_model=ArtifactView,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="One record's cells or one message's text by its ref (recorded as viewed first)",
)
def artifact_view(
    case_id: CaseIdPath, body: ArtifactViewRequest, response: Response, svc: Svc, store: Store
) -> ArtifactView:
    response.headers["Cache-Control"] = "no-store"
    ref = body.ref
    message_ref = ref.as_message_ref()
    if message_ref is not None:
        view = view_evidence_message(
            case_id, EvidenceMessageViewRequest(ref=message_ref), response, svc, store
        )
        return ArtifactView(ref=ref, artifact_id=ref.artifact_id(), kind="message", message=view)
    case = _get(store, case_id)
    read = resolve_ref(svc, store, case, ref)
    loc = ref.locator
    if not isinstance(loc, RecordLocator) or ref.derivative is not None:
        raise _content_unsupported()
    entry = read.records[loc.record_index]
    data = _kept_bytes(store, case_id, ref)
    try:
        header, row = _record_cells(data, loc.record_index)
    except (UnicodeDecodeError, csv.Error):
        raise ApiError(
            409, "source_unavailable", "The referenced exhibit can't be read now."
        ) from None
    decl = (
        next(a for a in artifact_entries(case) if a["file_id"] == ref.file_id).get("declaration")
        or {}
    )
    names = [header[i] if i < len(header) else f"column {i + 1}" for i in range(len(row))]
    label_col = decl.get("label_column")
    label = next((v for n, v in zip(names, row, strict=True) if n == label_col), None)
    cells = [
        RecordCell(
            column=n[:RECORD_CELL_MAX_CHARS],
            value=v[:RECORD_CELL_MAX_CHARS],
            truncated=len(v) > RECORD_CELL_MAX_CHARS,
        )
        for n, v in list(zip(names, row, strict=True))[:RECORD_CELLS_MAX]
    ]
    _record_artifact_view(store, case_id, ref, data, "artifact_record")
    return ArtifactView(
        ref=ref,
        artifact_id=ref.artifact_id(),
        kind="record",
        record=ArtifactRecordView(
            record_index=entry.record_index,
            source_line=entry.source_line,
            native_record_id=entry.native_record_id,
            native_time=entry.native_time,
            time_status=entry.time_status,
            label=label[:RECORD_CELL_MAX_CHARS] if label else None,
            cells=cells,
            n_cells=len(row),
            view_sha256=sha256_hex(canonical(row)),
        ),
    )
