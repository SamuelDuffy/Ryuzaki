"""Case timeline counts and their drilldown (roadmap Phase 02, handoff 1).

- `GET /v1/cases/{case_id}/timeline`: local calendar buckets in an IANA zone over the case's
  evidence events, as an `AnalysisResult` (`timeline_counts`, `derived_measurement`) whose
  payload is a `TimelinePayload`. Descriptive counts only.
- `GET /v1/cases/{case_id}/timeline/records`: the exact records behind a count, as bounded
  metadata pages (no text). A bucket's records are the `dated` selection over its UTC bounds
  with the same scope and time policy; `snapshot_id` is required, so a count and its table can
  never come from different snapshots.

Both read the same per-request projection as the evidence routes (nothing derived is stored).
Errors use the repository envelope; no label, zone name or query value is echoed.
"""

from __future__ import annotations

import threading
import weakref
from collections import OrderedDict
from collections.abc import Sequence
from datetime import datetime
from typing import Annotated, Any

from fastapi import Query, Response
from pydantic import ValidationError
from textstyle_core.ingest import PARSER_VERSION
from textstyle_core.ingest.parsers import MessageRecipients
from textstyle_core.ingest.projection import PROJECTION_REVISION, coverage_counts
from textstyle_core.schemas import CaseSnapshot, EvidenceEvent, EvidenceScope
from textstyle_core.schemas.evidence import DIGEST_ID_PATTERN, digest_id
from textstyle_core.schemas.relationships import ConversationKind
from textstyle_core.schemas.timeline import (
    TIMELINE_BUCKETS_MAX,
    TIMELINE_FEATURE,
    LocalCell,
    TimelineGranularity,
    TimelineResult,
    TimelineSelection,
    TimelineSelectionKind,
)
from textstyle_core.timeline import (
    TIMELINE_REVISION,
    TimezoneError,
    TooManyBuckets,
    aggregate,
    select,
    zone,
)

from .audit import canonical, sha256_hex
from .cases import CaseIdPath, CaseStore, Store, _get, cases_router
from .errors import ApiError, error_responses
from .evidence_events import (
    _encode_cursor,
    _load,
    _Loaded,
    _sort_key,
    _status,
    check_availability,
    cursor_position,
    load_scope,
    resolve_scope,
    snapshot_source,
)
from .routes import Services, Svc
from .transport import EVIDENCE_PAGE_MAX, CaseTimelineResponse, TimelineRecordsPage

FileIds = Annotated[
    list[str] | None, Query(description="Exhibits to include (repeat); omit for all.")
]
AccountRefs = Annotated[
    list[str] | None, Query(description="Account refs to include (repeat); omit for all.")
]
Start = Annotated[datetime | None, Query(description="Inclusive UTC start (needs an offset).")]
End = Annotated[datetime | None, Query(description="Exclusive UTC end (needs an offset).")]
IncludeAssumed = Annotated[
    bool,
    Query(description="Also count times read as UTC from a zoneless source (labelled as such)."),
]


# -- projection cache ---------------------------------------------------------------------------

PROJECTION_CACHE_MAX_EVENTS = 300_000
"""Most metadata events kept in memory across exhibits (least recently used dropped first)."""

_CacheKey = tuple[str, str, str, str]
_Kinds = tuple[tuple[str, ConversationKind], ...]
_Recipients = tuple[tuple[int, MessageRecipients], ...]
_Cached = tuple[tuple[EvidenceEvent, ...], int, _Kinds, _Recipients]
"""Events, unparsed source rows, the stated conversation kinds and the stated recipients of one
exhibit revision."""


class _ProjectionCache:
    """Projected events (metadata only, never text) per exact exhibit revision: case, exhibit,
    file SHA-256 and parse revision. Every hit re-reads the exhibit's bytes and checks their
    hash, so a deleted, expired or changed source is never served from memory (its entry is
    dropped on the next request that names it). Process memory only; nothing is written."""

    def __init__(self, max_events: int) -> None:
        self.max_events = max_events
        self._items: OrderedDict[_CacheKey, _Cached] = OrderedDict()
        self._size = 0
        self._lock = threading.Lock()

    def get(self, key: _CacheKey) -> _Cached | None:
        with self._lock:
            hit = self._items.get(key)
            if hit is not None:
                self._items.move_to_end(key)
            return hit

    def put(
        self,
        key: _CacheKey,
        events: tuple[EvidenceEvent, ...],
        n_unparsed: int,
        kinds: _Kinds = (),
        recipients: _Recipients = (),
    ) -> None:
        if len(events) > self.max_events:
            return
        with self._lock:
            self._drop(key)
            self._items[key] = (events, n_unparsed, kinds, recipients)
            self._size += len(events)
            while self._size > self.max_events:
                self._drop(next(iter(self._items)))

    def discard(self, key: _CacheKey) -> None:
        with self._lock:
            self._drop(key)

    def _drop(self, key: _CacheKey) -> None:
        old = self._items.pop(key, None)
        if old is not None:
            self._size -= len(old[0])


