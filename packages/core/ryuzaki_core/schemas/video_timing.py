"""Original video timing from an MP4 container's tables (BT02, experimental).

The `mp4_timing` reader reads an ISO-BMFF (MP4/MOV-family) file read-only and decodes no
frame. Per track (stream index = the track's position among the `trak` boxes, the convention
FFmpeg uses) it reads the media time base (`mdhd` timescale) and the sample tables: decode
times (`stts`), composition offsets (`ctts`), the edit list (`edts/elst`), sync samples
(`stss`) and sample sizes and positions (`stsz`, `stsc`, `stco`/`co64`). A video track's
timing map gives each presented frame its presentation timestamp (PTS) as an integer in the
native time base `1/timescale`. Seconds are exact rationals (`"n/d"`), never floats.

A map is `available`, `ambiguous` (it could be read but more than one reading is possible, or a
time can't be written exactly in the time base) or `unavailable` (a table is missing,
inconsistent or of a variant this reader does not support). Every non-available map carries
fixed reason codes. Interval findings (gaps, long intervals, the transcode correspondence) and
frame locators are given only for an available map; otherwise they are withheld, never guessed.

A transcode link is the examiner's declaration on the transcode exhibit (`transcode_of`), never
inferred. The correspondence keeps both mappings: each matched frame carries its own index and
PTS in its own time base and the original frame's.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from .evidence import AnalysisResult, CaseSnapshot, _Frozen

VIDEO_TIMING_FEATURE = "video_timing"
VIDEO_TIMING_PAYLOAD_VERSION: Literal["video-timing-v1"] = "video-timing-v1"
FRAMES_MAX = 2000
MATCHES_MAX = 2000
LIST_MAX = 400
GAP_FACTOR = 2
"""A presented frame interval longer than GAP_FACTOR times the stream's most common interval
is listed as a long interval (a candidate gap). Predeclared; not tuned on any data."""

VIDEO_TIMING_NOTICE = (
    "Experimental. Times are read from the container's tables (sample durations, composition "
    "offsets, edit list); no frame is decoded. A presentation time says when the file asks for "
    "a frame to be shown, not when it was captured. Interval findings are withheld when a "
    "stream's timing map is unavailable or ambiguous."
)

MapStatus = Literal["available", "ambiguous", "unavailable"]
TimingReason = Literal[
    # unavailable: the map can't be built
    "not_video_track",
    "timescale_zero",
    "stts_missing",
    "no_samples",
    "sample_count_mismatch",
    "ctts_count_mismatch",
    "unsupported_box_version",
    "edit_rate_unsupported",
    "too_many_samples",
    "track_tables_malformed",
    "fragmented_unsupported",
    # ambiguous: read, but more than one reading is possible or not exact in the time base
    "ctts_missing",
    "ctts_v0_offset_sign",
    "duplicate_pts",
    "edit_list_repeats_media",
    "edit_duration_zero",
    "edit_not_representable",
    "no_frame_presented",
]
"""Fixed reason codes. See `docs/notes/BT02.md` for what each one means."""

CorrespondenceReason = Literal[
    "link_target_missing",
    "link_target_not_video",
    "link_target_unreadable",
    "link_to_self",
    "original_timing_unavailable",
    "original_timing_ambiguous",
    "transcode_timing_unavailable",
    "transcode_timing_ambiguous",
    "multiple_video_streams",
    "no_video_stream",
]
GapKind = Literal["empty_edit", "long_interval"]
MatchKind = Literal["exact", "within_frame", "unmatched"]
DisagreementKind = Literal[
    "time_base_differs",
    "frame_count_differs",
    "start_differs",
    "presented_duration_differs",
    "time_offset_within_frame",
    "duplicated_original",
    "dropped_original",
    "unmatched_transcode",
    "coded_bytes_differ",
]


class VideoLinkDeclaration(_Frozen):
    """The examiner's declaration kept with a transcode exhibit: which exhibit it was made
    from. Declared, never inferred; it is part of the exhibit's content revision."""

    transcode_of: str = Field(pattern=r"^E[1-9][0-9]{0,3}$")


class EditEntry(_Frozen):
    """One edit-list entry as written. `segment_duration` is in the movie timescale,
    `media_time` in the track's (-1 = an empty edit)."""

    segment_duration: int = Field(ge=0)
    media_time: int
    rate_integer: int
    rate_fraction: int


class DurationCount(_Frozen):
    duration: int = Field(ge=0)
    """In the stream's time base."""
    seconds: str = Field(max_length=60)
    count: int = Field(ge=0)


class TimingFrame(_Frozen):
    """One coded sample. `display_index` is its position in presentation order (None when no
    edit presents it); `decode_index` its position in the file. Times are in the stream's time
    base; `pts` is None when the map is unavailable or the frame is not presented."""

    decode_index: int = Field(ge=0)
    display_index: int | None = Field(default=None, ge=0)
    dts: int | None = None
    pts: int | None = None
    seconds: str | None = Field(default=None, max_length=60)
    """`pts` in seconds, exact (`"n/d"` or `"n"`)."""
    seconds_text: str | None = Field(default=None, max_length=40)
    """The same, written to 6 decimal places (rounded half to even from the exact value)."""
    duration: int | None = Field(default=None, ge=0)
    """How long it is shown (to the next presented frame or the end of its edit)."""
    clipped: bool = False
    """It starts before its edit's media start, so it is shown from the edit's start."""
    sync: bool
    size: int | None = Field(default=None, ge=0)
    sample_digest: str | None = Field(default=None, pattern=r"^[0-9a-f]{12}$")
    """First 12 hex digits of SHA-256 of the coded sample bytes (None if not locatable)."""


