"""Case communications: observed direct, recipient, reply and co-posting edges (roadmap Phase 05).

- `GET /v1/cases/{case_id}/communications`: the one-hop view of one focus account as an
  `AnalysisResult` (`communication_edges`, `observed_fact`) whose payload is a
  `CommunicationsPayload`: per-exhibit capabilities, edge type availability, reply resolution
  counts and the top-ranked neighbours (at most 50; the rest are counted).
- `GET /v1/cases/{case_id}/communications/edges`: the complete edge table, paged, sortable by
  type, count or most recent observation, with a label search.
- `GET /v1/cases/{case_id}/communications/edges/{edge_id}/records`: the exact records behind
  one edge (metadata only), paged; their number equals the edge's `n_records`.
- `GET /v1/cases/{case_id}/communications/accounts`: the scoped accounts to pick a focus from.

Every route takes the case time policy (`include_assumed`, as the Timeline): in a dated range a
time read as UTC from a zoneless source counts only when assumed times are included. With no
range every observation counts, undated included.

The table, drilldown and picker require `snapshot_id`, so a count and its rows come from the
same snapshot. All read the timeline's projection cache (metadata only, re-checked against
the exhibit bytes on every hit). Edge rules are in `ryuzaki_core.schemas.relationships`;
reviewed account links are not consumed. Errors use the repository envelope; no label or query
value is echoed.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Annotated, Any

from fastapi import Path, Query, Response
from ryuzaki_core.ingest import PARSER_VERSION
from ryuzaki_core.ingest.projection import (
    PROJECTION_REVISION,
    coverage_counts,
    event_identity_basis,
)
from ryuzaki_core.relationships import (
    RELATIONSHIPS_REVISION,
    EgoView,
    SourceEvents,
    TimeWindow,
    ego_view,
    sort_edges,
    unreadable_capability,
)
from ryuzaki_core.schemas import CaseSnapshot, EvidenceScope
from ryuzaki_core.schemas.account_identity import IdentityBasis
from ryuzaki_core.schemas.evidence import DIGEST_ID_PATTERN, digest_id, exhibit_number
from ryuzaki_core.schemas.relationships import (
    CO_POST_CONVERSATIONS_MAX,
    COMMUNICATIONS_FEATURE,
    DEFAULT_EDGE_TYPES,
    EDGE_TYPES,
    GRAPH_NEIGHBORS_MAX,
    CommunicationAccount,
    CommunicationAccountSummary,
    CommunicationsPayload,
    CommunicationsResult,
    EdgeSort,
    EdgeType,
)
from ryuzaki_core.schemas.timeline import TimelineTimePolicy

from .audit import canonical, sha256_hex
from .cases import CaseIdPath, CaseStore, Store, _get, cases_router
from .errors import ApiError, error_responses
from .evidence_events import (
    _encode_cursor,
    _Loaded,
    _status,
    check_availability,
    cursor_position,
    load_scope,
    resolve_scope,
)
from .routes import Services, Svc
from .timeline import End, FileIds, IncludeAssumed, Start, _cached_load
from .transport import (
    EVIDENCE_PAGE_MAX,
    CaseCommunicationsResponse,
    CommunicationAccountsPage,
    CommunicationEdgeRecordsPage,
    CommunicationEdgesPage,
)

Focus = Annotated[
    str,
    Query(pattern=DIGEST_ID_PATTERN, description="The focus account's ref (exhibit-scoped)."),
]
EdgeTypes = Annotated[
    list[EdgeType] | None,
    Query(
        description=(
            "Edge types to include (repeat); omit for direct and reply "
            "(recipient and co_post are opt-in)."
        )
    ),
]
SnapshotRequired = Annotated[
    str,
    Query(
        pattern=DIGEST_ID_PATTERN,
        description="The snapshot of the communications view being read (409 if it changed).",
    ),
]
Limit = Annotated[int, Query(ge=1, le=EVIDENCE_PAGE_MAX)]
Cursor = Annotated[str | None, Query(max_length=400)]
Search = Annotated[
    str | None,
    Query(min_length=1, max_length=80, description="Case-insensitive label substring."),
]


def _scope(
    case: dict[str, Any],
    snapshot_id: str | None,
    file_id: list[str] | None,
    start: datetime | None,
    end: datetime | None,
) -> tuple[CaseSnapshot, EvidenceScope]:
    """A dated query excludes undated records; with no range every observation counts."""
    dated = start is not None or end is not None
    return resolve_scope(
        case,
        snapshot_id,
        file_id,
        None,
        start=start,
        end=end,
        undated="exclude" if dated else "include",
    )


def _sources(available: Sequence[_Loaded]) -> list[SourceEvents]:
    return [
        SourceEvents(
            file_id=x.source.file_id,
            importer=x.source.importer,
            events=x.events,
            conversation_kinds=dict(x.conversation_kinds),
            recipients=dict(x.recipients),
        )
        for x in available
    ]


def _types(edge_type: list[EdgeType] | None) -> tuple[EdgeType, ...]:
    chosen = set(edge_type or DEFAULT_EDGE_TYPES)
    return tuple(t for t in EDGE_TYPES if t in chosen)


def _view(
    svc: Services,
    store: CaseStore,
    case: dict[str, Any],
    scope: EvidenceScope,
    focus: str,
    types: Sequence[EdgeType],
    include_assumed: bool,
) -> tuple[list[_Loaded], list[_Loaded], EgoView]:
    loaded, available = load_scope(svc, store, case, scope, _cached_load)
    unreadable = [
        unreadable_capability(x.source.file_id, x.source.importer)
        for x in loaded
        if x.problem is not None
    ]
    view = ego_view(_sources(available), unreadable, focus, scope, types, include_assumed)
    if view is None:
        if len(available) < len(loaded):
            raise ApiError(
                409,
                "source_unavailable",
                "The focus account is not in a readable exhibit of this scope.",
            )
        raise ApiError(422, "unknown_account_ref", "The focus account is not in these exhibits.")
    return loaded, available, view


def _query_digest(scope: EvidenceScope, **parts: Any) -> str:
    return digest_id({"scope": scope.digest(), **parts})


def _next(snapshot_id: str, query: str, availability: str, end: int, total: int) -> str | None:
    return _encode_cursor(snapshot_id, query, availability, end) if end < total else None


@cases_router.get(
    "/{case_id}/communications",
    response_model=CaseCommunicationsResponse,
    responses=error_responses(400, 404, 409, 422),
    summary="Observed direct, reply and group co-posting edges of one account (no text)",
)
def case_communications(
    case_id: CaseIdPath,
    response: Response,
    svc: Svc,
    store: Store,
    focus: Focus,
    file_id: FileIds = None,
    start: Start = None,
    end: End = None,
    include_assumed: IncludeAssumed = False,
    edge_type: EdgeTypes = None,
    graph_limit: Annotated[int, Query(ge=1, le=GRAPH_NEIGHBORS_MAX)] = GRAPH_NEIGHBORS_MAX,
    snapshot_id: Annotated[str | None, Query(pattern=DIGEST_ID_PATTERN)] = None,
) -> CaseCommunicationsResponse:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    snapshot, scope = _scope(case, snapshot_id, file_id, start, end)
    types = _types(edge_type)
    loaded, available, view = _view(svc, store, case, scope, focus, types, include_assumed)
    payload = CommunicationsPayload(
        focus=view.focus,
        time_scope="dated_range" if scope.undated == "exclude" else "all_observations",
        edge_types_requested=types,
        sources=view.sources,
        edge_types=view.edge_types,
        n_neighbors=len(view.neighbors),
        n_edges=len(view.edges),
        n_distinct_records=view.n_distinct_records,
        graph_limit=graph_limit,
        graph=view.neighbors[:graph_limit],
        n_neighbors_omitted=max(0, len(view.neighbors) - graph_limit),
        focus_counts=view.focus_counts,
        replies=view.replies,
        direct=view.direct,
        recipients=view.recipients,
    )
    reasons: list[str] = []
    if len(available) < len(loaded):
        reasons.append("source_unavailable")
    unsupported = [s for s in view.edge_types if s.requested and s.status == "unavailable"]
    if unsupported:
        reasons.append("edge_type_unavailable")
    status = "unavailable" if len(unsupported) == len(types) else "partial" if reasons else "ready"
    window = TimeWindow(scope, include_assumed)
    events = [
        e for x in available for e in x.events if window.admits(e.ref.file_id, "", e.timestamp)
    ]
    result = CommunicationsResult.seal(
        feature=COMMUNICATIONS_FEATURE,
        feature_revision=RELATIONSHIPS_REVISION,
        case_id=case_id,
        snapshot_id=snapshot.snapshot_id,
        scope=scope,
        config_sha256=sha256_hex(
            canonical(
                {
                    "relationships": RELATIONSHIPS_REVISION,
                    "projection": PROJECTION_REVISION,
                    "parser_version": PARSER_VERSION,
                    "focus": focus,
                    "edge_types": list(types),
                    "graph_limit": graph_limit,
                    "include_assumed": include_assumed,
                }
            )
        ),
        status=status,
        reasons=tuple(reasons),
        observation_class="observed_fact",
        coverage=coverage_counts(events, (x.n_unparsed for x in available)),
        payload=payload,
    )
    return CaseCommunicationsResponse(
        snapshot=snapshot,
        sources=[_status(x) for x in loaded],
        result=result,
        time_policy=TimelineTimePolicy.of(include_assumed),
    )


@cases_router.get(
    "/{case_id}/communications/edges",
    response_model=CommunicationEdgesPage,
    responses=error_responses(400, 404, 409, 422),
    summary="The complete, paged edge table of one account's communications view (no text)",
)
def case_communication_edges(
    case_id: CaseIdPath,
    response: Response,
    svc: Svc,
    store: Store,
    focus: Focus,
    snapshot_id: SnapshotRequired,
    file_id: FileIds = None,
    start: Start = None,
    end: End = None,
    include_assumed: IncludeAssumed = False,
    edge_type: EdgeTypes = None,
    sort: EdgeSort = "evidence",
    q: Search = None,
    limit: Limit = 50,
    cursor: Cursor = None,
) -> CommunicationEdgesPage:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    snapshot, scope = _scope(case, snapshot_id, file_id, start, end)
    types = _types(edge_type)
    query = _query_digest(
        scope, focus=focus, types=list(types), sort=sort, q=q, include_assumed=include_assumed
    )
    position, c_availability = (
        (0, None) if cursor is None else cursor_position(cursor, snapshot.snapshot_id, query)
    )
    loaded, _, view = _view(svc, store, case, scope, focus, types, include_assumed)
    availability = check_availability(loaded, cursor, c_availability)
    needle = None if q is None else q.casefold()
    rows = sort_edges(
        (e for e in view.edges if needle is None or needle in e.neighbor.label.casefold()), sort
    )
    page = rows[position : position + limit]
    return CommunicationEdgesPage(
        snapshot_id=snapshot.snapshot_id,
        scope=scope,
        focus=view.focus,
        edge_types_requested=list(types),
        sort=sort,
        sources=[_status(x) for x in loaded],
        edges=page,
        n_edges=len(rows),
        next_cursor=_next(
            snapshot.snapshot_id, query, availability, position + len(page), len(rows)
        ),
    )


@cases_router.get(
    "/{case_id}/communications/edges/{edge_id}/records",
    response_model=CommunicationEdgeRecordsPage,
    responses=error_responses(400, 404, 409, 422),
    summary="The records behind one communications edge, as metadata pages (never text)",
)
def case_communication_edge_records(
    case_id: CaseIdPath,
    edge_id: Annotated[str, Path(pattern=DIGEST_ID_PATTERN)],
    response: Response,
    svc: Svc,
    store: Store,
    focus: Focus,
    snapshot_id: SnapshotRequired,
    file_id: FileIds = None,
    start: Start = None,
    end: End = None,
    include_assumed: IncludeAssumed = False,
    limit: Limit = 50,
    cursor: Cursor = None,
) -> CommunicationEdgeRecordsPage:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    snapshot, scope = _scope(case, snapshot_id, file_id, start, end)
    query = _query_digest(scope, focus=focus, edge=edge_id, include_assumed=include_assumed)
    position, c_availability = (
        (0, None) if cursor is None else cursor_position(cursor, snapshot.snapshot_id, query)
    )
    loaded, _, view = _view(svc, store, case, scope, focus, EDGE_TYPES, include_assumed)
    availability = check_availability(loaded, cursor, c_availability)
    edge = next((e for e in view.edges if e.edge_id == edge_id), None)
    if edge is None:
        raise ApiError(404, "edge_not_found", "No edge of this account has that id here.")
    rows = view.records(edge_id)
    page = rows[position : position + limit]
    conversations = view.conversations(edge_id) if edge.edge_type == "co_post" else []
    return CommunicationEdgeRecordsPage(
        snapshot_id=snapshot.snapshot_id,
        scope=scope,
        focus=view.focus,
        edge=edge,
        sources=[_status(x) for x in loaded],
        records=page,
        n_records=len(rows),
        conversations=conversations[:CO_POST_CONVERSATIONS_MAX],
        n_conversations=len(conversations),
        next_cursor=_next(
            snapshot.snapshot_id, query, availability, position + len(page), len(rows)
        ),
    )


@cases_router.get(
    "/{case_id}/communications/accounts",
    response_model=CommunicationAccountsPage,
    responses=error_responses(400, 404, 409, 422),
    summary="The scoped accounts a communications view can focus on (exhibit-scoped, no text)",
)
def case_communication_accounts(
    case_id: CaseIdPath,
    response: Response,
    svc: Svc,
    store: Store,
    snapshot_id: SnapshotRequired,
    file_id: FileIds = None,
    start: Start = None,
    end: End = None,
    include_assumed: IncludeAssumed = False,
    q: Search = None,
    limit: Limit = 50,
    cursor: Cursor = None,
) -> CommunicationAccountsPage:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    snapshot, scope = _scope(case, snapshot_id, file_id, start, end)
    query = _query_digest(scope, accounts=True, q=q, include_assumed=include_assumed)
    position, c_availability = (
        (0, None) if cursor is None else cursor_position(cursor, snapshot.snapshot_id, query)
    )
    loaded, available = load_scope(svc, store, case, scope, _cached_load)
    availability = check_availability(loaded, cursor, c_availability)
    window = TimeWindow(scope, include_assumed)
    found: dict[str, tuple[CommunicationAccount, list[int]]] = {}
    basis: dict[str, IdentityBasis] = {}
    for x in available:
        for e in x.events:
            ref = e.account.account_ref
            if ref not in found:
                basis[ref] = event_identity_basis(e)
                found[ref] = (
                    CommunicationAccount(
                        account=e.account,
                        label=e.account_label,
                        file_id=e.ref.file_id,
                        importer=e.importer,
                    ),
                    [0],
                )
            if window.admits(e.ref.file_id, ref, e.timestamp):
                found[ref][1][0] += 1
    needle = None if q is None else q.casefold()
    rows = sorted(
        (
            CommunicationAccountSummary(account=a, n_records=n[0])
            for a, n in found.values()
            if needle is None or needle in a.label.casefold()
        ),
        key=lambda s: (
            exhibit_number(s.account.file_id),
            s.account.label,
            s.account.account.account_ref,
        ),
    )
    page = rows[position : position + limit]
    return CommunicationAccountsPage(
        snapshot_id=snapshot.snapshot_id,
        scope=scope,
        sources=[_status(x) for x in loaded],
        accounts=page,
        n_accounts=len(rows),
        next_cursor=_next(
            snapshot.snapshot_id, query, availability, position + len(page), len(rows)
        ),
        identity_basis={
            s.account.account.account_ref: basis[s.account.account.account_ref] for s in page
        },
    )
