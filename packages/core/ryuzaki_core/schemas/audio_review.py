"""Audio exhibit review: format facts, a waveform overview and examiner records (BT03).

Examiner tooling only. Nothing here detects, scores or flags anything in a recording:

- `AudioFormat` is what the `audio_wav` reader reads from a RIFF/WAVE file's own chunks
  (codec, sample rate, channels, bit depth, data size, chunk list). Durations are exact
  rationals (`"n/d"` seconds), never floats.
- `AudioOverview` is a deterministic, versioned reduction of one half-open sample range
  `[sample_start, sample_end)` into buckets with fixed integer edges: per channel the minimum,
  the maximum (native sample values: integers for integer PCM) and the RMS level (full-scale
  fraction). It is a measurement of the bytes, never a judgement about them.
- `DiscontinuityMark` is the examiner's own observation that a range may hold a discontinuity,
  with a reason from a closed list (`observation_class="examiner_assertion"`). It is not a
  finding of editing, and nothing proposes one.
- `RecordingConditions` is the examiner's declaration of how the recording was made and
  acquired (device, app, codec chain, acquisition notes), shown beside the waveform.

Automated discontinuity research (BT03 in experiments/forensic_research/audio, Codex) stays
out of the case: every pristine public speech recording was flagged by its frozen cutoffs.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from .artifacts import ArtifactRef, AudioRangeLocator
from .evidence import (
    DIGEST_ID_PATTERN,
    EVIDENCE_FILE_ID_PATTERN,
    AnalysisResult,
    CaseSnapshot,
    _Frozen,
)

AUDIO_OVERVIEW_FEATURE = "audio_overview"
AUDIO_OVERVIEW_VERSION = "1"
"""Bump when the bucket edges, the reduction or the rounding changes."""
AUDIO_OVERVIEW_PAYLOAD_VERSION: Literal["audio-overview-v1"] = "audio-overview-v1"
BUCKETS_MAX = 4000
CHANNELS_MAX = 8
CHUNKS_MAX = 64
RMS_DECIMALS = 6

AUDIO_NOTICE = (
    "Read from the file's own chunks and samples as stored; nothing is detected or flagged. "
    "The overview is a deterministic reduction of the original samples (minimum, maximum and "
    "RMS per bucket), not a finding."
)

WaveformStatus = Literal["available", "unavailable"]
WaveformReason = Literal[
    "codec_not_decoded",
    "block_align_mismatch",
    "too_many_channels",
    "no_frames",
]
"""`codec_not_decoded`: a codec this reader does not decode (ADPCM, A-law, MP3 in WAV, ...);
`block_align_mismatch`: the frame size is not channels x bytes per sample."""
FormatNote = Literal[
    "data_truncated",
    "partial_frame_ignored",
    "valid_bits_below_container",
]
"""`data_truncated`: the data chunk declares more bytes than the file holds, so only the whole
frames present are read; `partial_frame_ignored`: trailing bytes short of a frame."""


class AudioChunk(_Frozen):
    """One RIFF chunk: its id (printable ASCII, else hex), offset and declared size. Ids only:
    a chunk's content (an INFO title, a broadcast description) is never read out."""

    chunk_id: str = Field(min_length=1, max_length=16)
    offset: int = Field(ge=0)
    size: int = Field(ge=0)


class AudioFormat(_Frozen):
    container: Literal["wav"] = "wav"
    stream_index: int = 0
    """A WAV file holds one stream; its channels are interleaved in each frame."""
    format_tag: int = Field(ge=0, le=0xFFFF)
    """The WAVE format code (`0xFFFE`: extensible, then `subformat_tag` names the codec)."""
    subformat_tag: int | None = Field(default=None, ge=0, le=0xFFFF)
    codec: str = Field(min_length=1, max_length=40)
    """FFmpeg-style codec name (`pcm_s16le`, `pcm_f32le`, `adpcm_ima_wav`, ...)."""
    sample_rate: int = Field(gt=0)
    channels: int = Field(gt=0)
    bits_per_sample: int = Field(ge=0)
    valid_bits: int | None = None
    block_align: int = Field(gt=0)
    byte_rate: int = Field(ge=0)
    channel_mask: int | None = None
    data_offset: int = Field(ge=0)
    data_bytes: int = Field(ge=0)
    """Bytes of the data chunk present in the file (bounded by the file's end)."""
    n_frames: int | None = Field(default=None, ge=0)
    """Whole frames in the data chunk (None when the codec is not decoded here)."""
    duration_seconds: str | None = Field(default=None, pattern=r"^\d+/\d+$")
    """Exact `n_frames / sample_rate` as a reduced fraction."""
    waveform: WaveformStatus
    reasons: tuple[WaveformReason, ...] = ()
    notes: tuple[FormatNote, ...] = ()
    chunks: tuple[AudioChunk, ...] = Field(default=(), max_length=CHUNKS_MAX)