_CACHES: weakref.WeakKeyDictionary[CaseStore, _ProjectionCache] = weakref.WeakKeyDictionary()
_CACHES_LOCK = threading.Lock()


def projection_cache(store: CaseStore) -> _ProjectionCache:
    """The cache of one case store (one per app, so a new app starts cold)."""
    with _CACHES_LOCK:
        cache = _CACHES.get(store)
        if cache is None:
            cache = _CACHES[store] = _ProjectionCache(PROJECTION_CACHE_MAX_EVENTS)
        return cache


def _cached_load(svc: Services, store: CaseStore, case_id: str, f: dict[str, Any]) -> _Loaded:
    """`_load` without re-parsing an exhibit whose exact bytes were projected before."""
    src = snapshot_source(f)
    key = (case_id, src.file_id, src.file_sha256, src.parse_revision)
    cache = projection_cache(store)
    hit = cache.get(key)
    if hit is None:
        loaded = _load(svc, store, case_id, f)
        if loaded.problem is None:
            cache.put(
                key, loaded.events, loaded.n_unparsed, loaded.conversation_kinds, loaded.recipients
            )
        return _Loaded(
            loaded.source,
            loaded.problem,
            events=loaded.events,
            n_unparsed=loaded.n_unparsed,
            conversation_kinds=loaded.conversation_kinds,
            recipients=loaded.recipients,
        )
    try:
        data = store.file_bytes(case_id, src.file_id)
    except OSError:
        cache.discard(key)
        return _Loaded(src, "source_inaccessible")
    if data is None or sha256_hex(data) != src.file_sha256:
        cache.discard(key)
        return _Loaded(src, "source_missing" if data is None else "source_changed")
    return _Loaded(
        src, None, events=hit[0], n_unparsed=hit[1], conversation_kinds=hit[2], recipients=hit[3]
    )


def _in_scope(available: Sequence[_Loaded], scope: EvidenceScope) -> list[EvidenceEvent]:
    """Every event of the readable exhibits in the source and account scope, at any time."""
    return [
        e
        for x in available
        for e in x.events
        if not scope.account_refs or e.account.account_ref in scope.account_refs
    ]


@cases_router.get(
    "/{case_id}/timeline",
    response_model=CaseTimelineResponse,
    responses=error_responses(400, 404, 409, 422),
    summary="Observed record counts per local calendar bucket (descriptive, no message text)",
)
def case_timeline(
    case_id: CaseIdPath,
    response: Response,
    svc: Svc,
    store: Store,
    file_id: FileIds = None,
    account_ref: AccountRefs = None,
    start: Start = None,
    end: End = None,
    tz: Annotated[
        str, Query(max_length=64, description="IANA zone for the local calendar boundaries.")
    ] = "UTC",
    granularity: TimelineGranularity = "day",
    include_assumed: IncludeAssumed = False,
    snapshot_id: Annotated[str | None, Query(pattern=DIGEST_ID_PATTERN)] = None,
) -> CaseTimelineResponse:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    snapshot, scope = resolve_scope(
        case, snapshot_id, file_id, account_ref, start=start, end=end, undated="include"
    )
    return timeline_response(svc, store, case, snapshot, scope, tz, granularity, include_assumed)


