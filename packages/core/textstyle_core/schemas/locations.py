"""Location points with their stated precision (review platform RP08).

A location point is a record (or an image) whose reader provides the `location` field: it is
named by an ordinary `ArtifactRef` (record or image locator), not by a new locator kind. Each
point carries what its source states and how sure it is: the coordinates as written and their
status, the accuracy radius in metres when stated, where the coordinate came from, the datum
when stated, and the time as written with whether it states its offset. An absent or unreadable
value stays visible as such. Nothing is snapped, interpolated or inferred; the only derived
values are exact conversions, listed per point (`conversions`).

The result is an `AnalysisResult` (`case_locations`, `observed_fact`) whose payload is
`LocationsPayload`, bound to the case snapshot and the scope it was read for.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field

from .artifacts import ArtifactRef, ExhibitState, FieldStatus
from .evidence import DIGEST_ID_PATTERN, AnalysisResult, CaseSnapshot, Timestamp, _Frozen

LOCATIONS_FEATURE = "case_locations"
LOCATIONS_PAYLOAD_VERSION: Literal["locations-v2"] = "locations-v2"
"""v2 (full-site review): every point carries `timestamp`, the placement its artifact-table row
has; an image point's time is its EXIF capture time, as in every other view."""
LOCATION_POINTS_MAX = 5_000
LOCATION_TEXT_MAX = 64

CoordinateStatus = Literal["read", "absent", "incomplete", "unreadable", "out_of_range"]
"""`read`: both coordinates written and within range; `absent`: neither written;
`incomplete`: only one; `unreadable`: not decimal degrees (or a GPS IFD that can't be read);
`out_of_range`: outside ±90 / ±180. Only `read` points are plotted."""
AccuracyStatus = Literal["stated", "not_stated", "unreadable"]
LocationTimeStatus = Literal[
    "explicit_offset", "utc_by_format", "no_offset", "absent", "unreadable"
]
"""`explicit_offset`: written with `Z` or ±hh:mm, so it has a UTC instant; `utc_by_format`:
EXIF GPS date and time, UTC by the standard; `no_offset`: a local reading with no offset, so no
UTC instant; `absent` / `unreadable`: no usable time."""
Conversion = Literal["decimal_from_dms", "utc_from_offset", "utc_from_gps_stamp"]
SourceBasis = Literal["source_column", "exif_gps_ifd"]
"""Where the coordinate source label comes from: the file's `source` column as written, or the
image's EXIF GPS IFD."""


class LocationPoint(_Frozen):
    ref: ArtifactRef
    artifact_id: str = Field(pattern=DIGEST_ID_PATTERN)
    kind: Literal["record", "image"]
    native_id: str | None = Field(default=None, max_length=LOCATION_TEXT_MAX)
    source_line: int | None = Field(default=None, ge=1)
    coordinate_status: CoordinateStatus
    lat: float | None = Field(default=None, ge=-90, le=90)
    lon: float | None = Field(default=None, ge=-180, le=180)
    lat_written: str | None = Field(default=None, max_length=LOCATION_TEXT_MAX)
    lon_written: str | None = Field(default=None, max_length=LOCATION_TEXT_MAX)
    accuracy_status: AccuracyStatus
    accuracy_m: float | None = Field(default=None, gt=0)
    """The stated horizontal accuracy radius in metres (None unless stated)."""
    accuracy_written: str | None = Field(default=None, max_length=LOCATION_TEXT_MAX)
    coordinate_source: str | None = Field(default=None, max_length=LOCATION_TEXT_MAX)
    source_basis: SourceBasis
    datum: str | None = Field(default=None, max_length=LOCATION_TEXT_MAX)
    """The geodetic datum as stated; None = not stated (never assumed)."""
    time_written: str | None = Field(default=None, max_length=LOCATION_TEXT_MAX)
    """The time the point is placed by, as written: a CSV point's `time` cell; an image's EXIF
    capture time (never its GPS stamp, which no other view reads)."""
    time_status: LocationTimeStatus
    utc: datetime | None = None
    """The explicit instant only (written with its offset). A zoneless time has none here."""
    timestamp: Timestamp
    """Where the point sits on the UTC clock, exactly as its artifact-table row (Evidence, the
    detail pane, the Timeline): `explicit` with an offset, `assumed` (`zoneless_read_as_utc`)
    without one, `unknown` (absent or unreadable). The scope's dates admit it by this time."""
    conversions: tuple[Conversion, ...] = ()
    conflict: bool = False
    """Another point of the same exhibit has the same native id and other coordinates."""


class LocationExhibit(_Frozen):
    """A scoped exhibit whose reader can read location, and what it gave."""

    file_id: str
    reader: str
    state: ExhibitState
    location: FieldStatus
    n_points: int = Field(ge=0)


class LocationsPayload(_Frozen):
    payload_version: Literal["locations-v2"] = LOCATIONS_PAYLOAD_VERSION
    points: tuple[LocationPoint, ...]
    """Every point in scope, in exhibit then record order (plotted or not)."""
    exhibits: tuple[LocationExhibit, ...]
    n_outside_dates: int = Field(ge=0)
    """Points with a UTC time outside the scope's dates (not listed)."""
    truncated: bool = False


class LocationsResult(AnalysisResult):
    """`AnalysisResult` with the locations payload typed (same JSON and `result_id`)."""

    payload: LocationsPayload  # type: ignore[assignment]


class CaseLocationsResponse(_Frozen):
    snapshot: CaseSnapshot
    result: LocationsResult