class TimingGap(_Frozen):
    kind: GapKind
    after_display_index: int | None = None
    """The frame shown before the gap (None for an empty edit at the start)."""
    start_pts: int
    end_pts: int
    seconds: str = Field(max_length=60)
    """Its length in seconds, exact."""


class StreamTiming(_Frozen):
    stream_index: int = Field(ge=0, le=99)
    track_id: int | None = None
    handler: str = Field(max_length=8)
    """The track's handler type as read (`vide`, `soun`, ...), ASCII only."""
    codec: str | None = Field(default=None, max_length=8)
    width: int | None = None
    height: int | None = None
    timescale: int | None = None
    time_base_num: int | None = None
    time_base_den: int | None = None
    status: MapStatus
    reasons: tuple[TimingReason, ...] = ()
    n_samples: int = Field(ge=0)
    n_presented: int | None = None
    n_sync: int | None = None
    """None: the track has no sync-sample table, so every sample is a sync sample."""
    reordered: bool | None = None
    """Display order differs from decode order (composition offsets reorder frames)."""
    variable_frame_rate: bool | None = None
    edit_list: tuple[EditEntry, ...] = ()
    first_pts: int | None = None
    end_pts: int | None = None
    presented_seconds: str | None = Field(default=None, max_length=60)
    frame_durations: tuple[DurationCount, ...] = Field(default=(), max_length=LIST_MAX)
    gaps: tuple[TimingGap, ...] | None = None
    """None: withheld (the map is not available)."""
    frames: tuple[TimingFrame, ...] = Field(default=(), max_length=FRAMES_MAX)
    """In display order, then frames no edit presents (in decode order)."""
    frames_truncated: bool = False


class FrameMatch(_Frozen):
    """One transcode frame and the original frame shown at its presentation time."""

    transcode_display_index: int = Field(ge=0)
    transcode_pts: int
    transcode_seconds: str = Field(max_length=60)
    original_display_index: int | None = None
    original_pts: int | None = None
    original_seconds: str | None = Field(default=None, max_length=60)
    offset_seconds: str | None = Field(default=None, max_length=60)
    """Transcode time minus the original frame's start, exact."""
    kind: MatchKind
    shares_original: bool = False
    """Another transcode frame matches the same original frame."""
    same_coded_bytes: bool | None = None


class Disagreement(_Frozen):
    kind: DisagreementKind
    count: int | None = Field(default=None, ge=0)
    original: str | None = Field(default=None, max_length=60)
    transcode: str | None = Field(default=None, max_length=60)


class Correspondence(_Frozen):
    """Frame correspondence by presentation time between a transcode and the original it is
    declared to come from. No alignment is fitted: both timelines are read as written."""

    link: Literal["examiner_declared"] = "examiner_declared"
    original_file_id: str = Field(pattern=r"^E[1-9][0-9]{0,3}$")
    original_file_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    original_parse_revision: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    status: Literal["available", "withheld"]
    reasons: tuple[CorrespondenceReason, ...] = ()
    original_stream_index: int | None = None
    transcode_stream_index: int | None = None
    original_time_base: str | None = Field(default=None, max_length=40)
    transcode_time_base: str | None = Field(default=None, max_length=40)
    n_original_frames: int | None = None
    n_transcode_frames: int | None = None
    n_exact: int | None = None
    n_within_frame: int | None = None
    n_unmatched_transcode: int | None = None
    n_dropped_original: int | None = None
    n_duplicated_original: int | None = None
    n_same_coded_bytes: int | None = None
    disagreements: tuple[Disagreement, ...] = ()
    matches: tuple[FrameMatch, ...] = Field(default=(), max_length=MATCHES_MAX)
    matches_truncated: bool = False
    dropped_original_display_indexes: tuple[int, ...] = Field(default=(), max_length=LIST_MAX)


class VideoTimingPayload(_Frozen):
    version: Literal["video-timing-v1"] = VIDEO_TIMING_PAYLOAD_VERSION
    status: Literal["experimental"] = "experimental"
    notice: str = VIDEO_TIMING_NOTICE
    reader: str = Field(max_length=64)
    reader_version: str = Field(max_length=40)
    file_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    n_bytes: int = Field(ge=0)
    major_brand: str | None = Field(default=None, max_length=8)
    movie_timescale: int | None = None
    streams: tuple[StreamTiming, ...] = Field(max_length=100)
    transcode_of: str | None = Field(default=None, pattern=r"^E[1-9][0-9]{0,3}$")
    """The examiner's declared original, when this exhibit is a transcode."""
    linked_transcodes: tuple[str, ...] = ()
    """Exhibits declared as transcodes of this one."""
    correspondence: Correspondence | None = None


class VideoTimingResult(AnalysisResult):
    """`AnalysisResult` with the video-timing payload typed (same JSON and `result_id`)."""

    payload: VideoTimingPayload  # type: ignore[assignment]


class CaseVideoTimingResponse(_Frozen):
    snapshot: CaseSnapshot
    result: VideoTimingResult
