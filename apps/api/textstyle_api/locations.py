"""Location points of a case with their stated precision (review platform RP08).

`POST /v1/cases/{case_id}/locations` reads every scoped exhibit whose reader provides the
`location` field (location CSVs, PNG images with an EXIF GPS IFD) and returns each point as
its source states it: coordinates as written, accuracy radius in metres when stated, the
coordinate source, the datum when stated, the time as written with whether it states its
offset. It is an `AnalysisResult` (`case_locations`, `observed_fact`) bound to the snapshot.

- Points are records (or images) named by ordinary `ArtifactRef`s, so each one opens its source
  record through the RP03 routes. A point that can't be plotted (absent, incomplete, unreadable
  or out-of-range coordinates) is still listed with its reason.
- Scope: exhibits, kinds and dates as the artifact table reads them. A point with a UTC time
  (explicit offset, or EXIF GPS time) is inside or outside the dates; a point with none follows
  the undated policy. An account filter leaves no point (points have no account).
- Coordinates are record values, so the read is recorded as viewed (`content_viewed`, kind
  `artifact_locations`, one event per exhibit with its hash, revision and point count) before
  anything is returned; the request body holds only the scope (never a value) and nothing read
  is logged or echoed.

Nothing is snapped, rounded, interpolated or inferred, and no place name is derived.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime
from typing import Any, cast

from fastapi import Response
from pydantic import Field
from textstyle_core.artifact_times import (
    ARTIFACT_TIME_REVISION,
    PlacedTime,
    image_time,
    location_time,
)
from textstyle_core.ingest.artifact_readers import ARTIFACT_PROJECTION_REVISION
from textstyle_core.ingest.location_records import LocationReading, read_location_csv
from textstyle_core.schemas import UndatedPolicy
from textstyle_core.schemas.artifacts import (
    ArtifactKind,
    ArtifactRef,
    FieldStatus,
    ImageLocator,
    RecordLocator,
)
from textstyle_core.schemas.evidence import (
    DIGEST_ID_PATTERN,
    SCOPE_ACCOUNTS_MAX,
    SCOPE_FILES_MAX,
    CoverageCount,
    EvidenceScope,
    _Frozen,
    exhibit_number,
)
from textstyle_core.schemas.locations import (
    LOCATION_POINTS_MAX,
    LOCATIONS_FEATURE,
    CaseLocationsResponse,
    LocationExhibit,
    LocationPoint,
    LocationsPayload,
    LocationsResult,
)

from .audit import canonical, sha256_hex
from .case_manifest import read_artifact_exhibit
from .cases import CaseIdPath, CaseStore, Store, _audit_failed, _get, artifact_entries, cases_router
from .errors import error_responses
from .evidence_events import resolve_scope

LOCATIONS_REVISION = "2"
"""2: points are placed by `artifact_times` (one rule with the artifact table): a zoneless CSV
time is assumed and dated, an image point takes its EXIF capture time, not its GPS stamp."""
_LOCATION_READERS = ("location_csv", "image_png")


class CaseLocationsRequest(_Frozen):
    """The scope to read points for (exhibits, kinds, UTC dates, undated policy, snapshot)."""

    file_ids: list[str] = Field(default_factory=list, max_length=SCOPE_FILES_MAX)
    account_refs: list[str] = Field(default_factory=list, max_length=SCOPE_ACCOUNTS_MAX)
    kinds: list[ArtifactKind] = Field(default_factory=list, max_length=7)
    start: datetime | None = None
    end: datetime | None = None
    undated: UndatedPolicy = "include"
    snapshot_id: str | None = Field(default=None, pattern=DIGEST_ID_PATTERN)


def _admits(scope: EvidenceScope, p: LocationPoint) -> bool:
    """A point's placed time against the scope's dates, exactly as the artifact table admits
    its row (exhibits and accounts are checked before)."""
    return scope.admits(p.ref.file_id, "", p.timestamp)


def _point(
    ref: ArtifactRef,
    kind: Any,
    r: LocationReading,
    *,
    placed: PlacedTime,
    native_id: str | None = None,
    source_line: int | None = None,
) -> LocationPoint:
    ts = placed.timestamp
    assert ts is not None  # a CSV or image time is always placed or unknown, never native only
    explicit = ts.utc if ts.status == "explicit" else None
    return LocationPoint(
        ref=ref,
        artifact_id=ref.artifact_id(),
        kind=kind,
        native_id=native_id,
        source_line=source_line,
        coordinate_status=r.coordinate_status,
        lat=r.lat,
        lon=r.lon,
        lat_written=r.lat_written,
        lon_written=r.lon_written,
        accuracy_status=r.accuracy_status,
        accuracy_m=r.accuracy_m,
        accuracy_written=r.accuracy_written,
        coordinate_source=r.source,
        source_basis="exif_gps_ifd" if kind == "image" else "source_column",
        datum=r.datum,
        time_written=placed.written,
        time_status=_TIME_STATUS[ts.status] if ts.status != "unknown" else _unknown(ts),
        utc=explicit,
        timestamp=ts,
        conversions=tuple(c for c in r.conversions if c != "utc_from_gps_stamp")
        + (("utc_from_offset",) if explicit and kind == "image" else ()),
    )


_TIME_STATUS: dict[str, Any] = {"explicit": "explicit_offset", "assumed": "no_offset"}


def _unknown(ts: Any) -> Any:
    return "absent" if ts.reason == "absent" else "unreadable"


def _flag_conflicts(points: list[LocationPoint]) -> list[LocationPoint]:
    """Mark points that share a native id with a point at other coordinates (both kept)."""
    coords: dict[str, set[tuple[float, float]]] = {}
    for p in points:
        if p.native_id is not None and p.lat is not None and p.lon is not None:
            coords.setdefault(p.native_id, set()).add((p.lat, p.lon))
    return [
        p.model_copy(update={"conflict": True})
        if p.native_id is not None and len(coords.get(p.native_id, ())) > 1
        else p
        for p in points
    ]


def _exhibit_points(
    store: CaseStore, case_id: str, entry: dict[str, Any]
) -> tuple[LocationExhibit, list[LocationPoint], bytes | None]:
    read = read_artifact_exhibit(store, case_id, entry)
    x = read.exhibit
    src = x.source
    status = cast(
        FieldStatus,
        next((c.status for c in x.capabilities.fields if c.name == "location"), "unknown"),
    )

    def summary(n: int) -> LocationExhibit:
        return LocationExhibit(
            file_id=src.file_id, reader=entry["reader"], state=x.state, location=status, n_points=n
        )

    csv_file = entry["reader"] == "location_csv"
    # An image with a GPS IFD is listed whether or not it reads (`unknown`: present, unreadable).
    if x.state != "readable" or (status == "absent_in_source" and not csv_file):
        return summary(0), [], None
    data = store.file_bytes(case_id, src.file_id)
    if data is None or sha256_hex(data) != src.file_sha256:
        return summary(0), [], None

    def ref(locator: Any) -> ArtifactRef:
        return ArtifactRef(
            case_id=case_id,
            file_id=src.file_id,
            file_sha256=src.file_sha256,
            parse_revision=src.parse_revision,
            locator=locator,
        )

    points: list[LocationPoint] = []
    if csv_file:
        for rec in read_location_csv(data):
            loc = RecordLocator(
                record_index=rec.record_index,
                source_line=rec.source_line,
                native_record_id=rec.native_record_id,
                native_time=rec.reading.time_written or "",
            )
            points.append(
                _point(
                    ref(loc),
                    "record",
                    rec.reading,
                    placed=location_time(
                        rec.reading.time_written or "",
                        "absent" if rec.reading.time_status == "absent" else "read",
                    ),
                    native_id=rec.native_record_id,
                    source_line=rec.source_line,
                )
            )
    else:
        gps = None if read.image is None else read.image.gps
        if gps is not None:
            meta = read.image
            assert meta is not None
            points.append(_point(ref(ImageLocator()), "image", gps, placed=image_time(meta.time)))
    return summary(len(points)), _flag_conflicts(points), data


def _record_view(
    store: CaseStore, case_id: str, point: LocationPoint, data: bytes, n_shown: int
) -> None:
    try:
        store.record(
            case_id,
            "content_viewed",
            kind="artifact_locations",
            file_id=point.ref.file_id,
            file_sha256=sha256_hex(data),
            parse_revision=point.ref.parse_revision,
            n_shown=n_shown,
        )
    except OSError:
        raise _audit_failed() from None


@cases_router.post(
    "/{case_id}/locations",
    response_model=CaseLocationsResponse,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Location points in scope with their stated precision (recorded as viewed first)",
)
def case_locations(
    case_id: CaseIdPath, body: CaseLocationsRequest, response: Response, store: Store
) -> CaseLocationsResponse:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    snapshot, scope = resolve_scope(
        case,
        body.snapshot_id,
        body.file_ids,
        body.account_refs,
        start=body.start,
        end=body.end,
        undated=body.undated,
    )
    kinds = set(body.kinds)
    exhibits: list[LocationExhibit] = []
    shown: list[tuple[list[LocationPoint], bytes]] = []
    n_outside = 0
    entries = sorted(
        (a for a in artifact_entries(case) if a["reader"] in _LOCATION_READERS),
        key=lambda a: exhibit_number(a["file_id"]),
    )
    for entry in entries:
        if scope.file_ids and entry["file_id"] not in scope.file_ids:
            continue
        summary, points, data = _exhibit_points(store, case_id, entry)
        if entry["reader"] == "image_png" and summary.location == "absent_in_source":
            exhibits.append(summary)
            continue
        kind = "record" if entry["reader"] == "location_csv" else "image"
        if scope.account_refs or (kinds and kind not in kinds):
            points = []
        kept = [p for p in points if _admits(scope, p)]
        n_outside += len(points) - len(kept)
        exhibits.append(summary.model_copy(update={"n_points": len(kept)}))
        if kept and data is not None:
            shown.append((kept, data))

    points = [p for kept, _ in shown for p in kept]
    truncated = len(points) > LOCATION_POINTS_MAX
    points = points[:LOCATION_POINTS_MAX]
    unreadable = [x for x in exhibits if x.state != "readable"]
    status_n = Counter(p.coordinate_status for p in points)
    acc_n = Counter(p.accuracy_status for p in points)
    reasons = (
        *(("source_unavailable",) if unreadable else ()),
        *(("too_many_points",) if truncated else ()),
    )
    result = LocationsResult.seal(
        feature=LOCATIONS_FEATURE,
        feature_revision=LOCATIONS_REVISION,
        case_id=case_id,
        snapshot_id=snapshot.snapshot_id,
        scope=scope,
        config_sha256=sha256_hex(
            canonical(
                {
                    "locations": LOCATIONS_REVISION,
                    "artifact_projection": ARTIFACT_PROJECTION_REVISION,
                    "artifact_time": ARTIFACT_TIME_REVISION,
                    "kinds": sorted(kinds),
                }
            )
        ),
        status="partial" if reasons else "ready",
        reasons=reasons,
        observation_class="observed_fact",
        coverage=(
            CoverageCount(name="points", count=len(points), unit="points"),
            CoverageCount(name="points_plotted", count=status_n["read"], unit="points"),
            CoverageCount(
                name="points_not_plotted", count=len(points) - status_n["read"], unit="points"
            ),
            CoverageCount(name="accuracy_stated", count=acc_n["stated"], unit="points"),
            CoverageCount(
                name="accuracy_not_stated",
                count=acc_n["not_stated"] + acc_n["unreadable"],
                unit="points",
            ),
            CoverageCount(
                name="points_no_utc",
                count=sum(p.timestamp.utc is None for p in points),
                unit="points",
            ),
            CoverageCount(name="points_outside_dates", count=n_outside, unit="points"),
        ),
        payload=LocationsPayload(
            points=tuple(points),
            exhibits=tuple(exhibits),
            n_outside_dates=n_outside,
            truncated=truncated,
        ),
    )
    # Recorded before anything is returned: no unrecorded viewing (500 and no points on failure).
    left = LOCATION_POINTS_MAX
    for kept, data in shown:
        n = min(len(kept), left)
        if n:
            _record_view(store, case_id, kept[0], data, n)
        left -= n
    return CaseLocationsResponse(snapshot=snapshot, result=result)
