"""Speech-to-text and translation derivatives of WAV recordings (LE10, competitor gap 1).

A transcript is a `text_transcript` derivative in the RP04 derivative store, made here by a
pinned local speech model (`model_runtime/asr.py`); a translation is a `text_translation`
derivative of one transcript, made by a pinned local chat model (`model_runtime/translation.py`)
for the one declared pair (Spanish to English). Each transcript segment is tied to a half-open
range of the recording's own samples, and each translated segment to its transcript segment, so
a search hit on either resolves to the original clip (an `AudioRangeLocator` ref).

Storage, in the case directory (deleted with the case):

    <case>/derivatives/<id>.json          the transcript or translation (canonical JSON, hashed)
    <case>/derivatives/<id>.state.json    the derivative-store record (pending/approved/revoked)
    <case>/derivatives/<id>.speech.json   a transcript's examiner redactions (intervals)
    <case>/speech/attempts.json           coverage gaps of transcription/translation attempts
    <case>/speech/work/                   the model's private scratch folder (emptied per run)

Routes (all `no-store`):

- `GET  /v1/cases/{id}/speech`: the runtimes' availability (no endpoint or path), the supported
  format and pair, and per WAV exhibit its coverage gaps and derivatives. Metadata only.
- `POST /v1/cases/{id}/exhibits/{file_id}/transcribe {language}`: run the pinned speech model on
  the original bytes; a pending transcript (`derivative_added`), or 422 with the coverage gap
  (recorded: `speech_coverage_gap`). An unsupported codec, rate or channel count, another
  language than declared, or no speech produce no transcript.
- `POST /v1/cases/{id}/speech/{derivative_id}/translate {target_language}`: translate an
  approved transcript's segments (redacted ones are not sent); a pending translation, or 422
  `language_pair_unsupported`.
- `POST /v1/cases/{id}/speech/{derivative_id}/view {translation_id?}`: the transcript's
  segments beside one translation, recorded as `content_viewed` (kind `speech_transcript`)
  before it returns. Redacted segments come back without text.
- `POST /v1/cases/{id}/speech/{derivative_id}/redactions {sample_start, sample_end}`: redact an
  interval; every segment it touches leaves the search index at once (and every stored search
  run that hit it), and stays out of translation, views and export
  (`speech_interval_redacted`).
- `POST /v1/cases/{id}/speech/{derivative_id}/export`: an approved transcript and its approved
  translations as one canonical JSON document, without redacted text, recorded as
  `case_exported` before it is returned.

Approval and revocation are the derivative store's own routes; revoking a transcript revokes its
translations. Nothing here logs or echoes transcript text, and the model output is never a
finding: it is a derivative for the examiner to check against the recording.
"""

from __future__ import annotations

import json
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import Path as PathParam
from fastapi import Query, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from ryuzaki_core.ingest.wav_audio import WavError, read_wav
from ryuzaki_core.schemas.artifacts import ArtifactRef, AudioRangeLocator, WholeLocator
from ryuzaki_core.schemas.audio_review import AudioFormat
from ryuzaki_core.schemas.evidence import DIGEST_ID_PATTERN, digest_id
from ryuzaki_core.schemas.local_model import EvaluationStatus
from ryuzaki_core.schemas.speech import (
    ASR_CHANNELS,
    ASR_CODEC,
    ASR_LANGUAGES,
    ASR_SAMPLE_RATE,
    REDACTIONS_MAX,
    SAMPLES_PER_MS,
    SEGMENT_TEXT_MAX,
    SEGMENTS_MAX,
    TRANSLATION_PAIRS,
    CoverageCode,
    SpeechEngine,
    SpeechRedaction,
    TranscriptSegment,
    TranscriptSidecar,
    TranslatedSegment,
    TranslationSidecar,
)

from . import derivatives, search_index
from .audio_review import _audio_entry, _kept
from .audit import canonical, sha256_hex
from .cases import (
    CaseIdPath,
    CaseStore,
    FileIdPath,
    Store,
    _audit_failed,
    _get,
    _write_atomic,
    _write_new,
    artifact_entries,
    cases_router,
)
from .errors import ApiError, error_responses
from .evidence_events import artifact_source
from .model_runtime.asr import AsrOutput, WhisperCliRuntime, asr_entry
from .model_runtime.client import ModelRuntimeError, PinMismatch, RuntimeUnavailable
from .model_runtime.registry import install_state, load_registry
from .model_runtime.runtime import LoopbackChatClient, RequestLog
from .model_runtime.translation import ChatTranslator
from .routes import Svc
from .search_index import Doc
from .settings import (
    ASR_CLI_ENV,
    ASR_REVISION_ENV,
    TRANSLATION_ENDPOINT_ENV,
    TRANSLATION_REVISION_ENV,
    Settings,
)
from .transport_search import DerivativeRecord

DerivativeIdPath = Annotated[str, PathParam(pattern=DIGEST_ID_PATTERN)]
ATTEMPTS_KEPT = 500
SPEECH_KINDS = ("text_transcript", "text_translation")


# -- wire types -------------------------------------------------------------------------------


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _Out(BaseModel):
    model_config = ConfigDict(frozen=True)


class TranscribeRequest(_In):
    language: Literal["es", "en"]
    """The language the examiner declares the speech to be in."""


class TranslateRequest(_In):
    target_language: Literal["en"]


class RedactRequest(_In):
    sample_start: int = Field(ge=0)
    sample_end: int = Field(gt=0)
    """Half-open native samples of the recording."""