def timeline_response(
    svc: Services,
    store: CaseStore,
    case: dict[str, Any],
    snapshot: CaseSnapshot,
    scope: EvidenceScope,
    tz: str,
    granularity: TimelineGranularity,
    include_assumed: bool,
) -> CaseTimelineResponse:
    """The timeline result of a resolved scope (400 for a bad zone or too many buckets)."""
    case_id = snapshot.case_id
    loaded, available = load_scope(svc, store, case, scope, _cached_load)
    events = _in_scope(available, scope)
    try:
        payload = aggregate(
            events,
            timezone=tz,
            granularity=granularity,
            include_assumed=include_assumed,
            start=scope.start,
            end=scope.end,
        )
    except TimezoneError:
        raise ApiError(400, "invalid_timezone", "The display zone is not an IANA zone.") from None
    except TooManyBuckets:
        raise ApiError(
            400,
            "too_many_buckets",
            f"The range needs more than {TIMELINE_BUCKETS_MAX} buckets: choose a coarser "
            "granularity or a narrower range.",
        ) from None
    unavailable = len(loaded) - len(available)
    result = TimelineResult.seal(
        feature=TIMELINE_FEATURE,
        feature_revision=TIMELINE_REVISION,
        case_id=case_id,
        snapshot_id=snapshot.snapshot_id,
        scope=scope,
        config_sha256=sha256_hex(
            canonical(
                {
                    "timeline": TIMELINE_REVISION,
                    "projection": PROJECTION_REVISION,
                    "parser_version": PARSER_VERSION,
                    "timezone": payload.timezone,
                    "tz_database_version": payload.tz_database_version,
                    "granularity": granularity,
                    "include_assumed": include_assumed,
                }
            )
        ),
        status="partial" if unavailable else "ready",
        reasons=("source_unavailable",) if unavailable else (),
        observation_class="derived_measurement",
        coverage=coverage_counts(events, (x.n_unparsed for x in available)),
        payload=payload,
    )
    return CaseTimelineResponse(
        snapshot=snapshot, sources=[_status(x) for x in loaded], result=result
    )


@cases_router.get(
    "/{case_id}/timeline/records",
    response_model=TimelineRecordsPage,
    responses=error_responses(400, 404, 409, 422),
    summary="The records behind a timeline count, as metadata pages (never message text)",
)
def case_timeline_records(
    case_id: CaseIdPath,
    response: Response,
    svc: Svc,
    store: Store,
    snapshot_id: Annotated[
        str,
        Query(
            pattern=DIGEST_ID_PATTERN,
            description="The snapshot of the timeline being drilled into (409 if it changed).",
        ),
    ],
    kind: TimelineSelectionKind = "dated",
    file_id: FileIds = None,
    account_ref: AccountRefs = None,
    start: Start = None,
    end: End = None,
    include_assumed: IncludeAssumed = False,
    tz: Annotated[
        str | None,
        Query(max_length=64, description="IANA zone of a heatmap cell (with weekday and hour)."),
    ] = None,
    local_weekday: Annotated[int | None, Query(ge=0, le=6, description="Monday = 0.")] = None,
    local_hour: Annotated[int | None, Query(ge=0, le=23)] = None,
    limit: Annotated[int, Query(ge=1, le=EVIDENCE_PAGE_MAX)] = 50,
    cursor: Annotated[str | None, Query(max_length=400)] = None,
) -> TimelineRecordsPage:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    snapshot, scope = resolve_scope(
        case,
        snapshot_id,
        file_id,
        account_ref,
        start=start,
        end=end,
        undated="only" if kind == "undated" else "exclude",
    )
    cell_parts = (tz, local_weekday, local_hour)
    if any(p is not None for p in cell_parts) and any(p is None for p in cell_parts):
        raise ApiError(
            400, "invalid_selection", "A heatmap cell needs its zone, weekday and hour together."
        )
    if tz is not None:
        try:
            zone(tz)
        except TimezoneError:
            raise ApiError(
                400, "invalid_timezone", "The display zone is not an IANA zone."
            ) from None
    try:
        selection = TimelineSelection(
            kind=kind,
            start_utc=start,
            end_utc=end,
            include_assumed=include_assumed,
            local_cell=None
            if tz is None
            else LocalCell(timezone=tz, weekday=local_weekday, hour=local_hour),
        )
    except ValidationError:
        raise ApiError(
            400,
            "invalid_selection",
            "The undated list takes no range, time policy or cell; a dated range needs "
            "start < end.",
        ) from None
    query = digest_id({"scope": scope.digest(), "selection": selection.model_dump(mode="json")})
    position, c_availability = (
        (0, None) if cursor is None else cursor_position(cursor, snapshot.snapshot_id, query)
    )
    loaded, available = load_scope(svc, store, case, scope, _cached_load)
    availability = check_availability(loaded, cursor, c_availability)
    rows = sorted(select(_in_scope(available, scope), selection), key=_sort_key)
    page = rows[position : position + limit]
    end_pos = position + len(page)
    return TimelineRecordsPage(
        snapshot_id=snapshot.snapshot_id,
        scope=scope,
        selection=selection,
        sources=[_status(x) for x in loaded],
        records=page,
        n_records=len(rows),
        next_cursor=_encode_cursor(snapshot.snapshot_id, query, availability, end_pos)
        if end_pos < len(rows)
        else None,
    )
