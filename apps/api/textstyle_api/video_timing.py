"""Original video timing of one MP4 exhibit (BT02, experimental).

`POST /v1/cases/{case_id}/exhibits/{file_id}/video-timing` reads one kept `mp4_timing`
exhibit's boxes (no frame decoded) and returns a `video_timing` AnalysisResult
(`derived_measurement`, payload status `experimental`) bound to the case snapshot: per stream
the time base and the frame -> PTS map, sync samples, frame durations and gaps. When the
exhibit carries the examiner's declaration `transcode_of`, the frame correspondence with that
original by presentation time is added (both mappings kept). Interval findings and the
correspondence are withheld, with fixed reason codes, when a timing map is not available.

Nothing is written; metadata only (no sample bytes, only a short digest). Errors use the
repository envelope with fixed codes; nothing from the file is echoed.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import Response
from pydantic import BaseModel, ConfigDict, Field
from textstyle_core.ingest.mp4_timing import (
    MP4_TIMING_VERSION,
    Mp4Error,
    TimingRead,
    read_timing,
)
from textstyle_core.ingest.video_correspondence import correspond, withheld
from textstyle_core.schemas import CoverageCount, EvidenceScope
from textstyle_core.schemas.video_timing import (
    GAP_FACTOR,
    VIDEO_TIMING_FEATURE,
    CaseVideoTimingResponse,
    Correspondence,
    VideoTimingPayload,
    VideoTimingResult,
)

from .audit import canonical, sha256_hex
from .cases import CaseIdPath, CaseStore, FileIdPath, Store, _get, artifact_entries, cases_router
from .errors import ApiError, error_responses
from .evidence_events import _snapshot_changed, artifact_source, case_snapshot

READER = "mp4_timing"


class VideoTimingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    snapshot_id: Annotated[str | None, Field(pattern=r"^[0-9a-f]{32}$")] = None


def _kept(store: CaseStore, case_id: str, entry: dict[str, Any]) -> bytes | None:
    try:
        data = store.file_bytes(case_id, entry["file_id"])
    except OSError:
        return None
    return data if data is not None and sha256_hex(data) == entry["sha256"] else None


def _link(
    store: CaseStore, case: dict[str, Any], file_id: str, target: str, transcode: TimingRead
) -> Correspondence:
    if target == file_id:
        return withheld(target, "link_to_self")
    entry = next((e for e in artifact_entries(case) if e["file_id"] == target), None)
    if entry is None:
        return withheld(target, "link_target_missing")
    if entry.get("reader") != READER:
        return withheld(target, "link_target_not_video")
    src = artifact_source(entry)
    ref = {"sha256": src.file_sha256, "parse_revision": src.parse_revision}
    data = _kept(store, case["case_id"], entry)
    if data is None:
        return withheld(target, "link_target_unreadable", **ref)
    try:
        original = read_timing(data)
    except Mp4Error:
        return withheld(target, "link_target_unreadable", **ref)
    return correspond(
        original,
        transcode,
        original_file_id=target,
        original_file_sha256=src.file_sha256,
        original_parse_revision=src.parse_revision,
    )


@cases_router.post(
    "/{case_id}/exhibits/{file_id}/video-timing",
    response_model=CaseVideoTimingResponse,
    responses=error_responses(400, 404, 409, 422),
    summary="Timing map of one MP4 video exhibit, and its declared transcode link (experimental)",
)
def video_timing(
    case_id: CaseIdPath,
    file_id: FileIdPath,
    body: VideoTimingRequest,
    response: Response,
    store: Store,
) -> CaseVideoTimingResponse:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    snapshot = case_snapshot(case)
    if body.snapshot_id is not None and body.snapshot_id != snapshot.snapshot_id:
        raise _snapshot_changed()
    entries = artifact_entries(case)
    entry = next((e for e in entries if e["file_id"] == file_id), None)
    if entry is None:
        raise ApiError(404, "exhibit_not_found", "This case has no such non-message exhibit.")
    if entry.get("reader") != READER:
        raise ApiError(422, "not_video_exhibit", "This exhibit is not read as an MP4 video.")
    data = _kept(store, case_id, entry)
    if data is None:
        raise ApiError(409, "source_unavailable", "The exhibit can't be read as it was added.")
    try:
        timing = read_timing(data)
    except Mp4Error:
        raise ApiError(
            409, "source_unavailable", "The exhibit can't be read as it was added."
        ) from None

    declared = (entry.get("declaration") or {}).get("transcode_of")
    link = _link(store, case, file_id, declared, timing) if declared else None
    linked = tuple(
        e["file_id"]
        for e in entries
        if (e.get("declaration") or {}).get("transcode_of") == file_id and e.get("reader") == READER
    )
    payload = VideoTimingPayload(
        reader=READER,
        reader_version=MP4_TIMING_VERSION,
        file_sha256=entry["sha256"],
        n_bytes=len(data),
        major_brand=timing.container.major_brand,
        movie_timescale=timing.container.movie_timescale,
        streams=tuple(s.stream for s in timing.streams),
        transcode_of=declared,
        linked_transcodes=linked,
        correspondence=link,
    )

    video = [s.stream for s in timing.video()]
    not_ready: list[str] = sorted({r for s in video for r in s.reasons})
    if link is not None and link.status == "withheld":
        not_ready += [f"correspondence_{r}" for r in link.reasons]
    if not any(s.status == "available" for s in video):
        status, reasons = "insufficient", ("no_available_timing_map", *not_ready)
    elif not_ready:
        status, reasons = "partial", tuple(not_ready)
    else:
        status, reasons = "ready", ()
    scope = EvidenceScope(case_id=case_id, snapshot_id=snapshot.snapshot_id, file_ids=(file_id,))
    result = VideoTimingResult.seal(
        feature=VIDEO_TIMING_FEATURE,
        feature_revision=f"mp4-timing-{MP4_TIMING_VERSION}",
        case_id=case_id,
        snapshot_id=snapshot.snapshot_id,
        scope=scope,
        config_sha256=sha256_hex(
            canonical(
                {
                    "feature": VIDEO_TIMING_FEATURE,
                    "reader_version": MP4_TIMING_VERSION,
                    "gap_factor": GAP_FACTOR,
                    "transcode_of": declared,
                }
            )
        ),
        status=status,
        reasons=reasons,
        observation_class="derived_measurement",
        coverage=tuple(
            CoverageCount(
                name=f"frames_presented_stream_{s.stream_index}",
                count=s.n_presented or 0,
                unit="frames",
                denominator=s.n_samples,
                denominator_name="coded_samples",
            )
            for s in video
        ),
        payload=payload,
    )
    return CaseVideoTimingResponse(snapshot=snapshot, result=result)