class ViewRequest(_In):
    translation_id: str | None = Field(default=None, pattern=DIGEST_ID_PATTERN)
    """The translation shown beside the transcript (default: its newest one not revoked)."""


class CoverageGap(_Out):
    code: CoverageCode
    detail: str
    derivative_id: str | None = None
    """A translation gap names the transcript it was asked for."""


RuntimeStateCode = Literal["available", "not_configured", "unavailable", "pin_mismatch"]


class SpeechRuntimeState(_Out):
    state: RuntimeStateCode
    detail: str
    model_id: str | None = None
    revision: str | None = None
    evaluation_status: EvaluationStatus | None = None
    configured_by: list[str]
    """The settings that turn it on (names only; no path or URL is returned)."""


class SupportedFormat(_Out):
    container: Literal["wav"] = "wav"
    codec: str = ASR_CODEC
    sample_rate: int = ASR_SAMPLE_RATE
    channels: int = ASR_CHANNELS


class SpeechTranslationSummary(_Out):
    record: DerivativeRecord
    source_language: str
    target_language: str
    n_segments: int
    withheld: list[int]
    untranslated: list[int]
    engine: SpeechEngine | None


class SpeechTranscriptSummary(_Out):
    record: DerivativeRecord
    declared_language: str
    detected_language: str
    n_segments: int
    n_dropped: int
    redactions: list[SpeechRedaction]
    redacted_segments: list[int]
    engine: SpeechEngine
    translations: list[SpeechTranslationSummary]


class SpeechExhibit(_Out):
    file_id: str
    file_sha256: str
    parse_revision: str
    codec: str | None
    sample_rate: int | None
    channels: int | None
    n_frames: int | None
    eligible: bool
    """The recording is in the supported format (a transcript can be asked for)."""
    gaps: list[CoverageGap]
    transcripts: list[SpeechTranscriptSummary]


class SpeechStatus(_Out):
    schema_version: Literal["speech-status-v1"] = "speech-status-v1"
    supported_format: SupportedFormat
    languages: list[str]
    translation_pairs: list[list[str]]
    asr: SpeechRuntimeState
    translation: SpeechRuntimeState
    exhibits: list[SpeechExhibit]


class SegmentView(_Out):
    index: int
    ref: ArtifactRef
    """The original clip: an AudioRangeLocator ref of the recording's own samples."""
    text: str | None
    """The transcript text, or None when the segment is redacted."""
    redacted: bool
    translation: str | None = None
    translation_truncated: bool = False
    translation_state: Literal["shown", "none", "withheld", "untranslated"] = "none"


class TranscriptView(_Out):
    transcript: SpeechTranscriptSummary
    translation: SpeechTranslationSummary | None
    segments: list[SegmentView]


# -- storage ----------------------------------------------------------------------------------


def _speech_dir(store: CaseStore, case_id: str) -> Path:
    return store._case_dir(case_id) / "speech"


def _meta_path(store: CaseStore, case_id: str, derivative_id: str) -> Path:
    return derivatives.derivatives_dir(store, case_id) / f"{derivative_id}.speech.json"


def _redactions(store: CaseStore, case_id: str, derivative_id: str) -> list[SpeechRedaction]:
    try:
        raw = json.loads(_meta_path(store, case_id, derivative_id).read_bytes())
        return [SpeechRedaction.model_validate(r) for r in raw["redactions"]]
    except FileNotFoundError:
        return []
    except (OSError, ValueError, KeyError, TypeError, ValidationError):
        raise ApiError(
            500, "internal_error", "The transcript's redactions could not be read."
        ) from None


def _sidecar_bytes(store: CaseStore, case_id: str, rec: DerivativeRecord) -> bytes | None:
    try:
        data = (
            derivatives.derivatives_dir(store, case_id) / f"{rec.derivative_id}.json"
        ).read_bytes()
    except OSError:
        return None
    return data if sha256_hex(data) == rec.derivative_sha256 else None


def transcript_sidecar(
    store: CaseStore, case_id: str, rec: DerivativeRecord
) -> TranscriptSidecar | None:
    data = _sidecar_bytes(store, case_id, rec) if rec.kind == "text_transcript" else None
    try:
        return TranscriptSidecar.model_validate_json(data) if data else None
    except ValidationError:
        return None


def translation_sidecar(
    store: CaseStore, case_id: str, rec: DerivativeRecord
) -> TranslationSidecar | None:
    data = _sidecar_bytes(store, case_id, rec) if rec.kind == "text_translation" else None
    try:
        return TranslationSidecar.model_validate_json(data) if data else None
    except ValidationError:
        return None


def _attempts(store: CaseStore, case_id: str) -> list[dict[str, Any]]:
    try:
        got = json.loads((_speech_dir(store, case_id) / "attempts.json").read_bytes())
        return list(got) if isinstance(got, list) else []
    except (OSError, ValueError):
        return []


def _record_gap(
    store: CaseStore,
    case_id: str,
    file_id: str,
    file_sha256: str,
    gaps: list[CoverageGap],
    **fields: Any,
) -> None:
    """Keep the attempt's gaps (codes and fixed text only) and record them in the trail."""
    try:
        entry = store.record(
            case_id,
            "speech_coverage_gap",
            file_id=file_id,
            file_sha256=file_sha256,
            codes=[g.code for g in gaps],
            **fields,
        )
    except OSError:
        raise _audit_failed() from None
    d = _speech_dir(store, case_id)
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    kept = _attempts(store, case_id)
    kept.append(
        {
            "file_id": file_id,
            "file_sha256": file_sha256,
            "seq": int(entry["seq"]),
            "gaps": [g.model_dump(mode="json") for g in gaps],
        }
    )
    _write_atomic(d / "attempts.json", json.dumps(kept[-ATTEMPTS_KEPT:]).encode())