class AudioOverview(_Frozen):
    version: str = AUDIO_OVERVIEW_VERSION
    sample_start: int = Field(ge=0)
    sample_end: int = Field(gt=0)
    edges: tuple[int, ...] = Field(min_length=2, max_length=BUCKETS_MAX + 1)
    """Bucket `i` is the half-open frame range `[edges[i], edges[i+1])`, with
    `edges[i] = sample_start + floor(i * n / buckets)` (n = frames in the range)."""
    sample_format: Literal["int", "float"]
    full_scale: float = Field(gt=0)
    """The sample value of full scale: 2^(bits-1) for integer PCM (8-bit is centred on 0),
    1.0 for float PCM."""
    min: tuple[tuple[int | float, ...], ...]
    """Per channel, per bucket: the lowest sample value (native units)."""
    max: tuple[tuple[int | float, ...], ...]
    rms: tuple[tuple[float, ...], ...]
    """Per channel, per bucket: sqrt(mean(x^2)) / full_scale, rounded half-even to 6 places."""

    @model_validator(mode="after")
    def _check(self) -> AudioOverview:
        if self.edges[0] != self.sample_start or self.edges[-1] != self.sample_end:
            raise ValueError("edges must span the range")
        n = len(self.edges) - 1
        if any(len(c) != n for c in (*self.min, *self.max, *self.rms)):
            raise ValueError("one value per bucket")
        return self


class AudioOverviewPayload(_Frozen):
    version: Literal["audio-overview-v1"] = AUDIO_OVERVIEW_PAYLOAD_VERSION
    status: Literal["descriptive"] = "descriptive"
    notice: str = AUDIO_NOTICE
    reader: str = Field(max_length=64)
    reader_version: str = Field(max_length=40)
    file_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    n_bytes: int = Field(ge=0)
    format: AudioFormat
    overview: AudioOverview | None = None
    """None when the waveform is unavailable (the format's reasons say why)."""


class AudioOverviewResult(AnalysisResult):
    """`AnalysisResult` with the audio payload typed (same JSON and `result_id`)."""

    payload: AudioOverviewPayload  # type: ignore[assignment]


class CaseAudioOverviewResponse(_Frozen):
    snapshot: CaseSnapshot
    result: AudioOverviewResult


# -- examiner records -------------------------------------------------------------------------

DiscontinuityReason = Literal["pause", "dropout", "possible_splice", "codec_artifact", "other"]
"""Closed list. The examiner's reason for marking a range; it states what they heard or saw,
not what caused it."""
CONDITION_FIELD_MAX = 300
CONDITION_NOTES_MAX = 2000
MARKS_MAX = 500


def _audio_range(ref: ArtifactRef) -> AudioRangeLocator:
    if not isinstance(ref.locator, AudioRangeLocator) or ref.derivative is not None:
        raise ValueError("a mark names an audio range of the original")
    return ref.locator


class DiscontinuityMark(_Frozen):
    """An examiner observation: this range may hold a discontinuity, for this reason."""

    mark_id: str = Field(pattern=DIGEST_ID_PATTERN)
    ref: ArtifactRef
    reason: DiscontinuityReason
    observation_class: Literal["examiner_assertion"] = "examiner_assertion"
    created_at: str = Field(max_length=40)

    @model_validator(mode="after")
    def _check(self) -> DiscontinuityMark:
        _audio_range(self.ref)
        return self


class RecordingConditionsIn(_Frozen):
    """What the examiner declares about the recording: every field optional, free text."""

    device: str = Field(default="", max_length=CONDITION_FIELD_MAX)
    app: str = Field(default="", max_length=CONDITION_FIELD_MAX)
    codec_chain: str = Field(default="", max_length=CONDITION_FIELD_MAX)
    """How the audio was encoded and re-encoded before it reached the case, as known."""
    acquisition_notes: str = Field(default="", max_length=CONDITION_NOTES_MAX)


class RecordingConditions(RecordingConditionsIn):
    file_id: str = Field(pattern=EVIDENCE_FILE_ID_PATTERN)
    file_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    """The exhibit's bytes when it was declared (a later revision shows it as stale)."""
    revision: int = Field(ge=1)
    observation_class: Literal["examiner_assertion"] = "examiner_assertion"
    basis: Literal["examiner_declared"] = "examiner_declared"
    saved_at: str = Field(max_length=40)
