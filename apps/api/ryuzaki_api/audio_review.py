"""Audio exhibit review (BT03): examiner tooling only, no detector.

- `POST /v1/cases/{case_id}/exhibits/{file_id}/audio-overview`: the WAV exhibit's format facts
  (read from its own chunks) and a deterministic, versioned waveform overview of one half-open
  sample range (`audio_overview` AnalysisResult, `derived_measurement`, payload status
  `descriptive`, bound to the case snapshot, `no-store`). The overview is reduced from the
  original samples, so it is recorded as viewed (`content_viewed`, kind
  `artifact_audio_overview`, with the range and bucket count) before it is returned. Format
  facts alone (an undecoded codec) are metadata and are not recorded.
- `GET  .../exhibits/{file_id}/audio-records`: the examiner's records for the recording: the
  declared recording conditions, the possible-discontinuity marks, and the sample ranges that
  carry an RP05 review state, bookmark or note.
- `POST .../exhibits/{file_id}/audio-marks` and `DELETE .../audio-marks/{mark_id}`: an examiner
  observation that a range may hold a discontinuity, with a reason from a closed list
  (`examiner_assertion`). Nothing proposes a mark.
- `PUT  .../exhibits/{file_id}/audio-conditions`: the examiner's declaration of the recording
  conditions (device, app, codec chain, acquisition notes); `base_revision` guards a stale tab.

The original bytes play through the audited `POST /artifacts/content` (whole exhibit). Storage:
`<case>/audio_review.json` (0600, atomic, under the case store's lock; deleted with the case).
Every change is recorded (`audio_mark_saved`, `audio_mark_deleted`, `audio_conditions_saved`)
with ids, the closed-list reason, and for the conditions only lengths and a SHA-256. If the
trail can't be written the previous file is restored and nothing is saved (500). Errors use
fixed codes; nothing from the file or the examiner's text is echoed or logged.
"""

from __future__ import annotations

import json
import logging
import uuid
from typing import Annotated, Any

from fastapi import Path as PathParam
from fastapi import Response
from pydantic import BaseModel, ConfigDict, Field
from ryuzaki_core.ingest.wav_audio import WAV_READER_VERSION, WavError, overview, read_wav
from ryuzaki_core.schemas import CoverageCount, EvidenceScope
from ryuzaki_core.schemas.artifacts import ArtifactRef, AudioRangeLocator
from ryuzaki_core.schemas.audio_review import (
    AUDIO_OVERVIEW_FEATURE,
    AUDIO_OVERVIEW_VERSION,
    BUCKETS_MAX,
    MARKS_MAX,
    AudioOverview,
    AudioOverviewPayload,
    AudioOverviewResult,
    CaseAudioOverviewResponse,
    DiscontinuityMark,
    DiscontinuityReason,
    RecordingConditions,
    RecordingConditionsIn,
)
from ryuzaki_core.schemas.evidence import DIGEST_ID_PATTERN

from .audit import canonical, sha256_hex
from .case_manifest import resolve_ref
from .cases import (
    CaseIdPath,
    CaseStore,
    FileIdPath,
    Store,
    _audit_failed,
    _get,
    _write_atomic,
    artifact_entries,
    cases_router,
)
from .errors import ApiError, error_responses, not_found
from .evidence_events import _snapshot_changed, artifact_source, case_snapshot
from .log_redaction import SafeStr
from .review_store import item_states, open_db
from .routes import Svc
from .transport_review import ReviewItemState

log = logging.getLogger("ryuzaki_api.audio_review")

READER = "audio_wav"
MarkIdPath = Annotated[str, PathParam(pattern=DIGEST_ID_PATTERN)]


# -- wire types -------------------------------------------------------------------------------


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _Out(BaseModel):
    model_config = ConfigDict(frozen=True)


class AudioOverviewRequest(_In):
    snapshot_id: Annotated[str | None, Field(pattern=r"^[0-9a-f]{32}$")] = None
    sample_start: int | None = Field(default=None, ge=0)
    sample_end: int | None = Field(default=None, gt=0)
    """Half-open frame range; omitted ends mean the whole recording."""
    buckets: int = Field(default=1000, ge=1, le=BUCKETS_MAX)
    include_overview: bool = True
    """False: the format facts only (metadata; nothing is recorded as viewed)."""


class AudioMarkIn(_In):
    ref: ArtifactRef
    reason: DiscontinuityReason


class AudioConditionsUpdate(_In):
    conditions: RecordingConditionsIn
    base_revision: int | None = Field(default=None, ge=1)
    """None for a first declaration, else the revision edited (409 when stale)."""