def _pairs() -> str:
    return ", ".join(f"{a} to {b}" for a, b in TRANSLATION_PAIRS)


def _gap_error(gaps: list[CoverageGap]) -> ApiError:
    return ApiError(422, gaps[0].code, gaps[0].detail)


# -- runtimes ---------------------------------------------------------------------------------


def _runtime_error(exc: ModelRuntimeError) -> ApiError:
    # Exception messages carry ids, names and counts only (model_runtime/client.py).
    return ApiError(503, exc.code, f"The local model could not run: {exc}.")


def asr_runtime(settings: Settings) -> WhisperCliRuntime:
    """The pinned speech-to-text runtime; RuntimeUnavailable / PinMismatch otherwise."""
    entry = asr_entry(settings.model_registry_path, settings.asr_revision)
    if settings.asr_cli is None:
        raise RuntimeUnavailable("no speech-to-text CLI is configured")
    rt = WhisperCliRuntime(settings.asr_cli, entry, settings.models_dir, settings.asr_timeout_s)
    rt.check()
    return rt


def translator(settings: Settings, case_id: str) -> ChatTranslator:
    """The pinned translation client for one case (its request log in the case folder)."""
    if not settings.translation_endpoint or not settings.translation_revision:
        raise RuntimeUnavailable("no translation model is configured")
    try:
        entry = load_registry(settings.model_registry_path).by_revision(
            settings.translation_revision
        )
    except (OSError, ValueError) as exc:
        raise RuntimeUnavailable("the model registry is missing or invalid") from exc
    if entry is None:
        raise PinMismatch("the configured translation model revision is not in the registry")
    try:
        client = LoopbackChatClient(
            settings.translation_endpoint,
            entry,
            settings.models_dir,
            settings.model_deployment,
            RequestLog(settings.cases_dir / case_id / "model_runtime" / "requests.jsonl"),
        )
    except ValueError as exc:
        raise RuntimeUnavailable("the translation endpoint is not a loopback URL") from exc
    return ChatTranslator(client)


def _runtime_state(
    settings: Settings, revision: str | None, configured: bool, envs: list[str]
) -> SpeechRuntimeState:
    if not configured or not revision:
        return SpeechRuntimeState(
            state="not_configured", detail="Not configured on this machine.", configured_by=envs
        )
    try:
        entry = load_registry(settings.model_registry_path).by_revision(revision)
    except (OSError, ValueError):
        entry = None
    if entry is None:
        return SpeechRuntimeState(
            state="pin_mismatch",
            detail="The configured revision is not in the model registry.",
            revision=revision,
            configured_by=envs,
        )
    base: dict[str, Any] = {
        "model_id": entry.model_id,
        "revision": entry.revision,
        "evaluation_status": entry.evaluation_status,
        "configured_by": envs,
    }
    installed = install_state(settings.models_dir, entry).state
    if installed != "installed":
        return SpeechRuntimeState(
            state="pin_mismatch",
            detail=f"The pinned model is not installed and verified ({installed}).",
            **base,
        )
    return SpeechRuntimeState(
        state="available",
        detail="Configured with the installed, hash-verified pinned model; the runtime is "
        "checked again on every run.",
        **base,
    )


def _asr_state(settings: Settings) -> SpeechRuntimeState:
    st = _runtime_state(
        settings,
        settings.asr_revision,
        settings.asr_cli is not None,
        [ASR_CLI_ENV, ASR_REVISION_ENV],
    )
    if st.state == "available" and settings.asr_cli is not None and not settings.asr_cli.is_file():
        return st.model_copy(
            update={"state": "unavailable", "detail": "The speech-to-text CLI is not on disk."}
        )
    return st


def _translation_state(settings: Settings) -> SpeechRuntimeState:
    return _runtime_state(
        settings,
        settings.translation_revision,
        bool(settings.translation_endpoint),
        [TRANSLATION_ENDPOINT_ENV, TRANSLATION_REVISION_ENV],
    )


# -- coverage ---------------------------------------------------------------------------------


def format_gaps(fmt: AudioFormat) -> list[CoverageGap]:
    """Why a recording is not in the one supported ASR format (empty when it is)."""
    out = []
    if fmt.codec != ASR_CODEC:
        out.append(
            CoverageGap(
                code="codec_unsupported",
                detail=f"Speech-to-text reads {ASR_CODEC} only; this recording is {fmt.codec}.",
            )
        )
    if fmt.sample_rate != ASR_SAMPLE_RATE:
        out.append(
            CoverageGap(
                code="sample_rate_unsupported",
                detail=f"Speech-to-text reads {ASR_SAMPLE_RATE} Hz only (nothing is resampled); "
                f"this recording is {fmt.sample_rate} Hz.",
            )
        )
    if fmt.channels != ASR_CHANNELS:
        out.append(
            CoverageGap(
                code="channels_unsupported",
                detail=f"Speech-to-text reads one channel only; this recording has {fmt.channels}.",
            )
        )
    if not out and not fmt.n_frames:
        out.append(CoverageGap(code="no_frames", detail="The recording holds no whole frames."))
    return out


