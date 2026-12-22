"""Speech-to-text and translation derivatives (`speech-v1`, LE10 and competitor gap 1).

A transcript is a derivative of one WAV recording: the text a pinned local speech model
produced, cut into segments, each tied to a half-open range of the recording's own samples
(`[sample_start, sample_end)` at the file's sample rate, stream 0), so every segment resolves to
the original clip through an `AudioRangeLocator`. A translation is a derivative of one
transcript: one translated text per transcript segment, keyed by the segment's index, so it
resolves to the same clip. Neither replaces the original; the original speech is the recording,
and the transcript's text is the model's reading of it, kept apart from any translation.

Supported input (one format, one language pair, on purpose):

- ASR reads RIFF/WAVE `pcm_s16le`, 16,000 Hz, one channel: the format the speech model takes,
  so model time maps onto native samples exactly (1 ms = 16 samples) and nothing is resampled.
  Every other codec, rate or channel count is a coverage gap with its reason.
- Translation is declared for Spanish to English only (`TRANSLATION_PAIRS`). A transcript in any
  other language is a coverage gap (`language_pair_unsupported`).

Nothing here is a probability or a score. A transcript or translation is a machine derivative
for the examiner to check against the original recording; it is never a finding.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

SCHEMA_VERSION: Literal["speech-v1"] = "speech-v1"

LanguageCode = Annotated[str, StringConstraints(pattern=r"^[a-z]{2}$")]
"""ISO 639-1, lower case (`es`, `en`)."""

ASR_LANGUAGES: tuple[str, ...] = ("es", "en")
"""The languages an examiner may declare for a recording."""
TRANSLATION_PAIRS: tuple[tuple[str, str], ...] = (("es", "en"),)
"""The one declared translation pair: Spanish to English."""
ASR_CODEC = "pcm_s16le"
ASR_SAMPLE_RATE = 16_000
ASR_CHANNELS = 1
SAMPLES_PER_MS = ASR_SAMPLE_RATE // 1000
SEGMENTS_MAX = 2000
SEGMENT_TEXT_MAX = 2000
REDACTIONS_MAX = 200

LANGUAGE_NAMES: dict[str, str] = {"es": "Spanish", "en": "English"}

CoverageCode = Literal[
    "recording_unreadable",
    "codec_unsupported",
    "sample_rate_unsupported",
    "channels_unsupported",
    "no_frames",
    "language_mismatch",
    "language_undetermined",
    "language_pair_unsupported",
    "no_speech",
    "segment_out_of_range",
]
"""Why speech in a recording is not (fully) covered by a transcript or translation. Each is a
visible gap, never a guess: a recording in an unsupported format is not transcribed, a model
that hears another language than the examiner declared produces no transcript, and segments the
model placed outside the recording are dropped and counted."""


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class SpeechEngine(_Frozen):
    """What produced a derivative: the runtime and the pinned model it was verified to run."""

    runtime: Literal["whisper_cpp", "llama_cpp", "ollama"]
    runtime_version: str = Field(min_length=1, max_length=120)
    """llama.cpp/Ollama: the version the runtime reported. whisper.cpp: `sha256:<hex>` of the
    CLI executable that ran (the CLI reports no version)."""
    model_id: str
    revision: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{40}$")]
    weights_sha256: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]


class TranscriptSegment(_Frozen):
    index: int = Field(ge=0)
    sample_start: int = Field(ge=0)
    sample_end: int
    """Half-open, native samples of stream 0 at the recording's own rate."""
    text: str = Field(min_length=1, max_length=SEGMENT_TEXT_MAX)

    @model_validator(mode="after")
    def _range(self) -> TranscriptSegment:
        if self.sample_end <= self.sample_start:
            raise ValueError("sample_start must be before sample_end")
        return self


class TranscriptSidecar(_Frozen):
    """The stored transcript (its bytes are hashed as the derivative's SHA-256)."""

    schema_version: Literal["speech-v1"] = SCHEMA_VERSION
    method: Literal["asr"] = "asr"
    engine: SpeechEngine
    declared_language: LanguageCode
    """What the examiner declared the speech to be."""
    detected_language: LanguageCode
    """What the model reported hearing (equal to the declared one, or no transcript is kept)."""
    file_sha256: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
    stream_index: Literal[0] = 0
    sample_rate: int = Field(gt=0)
    n_frames: int = Field(gt=0)
    segments: tuple[TranscriptSegment, ...] = Field(min_length=1, max_length=SEGMENTS_MAX)
    n_dropped: int = Field(default=0, ge=0)
    """Segments the model emitted outside the recording or with no text (gap
    `segment_out_of_range`)."""

    @model_validator(mode="after")
    def _consistent(self) -> TranscriptSidecar:
        if [s.index for s in self.segments] != list(range(len(self.segments))):
            raise ValueError("segments are indexed 0..n-1 in order")
        if any(s.sample_end > self.n_frames for s in self.segments):
            raise ValueError("a segment ends past the recording")
        return self


class TranslatedSegment(_Frozen):
    index: int = Field(ge=0)
    """The transcript segment this translates (so it resolves to the same samples)."""
    text: str = Field(min_length=1, max_length=4 * SEGMENT_TEXT_MAX)
    truncated: bool = False
    """The model stopped at its output budget: the translation may be incomplete."""


class TranslationSidecar(_Frozen):
    schema_version: Literal["speech-v1"] = SCHEMA_VERSION
    method: Literal["translation"] = "translation"
    engine: SpeechEngine
    source_derivative_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    source_derivative_sha256: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
    source_language: LanguageCode
    target_language: LanguageCode
    segments: tuple[TranslatedSegment, ...] = Field(max_length=SEGMENTS_MAX)
    withheld: tuple[int, ...] = ()
    """Transcript segments not sent to the model because they were redacted."""
    untranslated: tuple[int, ...] = ()
    """Segments the model returned no text for."""


class SpeechRedaction(_Frozen):
    """An examiner-redacted interval of a transcript: every segment it touches is withheld from
    search, translation, views and export (the transcript's bytes are not rewritten)."""

    redaction_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    sample_start: int = Field(ge=0)
    sample_end: int
    seq: int
    """Its audit-trail position."""