class AudioMarkOut(_Out):
    mark: DiscontinuityMark
    artifact_id: str
    stale: bool
    """The exhibit changed since the mark was made: its range no longer resolves."""


class AudioReviewRange(_Out):
    """A sample range with an RP05 review record (state, bookmark, tags or notes)."""

    ref: ArtifactRef
    item: ReviewItemState
    stale: bool


class AudioRecords(_Out):
    file_id: str
    file_sha256: str
    parse_revision: str
    conditions: RecordingConditions | None = None
    conditions_stale: bool = False
    """The conditions were declared on other bytes of this exhibit."""
    marks: tuple[AudioMarkOut, ...] = ()
    review_ranges: tuple[AudioReviewRange, ...] = ()


# -- storage ----------------------------------------------------------------------------------


def _path(store: CaseStore, case_id: str) -> Any:
    return store._case_dir(case_id) / "audio_review.json"


def _read_raw(store: CaseStore, case_id: str) -> bytes | None:
    try:
        return bytes(_path(store, case_id).read_bytes())
    except FileNotFoundError:
        return None


def _stored(store: CaseStore, case_id: str) -> dict[str, Any]:
    raw = _read_raw(store, case_id)
    if raw is None:
        return {"marks": [], "conditions": {}}
    try:
        data: dict[str, Any] = json.loads(raw)
        if not isinstance(data["marks"], list) or not isinstance(data["conditions"], dict):
            raise TypeError
    except (json.JSONDecodeError, KeyError, TypeError):
        log.warning("audio review records unreadable case=%s", SafeStr(case_id))
        raise ApiError(
            500, "internal_error", "The case's audio review records could not be read."
        ) from None
    return data


def _write_and_record(
    store: CaseStore, case_id: str, data: dict[str, Any], event: str, **fields: Any
) -> None:
    """Write the new file, then the trail entry; restore the old file if the trail fails."""
    path = _path(store, case_id)
    previous = _read_raw(store, case_id)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    _write_atomic(path, json.dumps(data, ensure_ascii=False).encode())
    try:
        store.record(case_id, event, **fields)
    except OSError:
        if previous is None:
            path.unlink(missing_ok=True)
        else:
            _write_atomic(path, previous)
        raise _audit_failed() from None


# -- helpers ----------------------------------------------------------------------------------


def _audio_entry(case: dict[str, Any], file_id: str) -> dict[str, Any]:
    entry = next((e for e in artifact_entries(case) if e["file_id"] == file_id), None)
    if entry is None:
        raise ApiError(404, "exhibit_not_found", "This case has no such non-message exhibit.")
    if entry.get("reader") != READER:
        raise ApiError(422, "not_audio_exhibit", "This exhibit is not read as a WAV recording.")
    return entry


def _kept(store: CaseStore, case_id: str, entry: dict[str, Any]) -> bytes:
    try:
        data = store.file_bytes(case_id, entry["file_id"])
    except OSError:
        data = None
    if data is None or sha256_hex(data) != entry["sha256"]:
        raise ApiError(409, "source_unavailable", "The exhibit can't be read as it was added.")
    return data


def _source_unavailable() -> ApiError:
    return ApiError(409, "source_unavailable", "The exhibit can't be read as it was added.")


# -- overview ---------------------------------------------------------------------------------


