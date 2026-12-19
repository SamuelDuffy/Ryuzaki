"""Wire types of the combined timeline routes (RP11). The payload contract lives in
textstyle_core.schemas.timeline_mixed; these are only the response envelopes."""

from __future__ import annotations

from typing import Literal

from textstyle_core.schemas import CaseSnapshot
from textstyle_core.schemas.timeline import TimelineSelection
from textstyle_core.schemas.timeline_mixed import MixedTimelineResult

from .transport import _Out
from .transport_artifacts import ArtifactRow, ArtifactScope, ArtifactSourceStatus

MIXED_RECORDS_PAGE_MAX = 200


class CaseMixedTimelineResponse(_Out):
    """Combined timeline counts for one scope of the case's current snapshot. `sources` lists
    every scoped exhibit of every type; an unreadable one makes `result.status` `partial`."""

    snapshot: CaseSnapshot
    sources: list[ArtifactSourceStatus]
    result: MixedTimelineResult


class MixedTimelineRecordsPage(_Out):
    """One page of the records behind a combined timeline count: artifact-table rows (metadata
    only), in the artifact table's order. `n_records` is the whole selection and equals the
    count it drills into when scope, policy and snapshot match; `n_by_kind` splits it by type."""

    snapshot_id: str
    scope: ArtifactScope
    selection: TimelineSelection
    sources: list[ArtifactSourceStatus]
    rows: list[ArtifactRow]
    n_records: int
    n_by_kind: dict[str, int]
    next_cursor: str | None = None


TimelinePlacement = Literal[
    "counted", "assumed_not_counted", "outside_range", "undated", "outside_scope", "not_found"
]
"""Where one item sits in a combined timeline: in a bucket's count; dated by an assumed time the
policy does not count; dated outside the range; on the undated list; left out by the exhibit,
account or type filter; not in this snapshot."""


class MixedTimelineLocate(_Out):
    """Where one selected item (the workspace's `x` or `m` key) sits in the combined timeline of
    a scope, so the Timeline can mark its bucket. Metadata only."""

    snapshot_id: str
    item: str
    placement: TimelinePlacement
    row: ArtifactRow | None = None