def _read_format(data: bytes) -> AudioFormat | None:
    try:
        return read_wav(data).format
    except WavError:
        return None


# -- the transcript and its redactions ------------------------------------------------------


@dataclass(frozen=True)
class Loaded:
    """A speech derivative read from its kept bytes, with its transcript and redactions."""

    rec: DerivativeRecord
    transcript: TranscriptSidecar
    transcript_id: str
    translation: TranslationSidecar | None
    redacted: frozenset[int]
    """Transcript segment indexes withheld by a redaction."""


def _overlaps(s: TranscriptSegment, r: SpeechRedaction) -> bool:
    return s.sample_start < r.sample_end and r.sample_start < s.sample_end


def _redacted(sc: TranscriptSidecar, reds: list[SpeechRedaction]) -> frozenset[int]:
    return frozenset(s.index for s in sc.segments if any(_overlaps(s, r) for r in reds))


def load(store: CaseStore, case_id: str, rec: DerivativeRecord) -> Loaded | None:
    """The derivative as kept now (None when its bytes, or its transcript's, are not)."""
    if rec.kind == "text_transcript":
        sc = transcript_sidecar(store, case_id, rec)
        if sc is None:
            return None
        reds = _redactions(store, case_id, rec.derivative_id)
        return Loaded(rec, sc, rec.derivative_id, None, _redacted(sc, reds))
    if rec.kind != "text_translation" or rec.source_derivative_id is None:
        return None
    tr = translation_sidecar(store, case_id, rec)
    parent = _record(store, case_id, rec.source_derivative_id)
    sc = transcript_sidecar(store, case_id, parent) if parent else None
    if tr is None or sc is None or parent is None:
        return None
    if tr.source_derivative_sha256 != parent.derivative_sha256:
        return None
    reds = _redactions(store, case_id, parent.derivative_id)
    return Loaded(rec, sc, parent.derivative_id, tr, _redacted(sc, reds))


def clip_ref(whole: ArtifactRef, sc: TranscriptSidecar, index: int) -> ArtifactRef:
    s = sc.segments[index]
    return whole.model_copy(
        update={
            "locator": AudioRangeLocator(
                stream_index=sc.stream_index,
                sample_start=s.sample_start,
                sample_end=s.sample_end,
                sample_rate=sc.sample_rate,
            )
        }
    )


def search_docs(ld: Loaded, row_artifact_id: str) -> list[Doc]:
    """The searched units of a speech derivative: one per segment, redacted ones left out.
    The unit's artifact is the recording's row; the locator names the derivative and segment."""
    if ld.translation is None:
        return [
            Doc(
                row_artifact_id,
                "text_transcript",
                "derivative:text_transcript",
                {"derivative_id": ld.rec.derivative_id, "segment_index": s.index},
                s.text,
            )
            for s in ld.transcript.segments
            if s.index not in ld.redacted
        ]
    return [
        Doc(
            row_artifact_id,
            "text_translation",
            "derivative:text_translation",
            {"derivative_id": ld.rec.derivative_id, "segment_index": t.index},
            t.text,
        )
        for t in ld.translation.segments
        if t.index not in ld.redacted and t.index < len(ld.transcript.segments)
    ]


def provenance(ld: Loaded) -> dict[str, Any]:
    out = derivatives.provenance(ld.rec)
    if ld.translation is None:
        out["language"] = ld.transcript.detected_language
    else:
        out["language"] = ld.translation.target_language
        out["source_language"] = ld.translation.source_language
        out["source_derivative_id"] = ld.transcript_id
    return out


# -- helpers ----------------------------------------------------------------------------------


def _record(store: CaseStore, case_id: str, derivative_id: str) -> DerivativeRecord | None:
    return next(
        (r for r in derivatives.records(store, case_id) if r.derivative_id == derivative_id),
        None,
    )


def _speech_record(
    store: CaseStore, case_id: str, derivative_id: str, kind: str = "text_transcript"
) -> DerivativeRecord:
    rec = _record(store, case_id, derivative_id)
    if rec is None or rec.kind != kind:
        raise ApiError(404, "derivative_not_found", "No transcript has that id.")
    return rec


def _whole_ref(case_id: str, src: Any) -> ArtifactRef:
    return ArtifactRef(
        case_id=case_id,
        file_id=src.file_id,
        file_sha256=src.file_sha256,
        parse_revision=src.parse_revision,
        locator=WholeLocator(),
    )


def _rec_ref(case_id: str, rec: DerivativeRecord) -> ArtifactRef:
    return ArtifactRef(
        case_id=case_id,
        file_id=rec.file_id,
        file_sha256=rec.file_sha256,
        parse_revision=rec.parse_revision,
        locator=WholeLocator(),
    )


def _current(case: dict[str, Any], rec: DerivativeRecord) -> bool:
    entry = next(
        (e for e in _wav_entries(case) if e["file_id"] == rec.file_id),
        None,
    )
    if entry is None:
        return False
    src = artifact_source(entry)
    return (src.file_sha256, src.parse_revision) == (rec.file_sha256, rec.parse_revision)


def _wav_entries(case: dict[str, Any]) -> list[dict[str, Any]]:
    return [e for e in artifact_entries(case) if e.get("reader") == "audio_wav"]


