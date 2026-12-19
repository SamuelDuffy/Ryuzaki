"""The combined timeline over every evidence type (review platform RP11).

- `GET /v1/cases/{case_id}/timeline/mixed`: the Phase 02 timeline (local calendar buckets in an
  IANA zone, half-open UTC bounds, explicit/assumed time policy, undated list) over the rows of
  the artifact table, with one lane per evidence type. An `AnalysisResult`
  (`timeline_counts_mixed`, `derived_measurement`) whose payload is a `MixedTimelinePayload`.
- `GET /v1/cases/{case_id}/timeline/mixed/records`: the exact rows behind a count, as artifact
  table rows (metadata only), bound to the snapshot like the Phase 02 drilldown.
- `GET /v1/cases/{case_id}/timeline/mixed/locate`: where one selected item (`x` form) sits in
  that timeline, so the Timeline and the Evidence table share a selection.

The rows are exactly the artifact table's (`artifacts_routes`): one reading, one time per row
(`textstyle_core.artifact_times`), so a count, its drilldown and the Evidence table agree.
Message rows carry the `/evidence/events` time unchanged, so with only messages in scope the
buckets equal the Phase 02 timeline's. Nothing derived is stored; no label, zone name or query
value is echoed.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime
from typing import Annotated, Any

from fastapi import Query, Response
from pydantic import ValidationError
from textstyle_core.artifact_times import ARTIFACT_TIME_REVISION
from textstyle_core.ingest.artifact_readers import ARTIFACT_PROJECTION_REVISION
from textstyle_core.ingest.projection import PROJECTION_REVISION
from textstyle_core.schemas import CaseSnapshot
from textstyle_core.schemas.artifacts import ArtifactKind
from textstyle_core.schemas.evidence import DIGEST_ID_PATTERN, CoverageCount, digest_id
from textstyle_core.schemas.timeline import (
    TIMELINE_BUCKETS_MAX,
    TimelineGranularity,
    TimelineSelection,
    TimelineSelectionKind,
)
from textstyle_core.schemas.timeline_mixed import MIXED_TIMELINE_FEATURE, MixedTimelineResult
from textstyle_core.timeline import TIMELINE_REVISION, TimezoneError, TooManyBuckets, select_by
from textstyle_core.timeline_mixed import TimedRecord, aggregate_mixed

from .artifacts_routes import _load_exhibits, _sort_key
from .audit import canonical, sha256_hex
from .cases import CaseIdPath, CaseStore, Store, _get, cases_router
from .errors import ApiError, error_responses
from .evidence_events import _encode_cursor, check_availability, cursor_position, resolve_scope
from .routes import Services, Svc
from .timeline import AccountRefs, End, FileIds, IncludeAssumed, Start
from .transport_artifacts import ArtifactRow, ArtifactScope
from .transport_timeline_mixed import (
    MIXED_RECORDS_PAGE_MAX,
    CaseMixedTimelineResponse,
    MixedTimelineLocate,
    MixedTimelineRecordsPage,
    TimelinePlacement,
)

Kinds = Annotated[
    list[ArtifactKind] | None,
    Query(description="Evidence types to include (repeat); omit for all."),
]
ITEM_PATTERN = r"^E[1-9][0-9]{0,3}\.[0-9a-f]{32}\.(m\d{1,7}|r\d{1,7}|i|w)$"


def _in_scope(scope: ArtifactScope, row: ArtifactRow) -> bool:
    """The exhibit, account and type scope at any time (a row with no account is outside an
    account filter, as in the artifact table)."""
    b = scope.base
    if b.file_ids and row.ref.file_id not in b.file_ids:
        return False
    if scope.kinds and row.kind not in scope.kinds:
        return False
    if b.account_refs:
        return row.event is not None and row.event.account.account_ref in b.account_refs
    return True


def _timed(row: ArtifactRow) -> TimedRecord:
    return TimedRecord(kind=row.kind, timestamp=row.timestamp, status=row.time_status)


def _scoped(
    svc: Services, store: CaseStore, case: dict[str, Any], scope: ArtifactScope
) -> tuple[list[Any], list[ArtifactRow]]:
    exhibits = _load_exhibits(svc, store, case, scope)
    rows = [r for x in exhibits for r in x.rows if _in_scope(scope, r)]
    return exhibits, rows


def _scope(
    case: dict[str, Any],
    snapshot_id: str | None,
    file_id: list[str] | None,
    account_ref: list[str] | None,
    kind: list[ArtifactKind] | None,
    start: datetime | None,
    end: datetime | None,
    undated: Any = "include",
) -> tuple[CaseSnapshot, ArtifactScope]:
    snapshot, base = resolve_scope(
        case, snapshot_id, file_id, account_ref, start=start, end=end, undated=undated
    )
    return snapshot, ArtifactScope(base=base, kinds=tuple(kind or ()))


@cases_router.get(
    "/{case_id}/timeline/mixed",
    response_model=CaseMixedTimelineResponse,
    responses=error_responses(400, 404, 409, 422),
    summary="Observed counts of every evidence type per local calendar bucket (no content)",
)
def case_mixed_timeline(
    case_id: CaseIdPath,
    response: Response,
    svc: Svc,
    store: Store,
    file_id: FileIds = None,
    account_ref: AccountRefs = None,
    kind: Kinds = None,
    start: Start = None,
    end: End = None,
    tz: Annotated[
        str, Query(max_length=64, description="IANA zone for the local calendar boundaries.")
    ] = "UTC",
    granularity: TimelineGranularity = "day",
    include_assumed: IncludeAssumed = False,
    snapshot_id: Annotated[str | None, Query(pattern=DIGEST_ID_PATTERN)] = None,
) -> CaseMixedTimelineResponse:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    snapshot, scope = _scope(case, snapshot_id, file_id, account_ref, kind, start, end)
    exhibits, rows = _scoped(svc, store, case, scope)
    try:
        payload = aggregate_mixed(
            [_timed(r) for r in rows],
            kinds=scope.kinds,
            timezone=tz,
            granularity=granularity,
            include_assumed=include_assumed,
            start=scope.base.start,
            end=scope.base.end,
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
    unavailable = sum(1 for x in exhibits if x.status.status == "unavailable")
    kinds = Counter(r.kind for r in rows)
    result = MixedTimelineResult.seal(
        feature=MIXED_TIMELINE_FEATURE,
        feature_revision=TIMELINE_REVISION,
        case_id=case_id,
        snapshot_id=snapshot.snapshot_id,
        scope=scope.base,
        config_sha256=sha256_hex(
            canonical(
                {
                    "timeline": TIMELINE_REVISION,
                    "projection": PROJECTION_REVISION,
                    "artifact_projection": ARTIFACT_PROJECTION_REVISION,
                    "artifact_time": ARTIFACT_TIME_REVISION,
                    "kinds": list(scope.kinds),
                    "timezone": payload.timeline.timezone,
                    "tz_database_version": payload.timeline.tz_database_version,
                    "granularity": granularity,
                    "include_assumed": include_assumed,
                }
            )
        ),
        status="partial" if unavailable else "ready",
        reasons=("source_unavailable",) if unavailable else (),
        observation_class="derived_measurement",
        coverage=(
            CoverageCount(name="rows", count=len(rows), unit="artifacts"),
            *(
                CoverageCount(name=f"{k}_rows", count=n, unit="artifacts")
                for k, n in sorted(kinds.items())
            ),
            CoverageCount(
                name="rows_undated", count=payload.status_counts.n_undated, unit="artifacts"
            ),
        ),
        payload=payload,
    )
    return CaseMixedTimelineResponse(
        snapshot=snapshot, sources=[x.status for x in exhibits], result=result
    )


@cases_router.get(
    "/{case_id}/timeline/mixed/records",
    response_model=MixedTimelineRecordsPage,
    responses=error_responses(400, 404, 409, 422),
    summary="The rows behind a combined timeline count, as metadata pages (never content)",
)
def case_mixed_timeline_records(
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
    selection_kind: Annotated[TimelineSelectionKind, Query(alias="selection")] = "dated",
    file_id: FileIds = None,
    account_ref: AccountRefs = None,
    kind: Kinds = None,
    start: Start = None,
    end: End = None,
    include_assumed: IncludeAssumed = False,
    limit: Annotated[int, Query(ge=1, le=MIXED_RECORDS_PAGE_MAX)] = 50,
    cursor: Annotated[str | None, Query(max_length=400)] = None,
) -> MixedTimelineRecordsPage:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    snapshot, scope = _scope(
        case,
        snapshot_id,
        file_id,
        account_ref,
        kind,
        start,
        end,
        "only" if selection_kind == "undated" else "exclude",
    )
    try:
        selection = TimelineSelection(
            kind=selection_kind, start_utc=start, end_utc=end, include_assumed=include_assumed
        )
    except ValidationError:
        raise ApiError(
            400,
            "invalid_selection",
            "The undated list takes no range or time policy; a dated range needs start < end.",
        ) from None
    query = digest_id({"scope": scope.digest(), "selection": selection.model_dump(mode="json")})
    position, c_availability = (
        (0, None) if cursor is None else cursor_position(cursor, snapshot.snapshot_id, query)
    )
    exhibits, rows = _scoped(svc, store, case, scope)
    availability = check_availability([x.loaded for x in exhibits], cursor, c_availability)
    chosen = sorted(select_by(rows, selection, lambda r: r.timestamp), key=_sort_key)
    page = chosen[position : position + limit]
    end_pos = position + len(page)
    by_kind = Counter(r.kind for r in chosen)
    return MixedTimelineRecordsPage(
        snapshot_id=snapshot.snapshot_id,
        scope=scope,
        selection=selection,
        sources=[x.status for x in exhibits],
        rows=page,
        n_records=len(chosen),
        n_by_kind=dict(sorted(by_kind.items())),
        next_cursor=_encode_cursor(snapshot.snapshot_id, query, availability, end_pos)
        if end_pos < len(chosen)
        else None,
    )


def row_item(row: ArtifactRow) -> str:
    """A row's `x` form: exhibit, parse revision, locator key."""
    return f"{row.ref.file_id}.{row.ref.parse_revision}.{row.ref.locator_key()}"


