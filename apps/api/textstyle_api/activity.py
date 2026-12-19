"""Case activity routes (roadmap Phase 02, handoff 3), next to the timeline routes:

- `GET /v1/cases/{case_id}/timeline/heatmap`: weekday x local-hour counts with elapsed time and,
  under a common declaration, covered time per cell.
- `GET /v1/cases/{case_id}/timeline/event`: counts in the windows before and after an
  examiner-annotated event time, with a per-source rate comparison only where both windows are
  completely covered by a declaration.
- `GET /v1/cases/{case_id}/timeline/latency`: within-conversation change-of-speaker latency.

Coverage is never inferred: `coverage=E1/<start>/<end>` (repeatable, UTC with offsets,
half-open) declares when an exhibit was recording, and the result carries it. Descriptive
measurements only (`derived_measurement`); no message text is read or returned.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Annotated, Any

from fastapi import Query, Response
from pydantic import ValidationError
from textstyle_core.activity import (
    ACTIVITY_REVISION,
    HEATMAP_HOURS_MAX,
    event_windows,
    heatmap,
    turn_latency,
)
from textstyle_core.ingest import PARSER_VERSION
from textstyle_core.ingest.projection import PROJECTION_REVISION, coverage_counts
from textstyle_core.schemas import CaseSnapshot, EvidenceScope
from textstyle_core.schemas.activity import (
    EVENT_WINDOWS_FEATURE,
    HEATMAP_FEATURE,
    TURN_LATENCY_FEATURE,
    CoverageInterval,
    EventWindowsResult,
    HeatmapResult,
    TurnLatencyResult,
)
from textstyle_core.schemas.evidence import DIGEST_ID_PATTERN, AnalysisResult
from textstyle_core.timeline import TimezoneError, TooManyBuckets

from .audit import canonical, sha256_hex
from .cases import CaseIdPath, Store, _get, cases_router
from .errors import ApiError, error_responses
from .evidence_events import _Loaded, _status, load_scope, resolve_scope
from .routes import Svc
from .timeline import AccountRefs, End, FileIds, IncludeAssumed, Start, _cached_load, _in_scope
from .transport import CaseEventWindowsResponse, CaseHeatmapResponse, CaseTurnLatencyResponse

COVERAGE_DECLARATIONS_MAX = 200
EVENT_DURATION_MAX = timedelta(days=366)

Coverage = Annotated[
    list[str] | None,
    Query(
        description=(
            "Declared recording interval of an exhibit, `E1/<start>/<end>` (UTC with offsets, "
            "half-open; repeat). An examiner statement, carried with the result."
        ),
    ),
]
Tz = Annotated[
    str, Query(max_length=64, description="IANA zone for local hours and displayed bounds.")
]
SnapshotId = Annotated[str | None, Query(pattern=DIGEST_ID_PATTERN)]


def _bad_coverage() -> ApiError:
    return ApiError(
        400,
        "invalid_coverage",
        "A coverage declaration is `E1/<start>/<end>` with offsets and start before end.",
    )


def _coverage(
    raw: list[str] | None, snapshot: CaseSnapshot, scope: EvidenceScope
) -> list[CoverageInterval]:
    """Parsed declarations; each must name an exhibit of the snapshot inside the scope."""
    if not raw:
        return []
    if len(raw) > COVERAGE_DECLARATIONS_MAX:
        raise ApiError(400, "scope_too_large", "Too many coverage declarations in one request.")
    out: list[CoverageInterval] = []
    for item in raw:
        parts = item.split("/")
        if len(parts) != 3 or len(item) > 120:
            raise _bad_coverage()
        try:
            a, b = datetime.fromisoformat(parts[1]), datetime.fromisoformat(parts[2])
            out.append(CoverageInterval(file_id=parts[0], start_utc=a, end_utc=b))
        except (ValueError, ValidationError):
            raise _bad_coverage() from None
    known = {s.file_id for s in snapshot.sources}
    in_scope = set(scope.file_ids) or known
    if any(c.file_id not in in_scope for c in out):
        raise ApiError(
            422, "coverage_outside_scope", "A coverage declaration names an exhibit not in scope."
        )
    return out


def _config(feature: str, **fields: Any) -> str:
    return sha256_hex(
        canonical(
            {
                "feature": feature,
                "activity": ACTIVITY_REVISION,
                "projection": PROJECTION_REVISION,
                "parser_version": PARSER_VERSION,
                **fields,
            }
        )
    )


def _seal(
    cls: type[AnalysisResult],
    feature: str,
    case_id: str,
    snapshot: CaseSnapshot,
    scope: EvidenceScope,
    loaded: Sequence[_Loaded],
    available: Sequence[_Loaded],
    config: str,
    payload: Any,
) -> Any:
    unavailable = len(loaded) - len(available)
    events = _in_scope(available, scope)
    return cls.seal(
        feature=feature,
        feature_revision=ACTIVITY_REVISION,
        case_id=case_id,
        snapshot_id=snapshot.snapshot_id,
        scope=scope,
        config_sha256=config,
        status="partial" if unavailable else "ready",
        reasons=("source_unavailable",) if unavailable else (),
        observation_class="derived_measurement",
        coverage=coverage_counts(events, (x.n_unparsed for x in available)),
        payload=payload,
    )


def _invalid_tz() -> ApiError:
    return ApiError(400, "invalid_timezone", "The display zone is not an IANA zone.")


def _declared_json(cov: Sequence[CoverageInterval]) -> list[Any]:
    # Dicts do not order: sort by exhibit, then bounds (two or more declarations used to raise).
    dumped = [c.model_dump(mode="json") for c in cov]
    return sorted(dumped, key=lambda d: (d["file_id"], d["start_utc"], d["end_utc"]))


@cases_router.get(
    "/{case_id}/timeline/heatmap",
    response_model=CaseHeatmapResponse,
    responses=error_responses(400, 404, 409, 422),
    summary="Observed record counts per weekday and local hour (descriptive, no message text)",
)
def case_heatmap(
    case_id: CaseIdPath,
    response: Response,
    svc: Svc,
    store: Store,
    file_id: FileIds = None,
    account_ref: AccountRefs = None,
    start: Start = None,
    end: End = None,
    tz: Tz = "UTC",
    include_assumed: IncludeAssumed = False,
    coverage: Coverage = None,
    snapshot_id: SnapshotId = None,
) -> CaseHeatmapResponse:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    snapshot, scope = resolve_scope(
        case, snapshot_id, file_id, account_ref, start=start, end=end, undated="include"
    )
    declared = _coverage(coverage, snapshot, scope)
    loaded, available = load_scope(svc, store, case, scope, _cached_load)
    try:
        payload = heatmap(
            _in_scope(available, scope),
            timezone=tz,
            include_assumed=include_assumed,
            source_ids=[x.source.file_id for x in loaded],
            coverage=declared,
            start=scope.start,
            end=scope.end,
        )
    except TimezoneError:
        raise _invalid_tz() from None
    except TooManyBuckets:
        raise ApiError(
            400,
            "range_too_long",
            f"A heatmap covers at most {HEATMAP_HOURS_MAX} local hours: choose a narrower range.",
        ) from None
    config = _config(
        HEATMAP_FEATURE,
        timezone=payload.timezone,
        tz_database_version=payload.tz_database_version,
        include_assumed=include_assumed,
        coverage=_declared_json(payload.declared_coverage),
    )
    result = _seal(
        HeatmapResult, HEATMAP_FEATURE, case_id, snapshot, scope, loaded, available, config, payload
    )
    return CaseHeatmapResponse(
        snapshot=snapshot, sources=[_status(x) for x in loaded], result=result
    )


@cases_router.get(
    "/{case_id}/timeline/event",
    response_model=CaseEventWindowsResponse,
    responses=error_responses(400, 404, 409, 422),
    summary="Record counts before and after an annotated event time (no causal claim)",
)
def case_event_windows(
    case_id: CaseIdPath,
    response: Response,
    svc: Svc,
    store: Store,
    event: Annotated[
        datetime,
        Query(description="The event instant with its UTC offset (required, even at DST folds)."),
    ],
    duration_seconds: Annotated[
        int,
        Query(
            ge=60,
            le=int(EVENT_DURATION_MAX.total_seconds()),
            description="Length of each window in elapsed seconds.",
        ),
    ],
    file_id: FileIds = None,
    account_ref: AccountRefs = None,
    tz: Tz = "UTC",
    include_assumed: IncludeAssumed = False,
    coverage: Coverage = None,
    snapshot_id: SnapshotId = None,
) -> CaseEventWindowsResponse:
    response.headers["Cache-Control"] = "no-store"
    if event.utcoffset() is None:
        raise ApiError(400, "invalid_event_time", "The event time needs an explicit UTC offset.")
    case = _get(store, case_id)
    snapshot, scope = resolve_scope(
        case, snapshot_id, file_id, account_ref, start=None, end=None, undated="include"
    )
    declared = _coverage(coverage, snapshot, scope)
    loaded, available = load_scope(svc, store, case, scope, _cached_load)
    try:
        payload = event_windows(
            _in_scope(available, scope),
            event=event,
            duration=timedelta(seconds=duration_seconds),
            timezone=tz,
            include_assumed=include_assumed,
            source_ids=[x.source.file_id for x in loaded],
            coverage=declared,
        )
    except TimezoneError:
        raise _invalid_tz() from None
    config = _config(
        EVENT_WINDOWS_FEATURE,
        timezone=payload.timezone,
        tz_database_version=payload.tz_database_version,
        include_assumed=include_assumed,
        event_utc=payload.event_utc.isoformat(),
        duration_seconds=duration_seconds,
        coverage=_declared_json(payload.declared_coverage),
    )
    result = _seal(
        EventWindowsResult,
        EVENT_WINDOWS_FEATURE,
        case_id,
        snapshot,
        scope,
        loaded,
        available,
        config,
        payload,
    )
    return CaseEventWindowsResponse(
        snapshot=snapshot, sources=[_status(x) for x in loaded], result=result
    )


@cases_router.get(
    "/{case_id}/timeline/latency",
    response_model=CaseTurnLatencyResponse,
    responses=error_responses(400, 404, 409, 422),
    summary="Within-conversation change-of-speaker latency (descriptive, no message text)",
)
def case_turn_latency(
    case_id: CaseIdPath,
    response: Response,
    svc: Svc,
    store: Store,
    file_id: FileIds = None,
    account_ref: AccountRefs = None,
    start: Start = None,
    end: End = None,
    include_assumed: IncludeAssumed = False,
    coverage: Coverage = None,
    snapshot_id: SnapshotId = None,
) -> CaseTurnLatencyResponse:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    snapshot, scope = resolve_scope(
        case, snapshot_id, file_id, account_ref, start=start, end=end, undated="include"
    )
    declared = _coverage(coverage, snapshot, scope)
    loaded, available = load_scope(svc, store, case, scope, _cached_load)
    # Runs are formed on every record of the scoped exhibits; the account filter only selects
    # transitions by their opening account.
    payload = turn_latency(
        [e for x in available for e in x.events],
        include_assumed=include_assumed,
        account_refs=scope.account_refs,
        coverage=declared,
        start=scope.start,
        end=scope.end,
    )
    config = _config(
        TURN_LATENCY_FEATURE,
        include_assumed=include_assumed,
        coverage=_declared_json(payload.declared_coverage),
    )
    result = _seal(
        TurnLatencyResult,
        TURN_LATENCY_FEATURE,
        case_id,
        snapshot,
        scope,
        loaded,
        available,
        config,
        payload,
    )
    return CaseTurnLatencyResponse(
        snapshot=snapshot, sources=[_status(x) for x in loaded], result=result
    )