def _store_new(
    store: CaseStore, case_id: str, derivative_id: str, body: bytes, rec: DerivativeRecord
) -> DerivativeRecord:
    existing = derivatives.records(store, case_id)
    if len(existing) >= derivatives.DERIVATIVES_MAX:
        raise ApiError(
            409, "case_full", f"A case holds at most {derivatives.DERIVATIVES_MAX} derivatives."
        )
    if any(r.derivative_id == derivative_id for r in existing):
        raise ApiError(409, "conflict", "This derivative is already stored.")
    d = derivatives.derivatives_dir(store, case_id)
    try:
        d.mkdir(mode=0o700, parents=True, exist_ok=True)
        _write_new(d / f"{derivative_id}.json", body)
    except FileExistsError:
        raise ApiError(409, "conflict", "This derivative is already stored.") from None
    except OSError:
        raise _audit_failed() from None
    seq = derivatives._audit(store, case_id, "derivative_added", rec)
    rec = rec.model_copy(update={"added_seq": seq})
    derivatives._save(store, case_id, rec)
    return rec


def _summary(store: CaseStore, case_id: str, rec: DerivativeRecord) -> SpeechTranscriptSummary:
    sc = transcript_sidecar(store, case_id, rec)
    if sc is None:
        raise ApiError(409, "source_unavailable", "The transcript can't be read as it was kept.")
    reds = _redactions(store, case_id, rec.derivative_id)
    trs = []
    for t in derivatives.records(store, case_id):
        if t.kind == "text_translation" and t.source_derivative_id == rec.derivative_id:
            tsc = translation_sidecar(store, case_id, t)
            if tsc is not None:
                trs.append(_translation_summary(t, tsc))
    return SpeechTranscriptSummary(
        record=rec,
        declared_language=sc.declared_language,
        detected_language=sc.detected_language,
        n_segments=len(sc.segments),
        n_dropped=sc.n_dropped,
        redactions=reds,
        redacted_segments=sorted(_redacted(sc, reds)),
        engine=sc.engine,
        translations=trs,
    )


def _translation_summary(
    rec: DerivativeRecord, tsc: TranslationSidecar
) -> SpeechTranslationSummary:
    return SpeechTranslationSummary(
        record=rec,
        source_language=tsc.source_language,
        target_language=tsc.target_language,
        n_segments=len(tsc.segments),
        withheld=list(tsc.withheld),
        untranslated=list(tsc.untranslated),
        engine=tsc.engine,
    )


# -- routes -----------------------------------------------------------------------------------


@cases_router.get(
    "/{case_id}/speech",
    response_model=SpeechStatus,
    responses=error_responses(400, 404),
    summary="Speech-to-text and translation: runtimes, supported input, and each WAV exhibit's "
    "coverage gaps and derivatives (metadata only)",
)
def speech_status(
    case_id: CaseIdPath,
    response: Response,
    svc: Svc,
    store: Store,
    file_id: Annotated[str | None, Query(pattern=r"^E[1-9][0-9]{0,3}$")] = None,
) -> SpeechStatus:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    attempts = _attempts(store, case_id)
    recs = derivatives.records(store, case_id)
    out = []
    for entry in _wav_entries(case):
        if file_id is not None and entry["file_id"] != file_id:
            continue
        src = artifact_source(entry)
        try:
            data: bytes | None = _kept(store, case_id, entry)
        except ApiError:
            data = None
        fmt = _read_format(data) if data is not None else None
        gaps = (
            format_gaps(fmt)
            if fmt is not None
            else [
                CoverageGap(
                    code="recording_unreadable",
                    detail="The recording can't be read as it was added.",
                )
            ]
        )
        transcripts = [
            _summary(store, case_id, r)
            for r in recs
            if r.kind == "text_transcript"
            and (r.file_id, r.file_sha256, r.parse_revision)
            == (src.file_id, src.file_sha256, src.parse_revision)
        ]
        last = next(
            (
                a
                for a in reversed(attempts)
                if (a["file_id"], a["file_sha256"]) == (src.file_id, src.file_sha256)
            ),
            None,
        )
        newest = max((t.record.added_seq for t in transcripts), default=-1)
        if last is not None and last["seq"] > newest:
            known = {g.code for g in gaps}
            gaps += [CoverageGap.model_validate(g) for g in last["gaps"] if g["code"] not in known]
        for t in transcripts:
            if t.n_dropped and t.record.status != "revoked":
                gaps.append(
                    CoverageGap(
                        code="segment_out_of_range",
                        detail=f"{t.n_dropped} segment(s) the model placed outside the "
                        "recording or left empty were dropped.",
                        derivative_id=t.record.derivative_id,
                    )
                )
        out.append(
            SpeechExhibit(
                file_id=src.file_id,
                file_sha256=src.file_sha256,
                parse_revision=src.parse_revision,
                codec=fmt.codec if fmt else None,
                sample_rate=fmt.sample_rate if fmt else None,
                channels=fmt.channels if fmt else None,
                n_frames=fmt.n_frames if fmt else None,
                eligible=fmt is not None and not format_gaps(fmt),
                gaps=gaps,
                transcripts=transcripts,
            )
        )
    return SpeechStatus(
        supported_format=SupportedFormat(),
        languages=list(ASR_LANGUAGES),
        translation_pairs=[list(p) for p in TRANSLATION_PAIRS],
        asr=_asr_state(svc.settings),
        translation=_translation_state(svc.settings),
        exhibits=out,
    )