def _placement(row: ArtifactRow, scope: ArtifactScope, include_assumed: bool) -> TimelinePlacement:
    if not _in_scope(scope, row):
        return "outside_scope"
    ts = row.timestamp
    if ts is None or ts.utc is None:
        return "undated"
    b = scope.base
    if (b.start is not None and ts.utc < b.start) or (b.end is not None and ts.utc >= b.end):
        return "outside_range"
    if ts.status == "assumed" and not include_assumed:
        return "assumed_not_counted"
    return "counted"


@cases_router.get(
    "/{case_id}/timeline/mixed/locate",
    response_model=MixedTimelineLocate,
    responses=error_responses(400, 404, 409, 422),
    summary="Where one selected item sits in the combined timeline (metadata only)",
)
def case_mixed_timeline_locate(
    case_id: CaseIdPath,
    response: Response,
    svc: Svc,
    store: Store,
    snapshot_id: Annotated[str, Query(pattern=DIGEST_ID_PATTERN)],
    item: Annotated[
        str,
        Query(
            pattern=ITEM_PATTERN,
            description="Exhibit, parse revision and locator key (`E8.<rev>.r3`, `E1.<rev>.m4`).",
        ),
    ],
    file_id: FileIds = None,
    account_ref: AccountRefs = None,
    kind: Kinds = None,
    start: Start = None,
    end: End = None,
    include_assumed: IncludeAssumed = False,
) -> MixedTimelineLocate:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    snapshot, scope = _scope(case, snapshot_id, file_id, account_ref, kind, start, end)
    fid = item.split(".", 1)[0]
    # The item is looked up in its own exhibit, whatever the filters; the scope then says
    # whether the timeline counts it.
    whole = ArtifactScope(
        base=scope.base.model_copy(
            update={"file_ids": (fid,), "account_refs": (), "start": None, "end": None}
        )
    )
    known = {s.file_id for s in snapshot.sources}
    row = None
    if fid in known:
        exhibits = _load_exhibits(svc, store, case, whole)
        row = next((r for x in exhibits for r in x.rows if row_item(r) == item), None)
    return MixedTimelineLocate(
        snapshot_id=snapshot.snapshot_id,
        item=item,
        placement="not_found" if row is None else _placement(row, scope, include_assumed),
        row=row,
    )
