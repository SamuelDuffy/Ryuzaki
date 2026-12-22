"""Video structure review of one MP4 exhibit (wave 7 gap 4, experimental).

Extends BT02 (`schemas/video_timing.py`). The `mp4_structure` reading walks the same
ISO-BMFF boxes read-only and decodes no frame. It reports:

- the container's own facts as written: the box layout with byte offsets, the file type
  brands, the movie header (timescale, duration, creation and modification times as raw
  counts and as a calendar reading whose zone the file does not state);
- per track: the header facts, every sample description (codec four-character code, its
  configuration box and profile/level when that box is one this reader parses), the byte range
  its coded samples occupy, and whether the track's tables can be followed at all. A track whose
  tables can't be followed (a sample outside the file, a chunk table that places fewer samples
  than the size table lists) is `failed`, with fixed reason codes, and nothing positional is
  given for it;
- codec and bitstream-framing warnings, read without decoding: a missing or malformed codec
  configuration, AVC/HEVC length prefixes that do not add up to the sample size, a sync-sample
  flag that disagrees with the NAL unit types, overlapping or zero-size samples, samples outside
  the media data box;
- timestamp discontinuity observations, each at exact frame, PTS and byte positions, with a
  closed list of alternate explanations. They are observations of the tables for the examiner
  to review. No edit, tampering or authenticity verdict is made, and none can be read from them.

The original bytes are never changed: the reading is checked against the SHA-256 recorded when
the exhibit was added, and the result states that check.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from .evidence import AnalysisResult, CaseSnapshot, _Frozen

VIDEO_STRUCTURE_FEATURE = "video_structure"
VIDEO_STRUCTURE_PAYLOAD_VERSION: Literal["video-structure-v1"] = "video-structure-v1"
BOXES_MAX = 400
BRANDS_MAX = 32
ENTRIES_MAX = 16
CANDIDATES_MAX = 400

VIDEO_STRUCTURE_NOTICE = (
    "Experimental. Read from the container's boxes and the coded samples' framing only; no "
    "frame is decoded. A discontinuity is an observation of the tables with ordinary "
    "explanations listed beside it. Nothing here says whether the file was edited or is "
    "authentic."
)

TrackStatus = Literal["readable", "failed"]
TrackFailure = Literal[
    "track_tables_malformed",
    "unsupported_box_version",
    "too_many_samples",
    "sample_tables_missing",
    "chunk_table_short",
    "sample_outside_file",
    "sample_description_index_invalid",
    "sample_description_missing",
]
"""Why a track's tables can't be followed. Fixed codes; see `docs/notes/w7-video-structure.md`."""

WarningCode = Literal[
    # codec configuration (read, not decoded)
    "codec_config_missing",
    "codec_config_malformed",
    "codec_not_inspected",
    "multiple_sample_descriptions",
    # bitstream framing of the coded samples
    "nal_length_mismatch",
    "sync_flag_disagrees",
    # sample layout
    "zero_size_sample",
    "samples_overlap",
    "sample_outside_mdat",
    "decode_delta_zero",
]
WarningLevel = Literal["failure", "warning", "note"]

CandidateKind = Literal[
    "long_interval",
    "empty_edit",
    "edit_boundary",
    "sample_description_change",
]
Explanation = Literal[
    # long_interval
    "frames_not_captured",
    "variable_rate_encoding",
    "recording_paused",
    "frames_removed_after_recording",
    # empty_edit
    "start_aligned_by_muxer",
    "segment_removed_after_recording",
    # edit_boundary
    "trimmed_by_editing_tool",
    "segments_joined_by_device",
    "encoder_priming_adjustment",
    # sample_description_change
    "encoder_reconfigured",
    "recordings_concatenated",
    "description_rewritten_by_remux",
]
"""Alternate explanations, a closed list per candidate kind. None of them is preferred."""

EXPLANATIONS: dict[str, tuple[Explanation, ...]] = {
    "long_interval": (
        "frames_not_captured",
        "variable_rate_encoding",
        "recording_paused",
        "frames_removed_after_recording",
    ),
    "empty_edit": ("start_aligned_by_muxer", "segment_removed_after_recording"),
    "edit_boundary": (
        "trimmed_by_editing_tool",
        "segments_joined_by_device",
        "encoder_priming_adjustment",
    ),
    "sample_description_change": (
        "encoder_reconfigured",
        "recordings_concatenated",
        "description_rewritten_by_remux",
    ),
}

CandidatesWithheld = Literal[
    "not_video_track", "track_failed", "timing_map_unavailable", "timing_map_ambiguous"
]


class BoxFact(_Frozen):
    """One box as written: its path in the tree, type, byte offset and size."""

    path: str = Field(max_length=120)
    """Like `moov/trak[1]/mdia/minf/stbl/stsd` (trak index = stream index)."""
    type: str = Field(max_length=8)
    offset: int = Field(ge=0)
    size: int = Field(ge=0)
    header_size: int = Field(ge=8)
    depth: int = Field(ge=0)


class MovieHeader(_Frozen):
    version: int
    timescale: int | None = None
    duration: int | None = None
    """In the movie timescale, as written."""
    duration_seconds: str | None = Field(default=None, max_length=60)
    creation_time: int | None = None
    """Seconds since 1904-01-01 00:00:00 as written (0 = not set)."""
    creation_time_text: str | None = Field(default=None, max_length=40)
    """The same count as a calendar date and time. The file does not state a zone, so it is
    not placed on UTC."""
    modification_time: int | None = None
    modification_time_text: str | None = Field(default=None, max_length=40)
    next_track_id: int | None = None


class ContainerFacts(_Frozen):
    major_brand: str | None = Field(default=None, max_length=8)
    minor_version: int | None = None
    compatible_brands: tuple[str, ...] = Field(default=(), max_length=BRANDS_MAX)
    movie: MovieHeader | None = None
    fragmented: bool
    n_tracks: int = Field(ge=0)
    n_mdat: int = Field(ge=0)
    moov_before_mdat: bool | None = None
    """True: the movie box is written before the media data (a "fast start" layout)."""
    n_free: int = Field(ge=0)
    """`free` and `skip` boxes at the top level."""
    boxes: tuple[BoxFact, ...] = Field(default=(), max_length=BOXES_MAX)
    boxes_truncated: bool = False


class SampleEntryFacts(_Frozen):
    """One sample description (`stsd` entry), 1-based as the tables number them."""

    index: int = Field(ge=1)
    codec: str = Field(max_length=8)
    width: int | None = None
    height: int | None = None
    config: str | None = Field(default=None, max_length=8)
    """The configuration box read from the entry (`avcC`, `hvcC`, ...), None when absent."""
    profile: int | None = None
    level: int | None = None
    nal_length_size: int | None = None
    n_samples: int | None = None
    """Samples that use this description (None when the track's tables can't be followed)."""
    first_decode_index: int | None = None


class StructureWarning(_Frozen):
    code: WarningCode
    level: WarningLevel
    stream_index: int | None = None
    sample_entry: int | None = None
    count: int | None = Field(default=None, ge=0)
    first_decode_index: int | None = None
    first_byte_offset: int | None = None


class TrackStructure(_Frozen):
    stream_index: int = Field(ge=0, le=99)
    track_id: int | None = None
    handler: str = Field(max_length=8)
    enabled: bool | None = None
    track_duration: int | None = None
    """`tkhd` duration, in the movie timescale."""
    width: int | None = None
    height: int | None = None
    """`tkhd` presentation size (integer part of the 16.16 value)."""
    timescale: int | None = None
    media_duration: int | None = None
    language: str | None = Field(default=None, max_length=3)
    sample_entries: tuple[SampleEntryFacts, ...] = Field(default=(), max_length=ENTRIES_MAX)
    n_samples: int | None = None
    n_chunks: int | None = None
    sample_bytes_start: int | None = None
    sample_bytes_end: int | None = None
    """Lowest first byte and highest end (exclusive) of the coded samples."""
    status: TrackStatus
    reasons: tuple[TrackFailure, ...] = ()
    timing_status: str | None = Field(default=None, max_length=20)
    """The BT02 timing map status of this stream (`available`, `ambiguous`, `unavailable`)."""


class FramePosition(_Frozen):
    """A coded sample at exact positions: display and decode index, PTS in the stream's time
    base (None when the timing map is not available), and its first byte in the file."""

    display_index: int | None = None
    decode_index: int = Field(ge=0)
    pts: int | None = None
    seconds: str | None = Field(default=None, max_length=60)
    seconds_text: str | None = Field(default=None, max_length=40)
    byte_offset: int | None = None
    size: int | None = None
    locator_key: str | None = Field(default=None, max_length=40)
    """`v<stream>.<pts>` when a frame locator names it (available maps only)."""


class DiscontinuityCandidate(_Frozen):
    """A place in one stream where the tables show a discontinuity. An observation for review,
    with its alternate explanations; never an edit finding."""

    id: str = Field(pattern=r"^c[1-9][0-9]{0,3}$")
    kind: CandidateKind
    stream_index: int = Field(ge=0, le=99)
    time_base_num: int | None = None
    time_base_den: int | None = None
    before: FramePosition | None = None
    """The frame shown (or decoded) before it; None at the start of the stream."""
    after: FramePosition | None = None
    """The frame shown (or decoded) after it; None at the end of the stream."""
    start_pts: int | None = None
    end_pts: int | None = None
    length_seconds: str | None = Field(default=None, max_length=60)
    """Its length in seconds, exact (a jump in media time for an edit boundary)."""
    detail: str | None = Field(default=None, max_length=80)
    """A fixed, structural detail (for a description change: `avc1#1 -> avc1#2`)."""
    explanations: tuple[Explanation, ...]


class StreamCandidates(_Frozen):
    stream_index: int = Field(ge=0, le=99)
    status: Literal["listed", "withheld"]
    reason: CandidatesWithheld | None = None


class OriginalBytes(_Frozen):
    """How the original was read: from the bytes kept when the exhibit was added, checked
    against the SHA-256 recorded then. Nothing was written to them."""

    file_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    n_bytes: int = Field(ge=0)
    hash_verified: Literal[True] = True
    read_only: Literal[True] = True


class VideoStructurePayload(_Frozen):
    version: Literal["video-structure-v1"] = VIDEO_STRUCTURE_PAYLOAD_VERSION
    status: Literal["experimental"] = "experimental"
    notice: str = VIDEO_STRUCTURE_NOTICE
    reader: str = Field(max_length=64)
    reader_version: str = Field(max_length=40)
    structure_version: str = Field(max_length=40)
    original: OriginalBytes
    container: ContainerFacts
    tracks: tuple[TrackStructure, ...] = Field(max_length=100)
    warnings: tuple[StructureWarning, ...] = Field(default=(), max_length=CANDIDATES_MAX)
    streams: tuple[StreamCandidates, ...] = Field(default=(), max_length=100)
    candidates: tuple[DiscontinuityCandidate, ...] = Field(default=(), max_length=CANDIDATES_MAX)
    candidates_truncated: bool = False


class VideoStructureResult(AnalysisResult):
    """`AnalysisResult` with the video-structure payload typed (same JSON and `result_id`)."""

    payload: VideoStructurePayload  # type: ignore[assignment]


class CaseVideoStructureResponse(_Frozen):
    snapshot: CaseSnapshot
    result: VideoStructureResult
