"""Media playback of an exhibit's original bytes, with native seek (FF03).

The browser plays the exhibit's own bytes: nothing is decoded, re-encoded or transcoded here.
Whether an exhibit is offered for playback is decided by a declared, versioned profile
(`PLAYBACK_PROFILE_VERSION`) from the container and codec facts the readers already read:

- MP4 (`mp4_timing`): every track's sample entry must be in the playback set (video H.264
  `avc1`/`avc3`, VP9 `vp09`, AV1 `av01`; audio AAC `mp4a`, Opus `Opus`), at least one video
  track must be present, the file must not be fragmented, and every sample the tables name must
  lie inside the file.
- WAV (`audio_wav`): the codec must be integer PCM (8, 16, 24 bit) or 32-bit float.

Anything else is not offered, with a fixed reason. A declared transcode (`transcode_of`, BT02)
that is itself playable is a *proxy*: it stays a separate exhibit, is never written over the
original, and when it plays for a cited original frame the time mapping between the two is
returned beside it (frame by presentation time, the BT02 correspondence rule).

A playback stream is opened by an audited request (`content_viewed` before any byte is sent)
and then read only by bounded HTTP byte ranges (at most `PLAYBACK_RANGE_MAX` bytes per
response), so a seek far into a long file reads only the ranges the browser asks for.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from .artifacts import ArtifactRef
from .evidence import _Frozen

PLAYBACK_PROFILE_VERSION = "1"
"""Bump when the same exhibit would be offered differently."""
PLAYBACK_RANGE_MAX = 1024 * 1024
"""Most bytes one range response carries (the browser asks again for the rest)."""
PLAYBACK_STREAM_TTL_SECONDS = 1800
PLAYBACK_STREAMS_MAX = 32
"""Open playback streams kept per API process (the oldest is closed first)."""

MP4_VIDEO_CODECS: dict[str, str] = {
    "avc1": "H.264 / AVC",
    "avc3": "H.264 / AVC",
    "vp09": "VP9",
    "av01": "AV1",
}
MP4_AUDIO_CODECS: dict[str, str] = {"mp4a": "AAC (MPEG-4 audio)", "Opus": "Opus"}
WAV_CODECS: dict[str, str] = {
    "pcm_u8": "PCM 8-bit unsigned",
    "pcm_s16le": "PCM 16-bit",
    "pcm_s24le": "PCM 24-bit",
    "pcm_f32le": "PCM 32-bit float",
}

PlaybackReason = Literal[
    "not_read_as_media",
    "codec_not_in_playback_set",
    "no_video_stream",
    "fragmented_not_declared",
    "sample_data_outside_file",
    "source_unreadable",
]
"""Why an exhibit is not offered for playback (see `docs/notes/FF03.md`)."""
ProxyReason = Literal[
    "original_not_video",
    "no_playable_proxy",
    "original_timing_not_available",
    "proxy_timing_not_available",
    "instant_outside_proxy",
]
"""Why a cited original frame has no proxy instant."""


class PlaybackStreamFacts(_Frozen):
    stream_index: int = Field(ge=0)
    kind: Literal["video", "audio", "other"]
    codec: str | None = Field(default=None, max_length=40)
    codec_name: str | None = Field(default=None, max_length=60)
    """The codec's plain name when it is in the playback set."""
    in_playback_set: bool
    time_base: str | None = Field(default=None, pattern=r"^\d+/\d+$")
    """MP4: the stream's time base `1/timescale` (a frame locator's PTS unit)."""


class PlaybackProxy(_Frozen):
    """A declared transcode of this exhibit (BT02 `transcode_of`)."""

    file_id: str
    playable: bool
    reasons: tuple[PlaybackReason, ...] = ()


class PlaybackProfile(_Frozen):
    """Whether an exhibit is offered for playback, and why not (metadata only)."""

    profile_version: Literal["1"] = "1"
    file_id: str
    file_sha256: str
    kind: Literal["video", "audio", "other"]
    container: Literal["mp4", "wav"] | None
    media_type: str | None
    n_bytes: int = Field(ge=0)
    playable: bool
    reasons: tuple[PlaybackReason, ...] = ()
    streams: tuple[PlaybackStreamFacts, ...] = ()
    duration_seconds: str | None = Field(default=None, pattern=r"^\d+(/\d+)?$")
    """Exact presented duration of the first video stream, or of the recording."""
    transcode_of: str | None = None
    proxies: tuple[PlaybackProxy, ...] = ()
    range_max: int = PLAYBACK_RANGE_MAX


class CitedInstant(_Frozen):
    """The instant the opening ref names, on the played file's own presentation timeline."""

    locator_kind: Literal["whole", "video_frame", "audio_range"]
    stream_index: int | None = None
    pts: int | None = None
    time_base: str | None = Field(default=None, pattern=r"^\d+/\d+$")
    sample_start: int | None = None
    sample_end: int | None = None
    seconds: str = Field(pattern=r"^\d+(/\d+)?$")
    """Exact start, in seconds (a reduced fraction)."""
    end_seconds: str | None = Field(default=None, pattern=r"^\d+(/\d+)?$")
    """Exact end: the frame's display end, or the range's exclusive end."""


class ProxyMapping(_Frozen):
    """The cited original frame and the proxy frame shown at the same instant."""

    original_file_id: str
    original_stream_index: int
    original_pts: int
    original_time_base: str
    original_seconds: str
    proxy_file_id: str
    proxy_stream_index: int
    proxy_pts: int
    proxy_time_base: str
    proxy_seconds: str
    match: Literal["exact", "within_frame"]
    """`exact`: the proxy frame starts at the original frame's start; `within_frame`: the proxy
    frame that is showing at that instant started earlier (by `offset_seconds`)."""
    offset_seconds: str = Field(pattern=r"^\d+(/\d+)?$")
    disagreements: tuple[str, ...] = ()
    """The BT02 correspondence disagreements between the two files (whole-file)."""
    rule: str = (
        "The proxy frame whose display interval [start, end) contains the original frame's "
        "presentation time; both presentation timelines start at their own first frame."
    )


class PlaybackOpenRequest(_Frozen):
    ref: ArtifactRef
    proxy: bool = False
    """Play a declared proxy of the cited original (only when the original is not playable)."""


class PlaybackStreamOut(_Frozen):
    stream_id: str = Field(pattern=r"^[A-Za-z0-9_-]{20,64}$")
    stream_path: str
    """GET it with byte ranges (relative to the API base)."""
    expires_in_seconds: int
    source_file_id: str
    source_role: Literal["original", "proxy"]
    source_sha256: str
    media_type: str
    n_bytes: int
    range_max: int
    profile: PlaybackProfile
    """The played file's profile."""
    cited: CitedInstant
    """The cited instant on the played file's timeline (for a proxy: the mapped instant)."""
    seek_seconds: str = Field(pattern=r"^\d+\.\d{6}$")
    """Where the player is sent: the cited start, plus 1 ms (or half the frame when shorter)
    for a frame, so a float clock can't land on the frame before."""
    mapping: ProxyMapping | None = None
    proxy_reasons: tuple[ProxyReason, ...] = ()


class PlaybackReads(_Frozen):
    """What a playback stream has read from the exhibit so far (bounded range reads)."""

    stream_id: str
    n_bytes: int
    n_requests: int
    bytes_read: int
    largest_read: int
    distinct_bytes: int
    """Bytes of the file read at least once."""
    whole_file_reads: int
    """Responses that carried the whole file (0 whenever the file exceeds `range_max`)."""
    range_max: int