def _segments(out: AsrOutput, n_frames: int) -> tuple[list[TranscriptSegment], int]:
    """The model's segments on native samples (1 ms = 16 samples at 16 kHz), clipped to the
    recording; segments outside it or without text are dropped and counted."""
    segs: list[TranscriptSegment] = []
    dropped = 0
    for s in out.segments:
        start = max(s.from_ms, 0) * SAMPLES_PER_MS
        end = min(s.to_ms * SAMPLES_PER_MS, n_frames)
        text = " ".join(s.text.split())[:SEGMENT_TEXT_MAX]
        if start >= n_frames or end <= start or not text or len(segs) >= SEGMENTS_MAX:
            dropped += 1
            continue
        segs.append(
            TranscriptSegment(index=len(segs), sample_start=start, sample_end=end, text=text)
        )
    return segs, dropped


@cases_router.post(
    "/{case_id}/exhibits/{file_id}/transcribe",
    status_code=201,
    response_model=DerivativeRecord,
    responses=error_responses(400, 404, 409, 422, 500, 503),
    summary="Transcribe a WAV recording with the pinned local speech model (a pending "
    "transcript, or 422 with the coverage gap; never echoed)",
)
def transcribe(
    case_id: CaseIdPath, file_id: FileIdPath, body: TranscribeRequest, svc: Svc, store: Store
) -> DerivativeRecord:
    case = _get(store, case_id)
    entry = _audio_entry(case, file_id)
    src = artifact_source(entry)
    data = _kept(store, case_id, entry)
    fmt = _read_format(data)
    gaps = (
        [CoverageGap(code="recording_unreadable", detail="The recording can't be read as WAV.")]
        if fmt is None
        else format_gaps(fmt)
    )
    if gaps:
        _record_gap(
            store, case_id, src.file_id, src.file_sha256, gaps, declared_language=body.language
        )
        raise _gap_error(gaps)
    assert fmt is not None and fmt.n_frames
    try:
        rt = asr_runtime(svc.settings)
    except ModelRuntimeError as exc:
        raise _runtime_error(exc) from None
    work = _speech_dir(store, case_id) / "work" / uuid.uuid4().hex
    try:
        work.mkdir(mode=0o700, parents=True)
        _write_new(work / "input.wav", data)
        out = rt.transcribe(work / "input.wav", work)
    except ModelRuntimeError as exc:
        raise _runtime_error(exc) from None
    finally:
        shutil.rmtree(work, ignore_errors=True)
    heard = out.language
    if heard is None or heard != body.language:
        gap = (
            CoverageGap(
                code="language_undetermined",
                detail="The speech model reported no language: no transcript was kept.",
            )
            if heard is None
            else CoverageGap(
                code="language_mismatch",
                detail=f"Declared {body.language}, but the speech model heard {heard}: no "
                "transcript was kept.",
            )
        )
        _record_gap(
            store,
            case_id,
            src.file_id,
            src.file_sha256,
            [gap],
            declared_language=body.language,
            detected_language=heard,
        )
        raise _gap_error([gap])
    segs, dropped = _segments(out, fmt.n_frames)
    if not segs:
        gap = CoverageGap(
            code="no_speech", detail="The speech model returned no segment inside the recording."
        )
        _record_gap(store, case_id, src.file_id, src.file_sha256, [gap], n_dropped=dropped)
        raise _gap_error([gap])
    sc = TranscriptSidecar(
        engine=out.engine,
        declared_language=body.language,
        detected_language=heard,
        file_sha256=src.file_sha256,
        sample_rate=fmt.sample_rate,
        n_frames=fmt.n_frames,
        segments=tuple(segs),
        n_dropped=dropped,
    )
    raw = canonical(sc.model_dump(mode="json")).encode("utf-8")
    sha = sha256_hex(raw)
    whole = _whole_ref(case_id, src)
    derivative_id = digest_id({"audio": whole.artifact_id(), "derivative_sha256": sha})
    rec = DerivativeRecord(
        derivative_id=derivative_id,
        kind="text_transcript",
        derivative_sha256=sha,
        file_id=src.file_id,
        file_sha256=src.file_sha256,
        parse_revision=src.parse_revision,
        method="asr",
        engine=out.engine.model_id,
        engine_version=out.engine.revision,
        n_words=len(segs),
        status="pending",
        added_at=store.now(),
        added_seq=0,
        language=heard,
    )
    return _store_new(store, case_id, derivative_id, raw, rec)