@cases_router.post(
    "/{case_id}/exhibits/{file_id}/audio-overview",
    response_model=CaseAudioOverviewResponse,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Format facts and a deterministic waveform overview of one WAV recording's sample "
    "range (descriptive; recorded as viewed)",
)
def audio_overview(
    case_id: CaseIdPath,
    file_id: FileIdPath,
    body: AudioOverviewRequest,
    response: Response,
    store: Store,
) -> CaseAudioOverviewResponse:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    snapshot = case_snapshot(case)
    if body.snapshot_id is not None and body.snapshot_id != snapshot.snapshot_id:
        raise _snapshot_changed()
    entry = _audio_entry(case, file_id)
    data = _kept(store, case_id, entry)
    try:
        read = read_wav(data)
    except WavError:
        raise _source_unavailable() from None
    fmt = read.format
    src = artifact_source(entry)
    ov: AudioOverview | None = None
    reasons: tuple[str, ...] = tuple(fmt.reasons)
    start = end = 0
    if fmt.waveform == "available" and fmt.n_frames and not body.include_overview:
        reasons = ("overview_not_requested",)
    elif fmt.waveform == "available" and fmt.n_frames:
        start = body.sample_start if body.sample_start is not None else 0
        end = body.sample_end if body.sample_end is not None else fmt.n_frames
        if not start < end <= fmt.n_frames:
            raise ApiError(422, "invalid_range", "The range is outside the recording.")
        try:
            ov = overview(read, data, start, end, body.buckets)
        except WavError as e:
            reasons = (e.code,)
    if ov is not None:
        # Reduced from the original samples: recorded before it is returned.
        try:
            store.record(
                case_id,
                "content_viewed",
                kind="artifact_audio_overview",
                file_id=file_id,
                file_sha256=src.file_sha256,
                parse_revision=src.parse_revision,
                sample_start=start,
                sample_end=end,
                buckets=len(ov.edges) - 1,
                n_shown=1,
            )
        except OSError:
            raise _audit_failed() from None
    payload = AudioOverviewPayload(
        reader=READER,
        reader_version=WAV_READER_VERSION,
        file_sha256=entry["sha256"],
        n_bytes=len(data),
        format=fmt,
        overview=ov,
    )
    status = (
        "ready"
        if ov is not None
        else "partial"
        if reasons == ("overview_not_requested",)
        else "insufficient"
    )
    scope = EvidenceScope(case_id=case_id, snapshot_id=snapshot.snapshot_id, file_ids=(file_id,))
    result = AudioOverviewResult.seal(
        feature=AUDIO_OVERVIEW_FEATURE,
        feature_revision=f"wav-{WAV_READER_VERSION}-overview-{AUDIO_OVERVIEW_VERSION}",
        case_id=case_id,
        snapshot_id=snapshot.snapshot_id,
        scope=scope,
        config_sha256=sha256_hex(
            canonical(
                {
                    "feature": AUDIO_OVERVIEW_FEATURE,
                    "reader_version": WAV_READER_VERSION,
                    "overview_version": AUDIO_OVERVIEW_VERSION,
                    "sample_start": start,
                    "sample_end": end,
                    "buckets": body.buckets,
                }
            )
        ),
        status=status,
        reasons=reasons if status != "ready" else (),
        observation_class="derived_measurement",
        coverage=(
            CoverageCount(
                name="frames_in_range",
                count=end - start,
                unit="frames",
                denominator=fmt.n_frames,
                denominator_name="frames_in_recording",
            ),
        )
        if ov is not None and fmt.n_frames
        else (),
        payload=payload,
    )
    return CaseAudioOverviewResponse(snapshot=snapshot, result=result)


# -- examiner records -------------------------------------------------------------------------


def _review_ranges(
    store: CaseStore, case_id: str, file_id: str
) -> list[tuple[ArtifactRef, ReviewItemState]]:
    """The recording's sample ranges that carry an RP05 record, in sample order."""
    conn = open_db(store, case_id, create=False)
    if conn is None:
        return []
    try:
        rows = conn.execute("SELECT artifact_id, ref_json FROM items").fetchall()
        found: list[tuple[ArtifactRef, str]] = []
        for r in rows:
            ref = ArtifactRef.model_validate_json(r["ref_json"])
            if ref.file_id == file_id and isinstance(ref.locator, AudioRangeLocator):
                found.append((ref, r["artifact_id"]))
        states = item_states(conn, [a for _, a in found])
    finally:
        conn.close()
    out = [(ref, st) for ref, aid in found if (st := states.get(aid)) and _has_record(st)]
    return sorted(out, key=lambda x: _range_start(x[0]))


def _has_record(s: ReviewItemState) -> bool:
    return s.state is not None or s.bookmarked or bool(s.tags) or s.n_notes > 0


def _range_start(ref: ArtifactRef) -> tuple[int, int]:
    loc = ref.locator
    assert isinstance(loc, AudioRangeLocator)
    return loc.sample_start, loc.sample_end


@cases_router.get(
    "/{case_id}/exhibits/{file_id}/audio-records",
    response_model=AudioRecords,
    responses=error_responses(400, 404, 422, 500),
    summary="The examiner's records for one WAV recording: declared conditions, "
    "possible-discontinuity marks and reviewed ranges",
)
def audio_records(
    case_id: CaseIdPath, file_id: FileIdPath, response: Response, store: Store
) -> AudioRecords:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    entry = _audio_entry(case, file_id)
    src = artifact_source(entry)
    current = (src.file_sha256, src.parse_revision)
    with store._lock:
        data = _stored(store, case_id)
    marks = sorted(
        (DiscontinuityMark.model_validate(m) for m in data["marks"]),
        key=lambda m: (*_range_start(m.ref), m.created_at),
    )
    cond = data["conditions"].get(file_id)
    conditions = RecordingConditions.model_validate(cond) if cond is not None else None
    ranges = _review_ranges(store, case_id, file_id)
    return AudioRecords(
        file_id=file_id,
        file_sha256=src.file_sha256,
        parse_revision=src.parse_revision,
        conditions=conditions,
        conditions_stale=conditions is not None and conditions.file_sha256 != src.file_sha256,
        marks=tuple(
            AudioMarkOut(
                mark=m,
                artifact_id=m.ref.artifact_id(),
                stale=(m.ref.file_sha256, m.ref.parse_revision) != current,
            )
            for m in marks
            if m.ref.file_id == file_id
        ),
        review_ranges=tuple(
            AudioReviewRange(
                ref=ref, item=st, stale=(ref.file_sha256, ref.parse_revision) != current
            )
            for ref, st in ranges
        ),
    )


