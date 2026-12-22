"""Video structure review of one MP4 exhibit (wave 7 gap 4, experimental; extends BT02).

`POST /v1/cases/{case_id}/exhibits/{file_id}/video-structure` reads one kept `mp4_timing`
exhibit's boxes and coded-sample framing (no frame decoded) and returns a `video_structure`
AnalysisResult (`derived_measurement`, payload status `experimental`) bound to the case snapshot:
the container and track facts as written, codec and framing warnings, and timestamp
discontinuity observations at exact frame, PTS and byte positions, each with its alternate
explanations. No edit or authenticity verdict is made.

The original bytes are read as kept when the exhibit was added and checked against the SHA-256
recorded then; nothing is written. Metadata only (no sample bytes, no filename). Errors use the
repository envelope with fixed codes; nothing from the file is echoed.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import Response
from pydantic import BaseModel, ConfigDict, Field
from ryuzaki_core.ingest.mp4_structure import MP4_STRUCTURE_VERSION, read_structure
from ryuzaki_core.ingest.mp4_timing import MP4_TIMING_VERSION, Mp4Error
from ryuzaki_core.schemas import CoverageCount, EvidenceScope
from ryuzaki_core.schemas.video_structure import (
    VIDEO_STRUCTURE_FEATURE,
    CaseVideoStructureResponse,
    OriginalBytes,
    VideoStructurePayload,
    VideoStructureResult,
)
from ryuzaki_core.schemas.video_timing import GAP_FACTOR

from .audit import canonical, sha256_hex
from .cases import CaseIdPath, FileIdPath, Store, _get, artifact_entries, cases_router
from .errors import ApiError, error_responses
from .evidence_events import _snapshot_changed, case_snapshot
from .video_timing import READER, _kept


class VideoStructureRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    snapshot_id: Annotated[str | None, Field(pattern=r"^[0-9a-f]{32}$")] = None


@cases_router.post(
    "/{case_id}/exhibits/{file_id}/video-structure",
    response_model=CaseVideoStructureResponse,
    responses=error_responses(400, 404, 409, 422),
    summary="Container, track and codec structure of one MP4 video exhibit, with timestamp "
    "discontinuity observations (experimental; no edit verdict)",
)
def video_structure(
    case_id: CaseIdPath,
    file_id: FileIdPath,
    body: VideoStructureRequest,
    response: Response,
    store: Store,
) -> CaseVideoStructureResponse:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    snapshot = case_snapshot(case)
    if body.snapshot_id is not None and body.snapshot_id != snapshot.snapshot_id:
        raise _snapshot_changed()
    entry = next((e for e in artifact_entries(case) if e["file_id"] == file_id), None)
    if entry is None:
        raise ApiError(404, "exhibit_not_found", "This case has no such non-message exhibit.")
    if entry.get("reader") != READER:
        raise ApiError(422, "not_video_exhibit", "This exhibit is not read as an MP4 video.")
    data = _kept(store, case_id, entry)
    if data is None:
        raise ApiError(409, "source_unavailable", "The exhibit can't be read as it was added.")
    try:
        read = read_structure(data)
    except Mp4Error:
        raise ApiError(
            409, "source_unavailable", "The exhibit can't be read as it was added."
        ) from None

    payload = VideoStructurePayload(
        reader=READER,
        reader_version=MP4_TIMING_VERSION,
        structure_version=MP4_STRUCTURE_VERSION,
        original=OriginalBytes(file_sha256=entry["sha256"], n_bytes=len(data)),
        container=read.container,
        tracks=read.tracks,
        warnings=read.warnings,
        streams=read.streams,
        candidates=read.candidates,
        candidates_truncated=read.candidates_truncated,
    )
    video = [t for t in read.tracks if t.handler == "vide"]
    not_ready = sorted(
        {f"track_{r}" for t in video for r in t.reasons}
        | {
            f"candidates_{s.reason}"
            for s in read.streams
            if s.reason and s.reason != "not_video_track"
        }
    )
    if not any(t.status == "readable" for t in video):
        status, reasons = "insufficient", ("no_readable_video_track", *not_ready)
    elif not_ready:
        status, reasons = "partial", tuple(not_ready)
    else:
        status, reasons = "ready", ()
    scope = EvidenceScope(case_id=case_id, snapshot_id=snapshot.snapshot_id, file_ids=(file_id,))
    result = VideoStructureResult.seal(
        feature=VIDEO_STRUCTURE_FEATURE,
        feature_revision=f"mp4-structure-{MP4_STRUCTURE_VERSION}.timing-{MP4_TIMING_VERSION}",
        case_id=case_id,
        snapshot_id=snapshot.snapshot_id,
        scope=scope,
        config_sha256=sha256_hex(
            canonical(
                {
                    "feature": VIDEO_STRUCTURE_FEATURE,
                    "structure_version": MP4_STRUCTURE_VERSION,
                    "reader_version": MP4_TIMING_VERSION,
                    "gap_factor": GAP_FACTOR,
                }
            )
        ),
        status=status,
        reasons=reasons,
        observation_class="derived_measurement",
        coverage=tuple(
            CoverageCount(
                name=f"samples_placed_stream_{t.stream_index}",
                count=(t.n_samples or 0) if t.status == "readable" else 0,
                unit="samples",
                denominator=t.n_samples,
                denominator_name="coded_samples",
            )
            for t in video
        ),
        payload=payload,
    )
    return CaseVideoStructureResponse(snapshot=snapshot, result=result)