@cases_router.post(
    "/{case_id}/speech/{derivative_id}/translate",
    status_code=201,
    response_model=DerivativeRecord,
    responses=error_responses(400, 404, 409, 422, 500, 503),
    summary="Translate an approved transcript for the declared pair with the pinned local "
    "model (a pending translation; redacted segments are not sent)",
)
def translate(
    case_id: CaseIdPath,
    derivative_id: DerivativeIdPath,
    body: TranslateRequest,
    svc: Svc,
    store: Store,
) -> DerivativeRecord:
    case = _get(store, case_id)
    rec = _speech_record(store, case_id, derivative_id)
    if rec.status != "approved" or not _current(case, rec):
        raise ApiError(
            409,
            "derivative_state",
            "Only an approved transcript of the current recording can be translated.",
        )
    ld = load(store, case_id, rec)
    if ld is None:
        raise ApiError(409, "source_unavailable", "The transcript can't be read as it was kept.")
    pair = (ld.transcript.detected_language, body.target_language)
    if pair not in TRANSLATION_PAIRS:
        gap = CoverageGap(
            code="language_pair_unsupported",
            detail=f"Translation is declared for {_pairs()} only; this transcript is "
            f"{pair[0]} and {pair[1]} was asked.",
            derivative_id=rec.derivative_id,
        )
        _record_gap(
            store, case_id, rec.file_id, rec.file_sha256, [gap], derivative_id=derivative_id
        )
        raise _gap_error([gap])
    try:
        tr = translator(svc.settings, case_id)
    except ModelRuntimeError as exc:
        raise _runtime_error(exc) from None
    sent = [s for s in ld.transcript.segments if s.index not in ld.redacted]
    try:
        got = tr.translate([s.text for s in sent], pair[0], pair[1])
    except ModelRuntimeError as exc:
        raise _runtime_error(exc) from None
    if got.engine is None:
        raise ApiError(409, "nothing_to_translate", "Every segment of this transcript is redacted.")
    segs = [
        TranslatedSegment(index=s.index, text=t.text[: 4 * SEGMENT_TEXT_MAX], truncated=t.truncated)
        for s, t in zip(sent, got.texts, strict=True)
        if t.text
    ]
    tsc = TranslationSidecar(
        engine=got.engine,
        source_derivative_id=rec.derivative_id,
        source_derivative_sha256=rec.derivative_sha256,
        source_language=pair[0],
        target_language=pair[1],
        segments=tuple(segs),
        withheld=tuple(sorted(ld.redacted)),
        untranslated=tuple(s.index for s, t in zip(sent, got.texts, strict=True) if not t.text),
    )
    raw = canonical(tsc.model_dump(mode="json")).encode("utf-8")
    sha = sha256_hex(raw)
    new_id = digest_id({"transcript": rec.derivative_id, "derivative_sha256": sha})
    out = DerivativeRecord(
        derivative_id=new_id,
        kind="text_translation",
        derivative_sha256=sha,
        file_id=rec.file_id,
        file_sha256=rec.file_sha256,
        parse_revision=rec.parse_revision,
        method="translation",
        engine=got.engine.model_id,
        engine_version=got.engine.revision,
        n_words=len(segs),
        status="pending",
        added_at=store.now(),
        added_seq=0,
        language=pair[1],
        source_derivative_id=rec.derivative_id,
    )
    return _store_new(store, case_id, new_id, raw, out)


@cases_router.post(
    "/{case_id}/speech/{derivative_id}/view",
    response_model=TranscriptView,
    responses=error_responses(400, 404, 409, 500),
    summary="A transcript's segments beside one translation (recorded as viewed before it is "
    "returned; redacted segments have no text)",
)
def view_transcript(
    case_id: CaseIdPath,
    derivative_id: DerivativeIdPath,
    body: ViewRequest,
    response: Response,
    store: Store,
) -> TranscriptView:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    rec = _speech_record(store, case_id, derivative_id)
    if rec.status == "revoked":
        raise ApiError(409, "derivative_state", "This transcript was revoked.")
    if not _current(case, rec):
        raise ApiError(409, "source_unavailable", "The recording changed since this transcript.")
    summary = _summary(store, case_id, rec)
    ld = load(store, case_id, rec)
    assert ld is not None
    live = [t for t in summary.translations if t.record.status != "revoked"]
    chosen = (
        next((t for t in live if t.record.derivative_id == body.translation_id), None)
        if body.translation_id
        else (live[-1] if live else None)
    )
    if body.translation_id and chosen is None:
        raise ApiError(
            404, "derivative_not_found", "No translation of this transcript has that id."
        )
    tsc = translation_sidecar(store, case_id, chosen.record) if chosen else None
    by_index = {t.index: t for t in tsc.segments} if tsc else {}
    untranslated = set(tsc.untranslated) if tsc else set()
    whole = _rec_ref(case_id, rec)
    segs = []
    for s in ld.transcript.segments:
        red = s.index in ld.redacted
        t = by_index.get(s.index)
        state: Literal["shown", "none", "withheld", "untranslated"] = (
            "none"
            if tsc is None
            else "withheld"
            if red
            else "shown"
            if t is not None
            else "untranslated"
            if s.index in untranslated
            else "withheld"
        )
        segs.append(
            SegmentView(
                index=s.index,
                ref=clip_ref(whole, ld.transcript, s.index),
                text=None if red else s.text,
                redacted=red,
                translation=t.text if t is not None and state == "shown" else None,
                translation_truncated=bool(t and t.truncated and state == "shown"),
                translation_state=state,
            )
        )
    try:
        store.record(
            case_id,
            "content_viewed",
            kind="speech_transcript",
            file_id=rec.file_id,
            file_sha256=rec.file_sha256,
            parse_revision=rec.parse_revision,
            derivative_id=rec.derivative_id,
            translation_id=chosen.record.derivative_id if chosen else None,
            n_shown=sum(1 for s in segs if not s.redacted),
        )
    except OSError:
        raise _audit_failed() from None
    return TranscriptView(transcript=summary, translation=chosen, segments=segs)