@cases_router.post(
    "/{case_id}/exhibits/{file_id}/audio-marks",
    response_model=AudioMarkOut,
    status_code=201,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Mark a sample range as a possible discontinuity, with a reason from a closed list "
    "(examiner observation)",
)
def create_audio_mark(
    case_id: CaseIdPath, file_id: FileIdPath, body: AudioMarkIn, svc: Svc, store: Store
) -> AudioMarkOut:
    case = _get(store, case_id)
    _audio_entry(case, file_id)
    ref = body.ref
    if ref.file_id != file_id or not isinstance(ref.locator, AudioRangeLocator):
        raise ApiError(422, "invalid_mark", "A mark names a sample range of this recording.")
    resolve_ref(svc, store, case, ref)  # RP01 checks: case, revision, range inside the frames
    mark = DiscontinuityMark(
        mark_id=uuid.uuid4().hex,
        ref=ref,
        reason=body.reason,
        created_at=store.now().isoformat(),
    )
    with store._lock:
        data = _stored(store, case_id)
        if sum(1 for m in data["marks"] if m["ref"]["file_id"] == file_id) >= MARKS_MAX:
            raise ApiError(422, "too_many_marks", "This recording has too many marks.")
        data["marks"].append(mark.model_dump(mode="json"))
        _write_and_record(
            store,
            case_id,
            data,
            "audio_mark_saved",
            mark_id=mark.mark_id,
            file_id=file_id,
            artifact_id=ref.artifact_id(),
            reason_code=mark.reason,
        )
    return AudioMarkOut(mark=mark, artifact_id=ref.artifact_id(), stale=False)


@cases_router.delete(
    "/{case_id}/exhibits/{file_id}/audio-marks/{mark_id}",
    status_code=204,
    responses=error_responses(400, 404, 422, 500),
    summary="Remove a possible-discontinuity mark",
)
def delete_audio_mark(
    case_id: CaseIdPath, file_id: FileIdPath, mark_id: MarkIdPath, store: Store
) -> Response:
    case = _get(store, case_id)
    _audio_entry(case, file_id)
    with store._lock:
        data = _stored(store, case_id)
        i = next(
            (
                i
                for i, m in enumerate(data["marks"])
                if m["mark_id"] == mark_id and m["ref"]["file_id"] == file_id
            ),
            None,
        )
        if i is None:
            raise not_found()
        gone = data["marks"].pop(i)
        _write_and_record(
            store,
            case_id,
            data,
            "audio_mark_deleted",
            mark_id=mark_id,
            file_id=file_id,
            artifact_id=ArtifactRef.model_validate(gone["ref"]).artifact_id(),
        )
    return Response(status_code=204)


@cases_router.put(
    "/{case_id}/exhibits/{file_id}/audio-conditions",
    response_model=RecordingConditions,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Declare the recording conditions of a WAV recording (device, app, codec chain, "
    "acquisition notes)",
)
def put_audio_conditions(
    case_id: CaseIdPath, file_id: FileIdPath, body: AudioConditionsUpdate, store: Store
) -> RecordingConditions:
    case = _get(store, case_id)
    entry = _audio_entry(case, file_id)
    with store._lock:
        data = _stored(store, case_id)
        old = data["conditions"].get(file_id)
        if (old["revision"] if old else None) != body.base_revision:
            raise ApiError(
                409,
                "audio_conditions_conflict",
                "These recording conditions were changed in another tab or window after you "
                "opened them. Reload to see the current declaration, then add your changes.",
            )
        c = body.conditions
        out = RecordingConditions(
            **c.model_dump(),
            file_id=file_id,
            file_sha256=entry["sha256"],
            revision=(old["revision"] + 1) if old else 1,
            saved_at=store.now().isoformat(),
        )
        data["conditions"][file_id] = out.model_dump(mode="json")
        _write_and_record(
            store,
            case_id,
            data,
            "audio_conditions_saved",
            file_id=file_id,
            declaration_version=out.revision,
            conditions_sha256=sha256_hex(canonical(c.model_dump(mode="json"))),
            n_chars=sum(len(v) for v in c.model_dump().values()),
        )
    return out