@cases_router.post(
    "/{case_id}/speech/{derivative_id}/redactions",
    status_code=201,
    response_model=SpeechTranscriptSummary,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Redact an interval of a transcript: its segments leave search, translation, views "
    "and export at once",
)
def redact_interval(
    case_id: CaseIdPath,
    derivative_id: DerivativeIdPath,
    body: RedactRequest,
    store: Store,
) -> SpeechTranscriptSummary:
    _get(store, case_id)
    rec = _speech_record(store, case_id, derivative_id)
    if rec.status == "revoked":
        raise ApiError(409, "derivative_state", "This transcript was revoked.")
    sc = transcript_sidecar(store, case_id, rec)
    if sc is None:
        raise ApiError(409, "source_unavailable", "The transcript can't be read as it was kept.")
    if body.sample_end <= body.sample_start or body.sample_end > sc.n_frames:
        raise ApiError(
            422, "range_out_of_recording", f"A redaction is [start, end) with end <= {sc.n_frames}."
        )
    reds = _redactions(store, case_id, derivative_id)
    if len(reds) >= REDACTIONS_MAX:
        raise ApiError(409, "case_full", f"A transcript holds at most {REDACTIONS_MAX} redactions.")
    probe = SpeechRedaction(
        redaction_id=digest_id({"t": derivative_id, "s": body.sample_start, "e": body.sample_end}),
        sample_start=body.sample_start,
        sample_end=body.sample_end,
        seq=0,
    )
    touched = [s.index for s in sc.segments if _overlaps(s, probe)]
    children = [
        r.derivative_id
        for r in derivatives.records(store, case_id)
        if r.source_derivative_id == derivative_id
    ]
    # Under the index lock, out of the index first (and every stored run that hit it), so no
    # search can re-index the old segments in between and a failed write leaves nothing found.
    with search_index.index_lock():
        with search_index.open_index(store._case_dir(case_id), create=False) as db:
            if db is not None:
                for d in [derivative_id, *children]:
                    search_index.remove_source(db, rec.file_id, d)
                search_index.drop_runs_hitting(db, {derivative_id, *children})
        try:
            entry = store.record(
                case_id,
                "speech_interval_redacted",
                file_id=rec.file_id,
                file_sha256=rec.file_sha256,
                derivative_id=derivative_id,
                redaction_id=probe.redaction_id,
                sample_start=body.sample_start,
                sample_end=body.sample_end,
                n_segments=len(touched),
            )
        except OSError:
            raise _audit_failed() from None
        reds.append(probe.model_copy(update={"seq": int(entry["seq"])}))
        _write_atomic(
            _meta_path(store, case_id, derivative_id),
            json.dumps({"redactions": [r.model_dump(mode="json") for r in reds]}).encode(),
        )
    return _summary(store, case_id, rec)


@cases_router.post(
    "/{case_id}/speech/{derivative_id}/export",
    responses={200: {"content": {"application/json": {}}}, **error_responses(400, 404, 409, 500)},
    summary="An approved transcript and its approved translations as one canonical JSON "
    "document, without redacted text (recorded as exported first)",
)
def export_transcript(
    case_id: CaseIdPath, derivative_id: DerivativeIdPath, store: Store
) -> Response:
    case = _get(store, case_id)
    rec = _speech_record(store, case_id, derivative_id)
    if rec.status != "approved" or not _current(case, rec):
        raise ApiError(
            409,
            "derivative_state",
            "Only an approved transcript of the current recording is exported.",
        )
    ld = load(store, case_id, rec)
    if ld is None:
        raise ApiError(409, "source_unavailable", "The transcript can't be read as it was kept.")
    whole = _rec_ref(case_id, rec)
    approved = [
        r
        for r in derivatives.records(store, case_id)
        if r.kind == "text_translation"
        and r.source_derivative_id == derivative_id
        and r.status == "approved"
    ]
    translations = []
    for t in approved:
        tsc = translation_sidecar(store, case_id, t)
        if tsc is None:
            continue
        translations.append(
            {
                "derivative_id": t.derivative_id,
                "derivative_sha256": t.derivative_sha256,
                "approved_seq": t.approved_seq,
                "engine": tsc.engine.model_dump(mode="json"),
                "source_language": tsc.source_language,
                "target_language": tsc.target_language,
                "label": "Machine translation of the transcript (a derivative of a derivative; "
                "not the original speech)",
                "segments": [
                    {"index": s.index, "text": s.text, "truncated": s.truncated}
                    for s in tsc.segments
                    if s.index not in ld.redacted
                ],
            }
        )
    doc = {
        "schema_version": "speech-export-v1",
        "case_id": case_id,
        "recording": whole.model_dump(mode="json"),
        "transcript": {
            "derivative_id": rec.derivative_id,
            "derivative_sha256": rec.derivative_sha256,
            "approved_seq": rec.approved_seq,
            "engine": ld.transcript.engine.model_dump(mode="json"),
            "declared_language": ld.transcript.declared_language,
            "detected_language": ld.transcript.detected_language,
            "label": "Machine transcript of the recording (a derivative; the original speech is "
            "the recording)",
            "segments": [
                {
                    "index": s.index,
                    "ref": clip_ref(whole, ld.transcript, s.index).model_dump(mode="json"),
                    **({"withheld": "redacted"} if s.index in ld.redacted else {"text": s.text}),
                }
                for s in ld.transcript.segments
            ],
        },
        "translations": translations,
    }
    raw = canonical(doc).encode("utf-8")
    try:
        store.record(
            case_id,
            "case_exported",
            export_sha256=sha256_hex(raw),
            n_items=1 + len(translations),
            file_id=rec.file_id,
            derivative_id=rec.derivative_id,
            derivative_kind="text_transcript",
        )
    except OSError:
        raise _audit_failed() from None
    return Response(
        raw,
        media_type="application/json",
        headers={
            "Cache-Control": "no-store",
            "Content-Disposition": f'attachment; filename="{rec.file_id}-transcript-'
            f'{rec.derivative_id[:12]}.json"',
        },
    )
