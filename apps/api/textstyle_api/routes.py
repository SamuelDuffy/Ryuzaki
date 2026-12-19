"""/v1 routes (outline 12.1, minus presign and cancel). Comparisons run synchronously."""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Annotated, Any, Literal

from fastapi import APIRouter, Cookie, Depends, File, Form, Request, Response, UploadFile
from fastapi.responses import HTMLResponse
from pydantic import Field, TypeAdapter, ValidationError
from textstyle_core.ingest import PARSER_VERSION, ParseResult
from textstyle_core.quality.register import REGISTER_GATE_VERSION
from textstyle_core.schemas import ComparisonReport

from .audit import AuditLog, canonical, sha256_hex
from .conversations import facts_for
from .document import render_document
from .eligibility import apply_evidence
from .errors import ApiError, error_responses, not_found
from .evidence_quality import accept_review, evidence_checks
from .field_mapping import CHECK_CODES, NotMappable, check_mapping, file_structure
from .log_redaction import SafeStr
from .manifest import RunFacts, build_manifest, local_build
from .parsing import (
    PooledPart,
    UnusableUpload,
    eligible_texts,
    has_speaker,
    parse_upload,
    prepare_pooled_side,
    preview,
    refine_format,
)
from .scoring import MOCK_PROFILE, ModelProfile, compare
from .scoring_wiring import REGISTER_GATE_MIN_MESSAGES
from .sessions import Job, SessionStore
from .settings import API_VERSION, Settings
from .transport import (
    CASE_FILE_ID_PATTERN,
    CASE_ID_PATTERN,
    MAX_POOLED,
    ChatFormat,
    ComparisonSpec,
    Evidence,
    EvidenceFile,
    EvidenceQuality,
    EvidenceReview,
    EvidenceReviewIn,
    FieldMapping,
    HealthResponse,
    JobStatusResponse,
    MappingSource,
    ModelProfileOut,
    ModelsResponse,
    ParsePreviewResponse,
    PooledAccount,
    PooledAccountIn,
    ProfileRulesResponse,
    RegisterVerdict,
    ReportResponse,
    ReviewPhrasing,
    ReviewWarningId,
    SpeakerSummary,
    Stage,
)

if TYPE_CHECKING:
    from textstyle_core.schemas import Corpus

    from .cases import CaseStore

log = logging.getLogger("textstyle_api.routes")

SESSION_COOKIE = "textstyle_session"
_SUFFIXES: dict[str, ChatFormat] = {
    ".txt": "txt",
    ".json": "json",
    ".mbox": "email",
    ".eml": "email",
    # Unknown record formats, read with a field mapping (F7b).
    ".csv": "mapped",
    ".jsonl": "mapped",
    ".ndjson": "mapped",
}
_MEDIA_TYPES = {
    "",
    "text/plain",
    "application/json",
    "text/json",
    "application/octet-stream",
    "application/mbox",
    "message/rfc822",
    "text/csv",
    "application/csv",
    "application/vnd.ms-excel",
    "application/x-ndjson",
    "application/jsonl",
}


@dataclass
class Services:
    settings: Settings
    store: SessionStore
    profiles: dict[str, ModelProfile]
    audit: AuditLog
    code_version: str


def services(request: Request) -> Services:
    svc: Services = request.app.state.services
    return svc


Svc = Annotated[Services, Depends(services)]


def session_id(
    response: Response,
    svc: Svc,
    textstyle_session: Annotated[str | None, Cookie()] = None,
) -> str:
    """Resolve or issue the caller's session (opaque cookie) and refresh its TTL."""
    sid = svc.store.resolve_session(textstyle_session)
    response.set_cookie(
        SESSION_COOKIE,
        sid,
        max_age=int(svc.settings.session_ttl.total_seconds()),
        httponly=True,
        samesite="lax",
        secure=svc.settings.cookie_secure,
    )
    return sid


Session = Annotated[str, Depends(session_id)]

router = APIRouter(prefix="/v1")


@router.get("/health/live", response_model=HealthResponse, tags=["health"])
def health_live() -> HealthResponse:
    return HealthResponse(status="ok")


@router.get(
    "/health/ready",
    response_model=HealthResponse,
    responses=error_responses(503),
    tags=["health"],
)
def health_ready(svc: Svc) -> HealthResponse:
    if not svc.profiles:
        raise ApiError(503, "unavailable", "No model profile is loaded.")
    return HealthResponse(status="ready")


@router.get("/models", response_model=ModelsResponse, tags=["models"])
def list_models(svc: Svc) -> ModelsResponse:
    return ModelsResponse(
        models=[
            ModelProfileOut(
                model_profile=p.model_profile,
                model_version=p.model_version,
                is_mock=p.is_mock,
                description=p.description,
                score_semantics="uncalibrated_similarity",
                calibrated=False,
                calibration_population=None,
            )
            for p in svc.profiles.values()
        ]
    )


_REGISTERS = ("sms", "email", "forum", "irc", "essay", "wiki_article", "wiki_talk")


@router.get(
    "/models/{model_profile}/rules",
    response_model=ProfileRulesResponse,
    responses=error_responses(404),
    tags=["models"],
    summary="Size and register rules of a calibrated profile (none for the mock)",
)
def profile_rules(model_profile: str, svc: Svc) -> ProfileRulesResponse:
    profile = svc.profiles.get(model_profile)
    rules_fn = getattr(profile.pipeline, "rules", None) if profile is not None else None
    if profile is None or rules_fn is None:
        raise ApiError(404, "not_found", "No calibrated rules for this model_profile.")
    registers = rules_fn()
    return ProfileRulesResponse(
        model_profile=profile.model_profile,
        model_version=profile.model_version,
        registers=registers,
        unsupported_registers=[r for r in _REGISTERS if r not in registers],
    )


async def _read_upload(
    file: UploadFile, field: str, svc: Svc, mapping: FieldMapping | None = None
) -> tuple[bytes, ChatFormat]:
    name = (file.filename or "").lower()
    fmt = next((f for s, f in _SUFFIXES.items() if name.endswith(s)), None)
    media = (file.content_type or "").split(";")[0].strip().lower()
    if fmt is None or media not in _MEDIA_TYPES:
        raise ApiError(
            415,
            "unsupported_media_type",
            f"{field}: use a chat export (.txt, .json), email (.mbox, .eml), or records "
            "(.csv, .jsonl) with a field mapping.",
        )
    limit = svc.settings.max_file_bytes
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise ApiError(413, "payload_too_large", f"{field} exceeds {limit} bytes.")
    if mapping is not None:
        if fmt not in ("json", "mapped"):
            raise ApiError(
                422, "mapping_not_applicable", f"{field}: only CSV or JSON records take a mapping."
            )
        return data, "mapped"
    return data, refine_format(fmt, name, data)


def mapping_form(raw: str | None, field: str) -> FieldMapping | None:
    """A mapping sent as a multipart form field (JSON object). Errors never echo it."""
    if raw is None or not raw.strip():
        return None
    try:
        return FieldMapping.model_validate_json(raw)
    except ValidationError:
        raise ApiError(
            400,
            "invalid_mapping",
            f"{field}: expected a JSON object with 'speaker' and 'text' field paths "
            "(optional 'timestamp', 'conversation_id').",
        ) from None


_REVIEW_IDS: TypeAdapter[list[ReviewWarningId]] = TypeAdapter(list[ReviewWarningId])


def _review_ids(raw: str | None) -> list[ReviewWarningId] | None:
    """The automatic checks' warning ids shown before Compare, as a JSON array ("[]" = none
    fired); None = the checks did not run."""
    if raw is None:
        return None
    try:
        return _REVIEW_IDS.validate_json(raw)
    except ValidationError:
        raise ApiError(
            400, "malformed_request", "review_warning_ids: expected a JSON array of warning ids."
        ) from None


def _evidence_review(raw: str | None) -> EvidenceReviewIn | None:
    """T07: the examiner's review of the evidence checks shown before Compare (JSON)."""
    if raw is None:
        return None
    try:
        return EvidenceReviewIn.model_validate_json(raw)
    except ValidationError:
        raise ApiError(
            400,
            "malformed_request",
            "evidence_review: expected {checks_sha256, reviewed: [issue codes]}.",
        ) from None


_POOL: TypeAdapter[list[PooledAccountIn]] = TypeAdapter(
    Annotated[list[PooledAccountIn], Field(min_length=1, max_length=MAX_POOLED)]
)


def _pool_form(raw: str | None, field: str) -> list[PooledAccountIn]:
    """Linked accounts to pool into a side (F6b), as a JSON array. Errors never echo it."""
    if raw is None:
        return []
    try:
        return _POOL.validate_json(raw)
    except ValidationError:
        raise ApiError(
            400,
            "malformed_request",
            f"{field}: expected a JSON array of 1 to {MAX_POOLED} linked accounts "
            "({file, speaker, file_id?, link_basis?}).",
        ) from None


@dataclass(frozen=True)
class _Pooled:
    item: PooledAccountIn
    parsed: ParseResult
    data: bytes
    fmt: ChatFormat


def _pool_side(
    items: list[PooledAccountIn],
    files: list[tuple[bytes, ChatFormat, ParseResult]],
    field: str,
) -> list[_Pooled]:
    out = []
    for i, item in enumerate(items):
        if item.file >= len(files):
            raise ApiError(422, "invalid_pool", f"{field}[{i}] names a file that was not sent.")
        data, fmt, parsed = files[item.file]
        if not has_speaker(parsed, item.speaker):
            # Exact name match only. Do not echo the requested name back.
            raise ApiError(422, "speaker_not_found", f"{field}[{i}] has no messages in its file.")
        out.append(_Pooled(item, parsed, data, fmt))
    return out


def _check_pool_sides(
    side_a: list[tuple[str, str]], side_b: list[tuple[str, str]], pooled: bool
) -> None:
    """Each side as (file sha256, exact speaker) accounts, its own account first. An account
    is never pooled twice into a side, and never pooled into a side when it is on the other."""
    for side, name in ((side_a, "known"), (side_b, "questioned")):
        if len(set(side)) < len(side):
            raise ApiError(
                422,
                "pool_duplicate",
                f"The {name} side lists the same account more than once.",
            )
    if pooled and (set(side_a[1:]) & set(side_b) or set(side_b[1:]) & set(side_a)):
        raise ApiError(
            422,
            "pool_overlap",
            "A linked account to pool is on the other side of the comparison. An account can "
            "be on one side only: unlink it or compare without pooling.",
        )


def _pool_note(side: str, pooled: list[PooledAccount], population: str | None) -> str:
    calibration = (
        f"The calibration ({population}) was fitted on single accounts"
        if population
        else "Any calibration was fitted on single accounts"
    )
    return (
        f"Pooled {side} side: the messages of {len(pooled) + 1} accounts the examiner linked as "
        "one person were combined into one sample. The link is the examiner's assumption, not "
        "something Ryuzaki established; if the accounts are not one person, this result does "
        f"not hold. {calibration}, so a pooled side is outside the conditions the score was "
        "calibrated on."
    )


def _mapping_dict(m: FieldMapping) -> dict[str, str]:
    return {k: v for k, v in m.model_dump().items() if v is not None}


def _needs_mapping(field: str) -> ApiError:
    return ApiError(
        422,
        "needs_mapping",
        f"{field}: this file's format isn't recognised. Choose which fields hold the account "
        "and the message text (POST /v1/file-structure, then send a mapping).",
    )


def _parse(
    svc: Svc, data: bytes, fmt: ChatFormat, field: str, mapping: FieldMapping | None = None
) -> ParseResult:
    limit = svc.settings.max_file_bytes
    if fmt == "mapped":
        if mapping is None:
            raise _needs_mapping(field)
        try:
            problems = check_mapping(file_structure(data, max_bytes=limit), _mapping_dict(mapping))
        except NotMappable as e:
            raise ApiError(422, "not_mappable", f"{field}: {e.message}") from None
        if problems:
            # Codes and fixed sentences only: never a field path or a value.
            raise ApiError(
                422,
                "invalid_mapping",
                f"{field}: {' '.join(CHECK_CODES.get(p, p) for p in problems)} "
                f"({', '.join(problems)})",
            )
    try:
        parsed = parse_upload(
            data,
            fmt,
            source_id=field,
            max_bytes=limit,
            mapping=None if mapping is None else _mapping_dict(mapping),
        )
    except UnusableUpload as e:
        if fmt == "json" and _mappable(data, limit):
            raise _needs_mapping(field) from None
        # e.detail comes from core and carries positions only, never content.
        raise ApiError(422, "unusable_content", f"{field}: {e.reason} ({e.detail}).") from None
    if not parsed.messages and fmt == "json" and _mappable(data, limit):
        raise _needs_mapping(field)
    if not parsed.messages:
        raise ApiError(422, "unusable_content", f"{field}: no messages could be read.")
    return parsed


def _mappable(data: bytes, limit: int) -> bool:
    """A .json file that isn't a known chat shape but has records with a text field."""
    try:
        s = file_structure(data, max_bytes=limit)
    except NotMappable:
        return False
    return any(f.kind == "text" for f in s.fields)


@router.post(
    "/parse-preview",
    response_model=ParsePreviewResponse,
    responses=error_responses(400, 413, 415, 422),
    tags=["comparisons"],
    summary="Parse one chat export and list its speakers (no message text is returned)",
)
async def parse_preview(
    file: Annotated[UploadFile, File()],
    svc: Svc,
    mapping: Annotated[
        str | None,
        Form(
            max_length=2000,
            description="CSV / JSON / JSON Lines only: a JSON object naming the fields that hold "
            "the account ('speaker') and the message ('text'), and optionally 'timestamp' and "
            "'conversation_id' (dotted paths for nested JSON). Without it such a file answers "
            "422 needs_mapping.",
        ),
    ] = None,
) -> ParsePreviewResponse:
    fm = mapping_form(mapping, "mapping")
    data, fmt = await _read_upload(file, "file", svc, fm)
    parsed = _parse(svc, data, fmt, "file", fm)
    p = preview(parsed, fmt)
    warnings = []
    if parsed.n_bad_timestamps:
        warnings.append(f"{parsed.n_bad_timestamps} timestamp(s) could not be read.")
    texts = eligible_texts(parsed)
    whole = [t for s in p.speakers for t in texts.get(s.speaker, [])]
    file_check, *speaker_checks = _register_checks(
        svc, [whole] + [texts.get(s.speaker, []) for s in p.speakers]
    )
    return ParsePreviewResponse(
        format=fmt,
        parser_version=PARSER_VERSION,
        sha256=sha256_hex(data),
        n_bytes=len(data),
        n_messages=p.n_messages,
        n_unparsed_lines=parsed.n_unparsed_lines,
        excluded_reason_counts=p.excluded_reason_counts,
        speakers=[
            SpeakerSummary(
                speaker=s.speaker,
                n_messages=s.n_messages,
                n_tokens=s.n_tokens,
                first_message_utc=s.first_utc,
                last_message_utc=s.last_utc,
                register_check=check,
                identity_basis=s.identity_basis,
            )
            for s, check in zip(p.speakers, speaker_checks, strict=True)
        ],
        register_check=file_check,
        warnings=warnings,
        mapping=fm,
    )


def _register_checks(svc: Services, sides: list[list[str]]) -> list[RegisterVerdict]:
    """The deployed register gate's verdict per message collection, in order. The gate comes
    from the first loaded profile that has one; with none loaded every verdict is
    `unavailable`, and a collection below the gate's minimum is `unknown` (never guessed)."""
    profile = next(
        (p for p in svc.profiles.values() if hasattr(p.pipeline, "detect_registers")), None
    )

    def empty(n: int, status: Literal["unknown", "unavailable"]) -> RegisterVerdict:
        return RegisterVerdict(
            status=status,
            writing_register=None,
            supported=None,
            reason="too_few_messages" if status == "unknown" else "no_register_gate",
            gate_score=None,
            gate_score_semantics=None,
            n_messages=n,
            min_messages=REGISTER_GATE_MIN_MESSAGES,
            model_profile=None if profile is None else profile.model_profile,
            gate_version=None if profile is None else REGISTER_GATE_VERSION,
        )

    if profile is None:
        return [empty(len(t), "unavailable") for t in sides]
    detect = getattr(profile.pipeline, "detect_registers")  # noqa: B009 (Callable | None field)
    calibrated: set[str] = getattr(profile.pipeline, "calibrated_registers")()  # noqa: B009
    enough = [i for i, t in enumerate(sides) if len(t) >= REGISTER_GATE_MIN_MESSAGES]
    found = dict(zip(enough, detect([sides[i] for i in enough]), strict=True))
    out = []
    for i, t in enumerate(sides):
        if i not in found:
            out.append(empty(len(t), "unknown"))
            continue
        register, score = found[i]
        out.append(
            RegisterVerdict(
                status="detected",
                writing_register=register,
                supported=register in calibrated,
                reason=None,
                gate_score=score,
                gate_score_semantics="uncalibrated_classifier_output",
                n_messages=len(t),
                min_messages=REGISTER_GATE_MIN_MESSAGES,
                model_profile=profile.model_profile,
                gate_version=REGISTER_GATE_VERSION,
            )
        )
    return out


def _pooled_out(p: _Pooled, part: PooledPart) -> PooledAccount:
    return PooledAccount(
        sha256=sha256_hex(p.data),
        n_bytes=len(p.data),
        format=p.fmt,
        speaker=p.item.speaker,
        file_id=p.item.file_id,
        link_basis=p.item.link_basis,
        n_messages_used=part.n_used,
        n_duplicates_removed=part.n_duplicates_removed,
    )


def _status(job: Job) -> JobStatusResponse:
    return JobStatusResponse(
        job_id=job.job_id,
        status=job.status,
        stages_completed=job.stages_completed,
        model_profile=job.model_profile,
        model_version=job.model_version,
        created_at=job.created_at,
        expires_at=job.expires_at,
        warnings=job.warnings,
    )


@router.post(
    "/comparisons",
    status_code=201,
    response_model=JobStatusResponse,
    responses=error_responses(400, 404, 413, 415, 422, 500),
    tags=["comparisons"],
    summary="Compare one speaker from each file (synchronous for now)",
)
async def create_comparison(
    request: Request,
    response: Response,
    svc: Svc,
    sid: Session,
    file_a: Annotated[UploadFile, File()],
    file_b: Annotated[UploadFile, File()],
    speaker_a: Annotated[str, Form(min_length=1, max_length=200)],
    speaker_b: Annotated[str, Form(min_length=1, max_length=200)],
    model_profile: Annotated[str, Form(max_length=100)] = MOCK_PROFILE,
    writing_register: Annotated[
        Literal[
            "sms", "email", "email_technical", "forum", "irc", "essay", "wiki_article", "wiki_talk"
        ]
        | None,
        Form(
            description=(
                "The kind of writing in BOTH files, as stated by the examiner. Selects the "
                "calibration population; the automatic genre check is then reported, not used. "
                "Omit to detect it automatically. 'email_technical' (software-project mailing "
                "lists) is only ever chosen by declaration; profiles without that calibration "
                "answer INCONCLUSIVE."
            )
        ),
    ] = None,
    case_reference: Annotated[
        str | None,
        Form(max_length=200, description="Examiner's case reference, printed on the report."),
    ] = None,
    examiner: Annotated[
        str | None,
        Form(max_length=200, description="Examiner name, printed on the report for signature."),
    ] = None,
    case_id: Annotated[
        str | None,
        Form(
            pattern=CASE_ID_PATTERN,
            description="Saved case this comparison is run from (recorded in its history).",
        ),
    ] = None,
    mapping_a: Annotated[
        str | None,
        Form(max_length=2000, description="Field mapping for file_a (see /v1/parse-preview)."),
    ] = None,
    mapping_b: Annotated[
        str | None,
        Form(max_length=2000, description="Field mapping for file_b (see /v1/parse-preview)."),
    ] = None,
    review_warning_ids: Annotated[
        str | None,
        Form(
            max_length=1000,
            description="JSON array of the automatic pre-compare checks' warning ids (POST "
            "/v1/plan-review) shown for this pair; [] = none fired. Recorded with the comparison.",
        ),
    ] = None,
    review_phrasing: Annotated[
        ReviewPhrasing | None,
        Form(description="How those warnings were worded: deterministic (rules) or assistant."),
    ] = None,
    mapping_source_a: Annotated[
        MappingSource | None,
        Form(description="Where file_a's approved mapping came from (printed on the report)."),
    ] = None,
    mapping_source_b: Annotated[
        MappingSource | None,
        Form(description="Where file_b's approved mapping came from (printed on the report)."),
    ] = None,
    pool_files: Annotated[
        list[UploadFile] | None,
        File(
            description="F6b: files holding the linked accounts named in pool_a / pool_b (a "
            "file may repeat file_a or file_b). Records files that need a mapping can't be "
            "pooled yet."
        ),
    ] = None,
    pool_a: Annotated[
        str | None,
        Form(
            max_length=4000,
            description="F6b, opt-in: JSON array of linked accounts to pool into the KNOWN side "
            "([{file: index into pool_files, speaker, file_id?, link_basis?}]). The examiner "
            "linked them as one person; that is their assumption. Gates run on the pooled "
            "sample.",
        ),
    ] = None,
    pool_b: Annotated[
        str | None,
        Form(
            max_length=4000,
            description="F6b, opt-in: the same for the QUESTIONED side. An account is never "
            "pooled into a side when it is on the other side (422 pool_overlap).",
        ),
    ] = None,
    known_file_id: Annotated[
        str | None,
        Form(
            pattern=CASE_FILE_ID_PATTERN,
            description="With case_id: the case exhibit holding speaker_a. With "
            "questioned_file_id, the comparison (accounts and answer) is kept with the case.",
        ),
    ] = None,
    questioned_file_id: Annotated[
        str | None,
        Form(
            pattern=CASE_FILE_ID_PATTERN,
            description="With case_id: the case exhibit holding speaker_b.",
        ),
    ] = None,
    confirm_declared_register: Annotated[
        str | None,
        Form(
            max_length=40,
            description="T03: the examiner confirms writing_register after the automatic check "
            "challenged it (a report with abstention_reason genre_not_confirmed). Must equal "
            "writing_register (422 genre_not_declared). Recorded with the comparison.",
        ),
    ] = None,
    evidence_review: Annotated[
        str | None,
        Form(
            max_length=1000,
            description="T07: JSON {checks_sha256, reviewed} naming the evidence checks (POST "
            "/v1/evidence-checks) the examiner reviewed for exactly these files and accounts. "
            "It must match the checks of what is sent (409 evidence_review_stale) and cover "
            "every issue that needs review (409 evidence_review_incomplete). Omitted = recorded "
            "as not reviewed.",
        ),
    ] = None,
) -> JobStatusResponse:
    cases = _case_store(request, case_id)
    check_genre_confirmation(confirm_declared_register, writing_register)
    profile = svc.profiles.get(model_profile)
    if profile is None:
        raise ApiError(422, "unknown_model_profile", "model_profile is not available.")
    fm_a, fm_b = mapping_form(mapping_a, "mapping_a"), mapping_form(mapping_b, "mapping_b")
    shown_ids = _review_ids(review_warning_ids)
    phrasing = review_phrasing if shown_ids is not None else None
    reviewed = _evidence_review(evidence_review)
    items_a, items_b = _pool_form(pool_a, "pool_a"), _pool_form(pool_b, "pool_b")
    uploads_pool = pool_files or []
    _check_pool_files(len(uploads_pool), items_a + items_b)
    data_a, fmt_a = await _read_upload(file_a, "file_a", svc, fm_a)
    data_b, fmt_b = await _read_upload(file_b, "file_b", svc, fm_b)
    parsed_a = _parse(svc, data_a, fmt_a, "file_a", fm_a)
    parsed_b = _parse(svc, data_b, fmt_b, "file_b", fm_b)
    _check_speaker(parsed_a, speaker_a, "speaker_a")
    _check_speaker(parsed_b, speaker_b, "speaker_b")
    pool_read = await _read_pool(uploads_pool, svc)
    pooled_a = _pool_side(items_a, pool_read, "pool_a")
    pooled_b = _pool_side(items_b, pool_read, "pool_b")
    sha_a, sha_b = sha256_hex(data_a), sha256_hex(data_b)
    _check_pool_sides(
        [(sha_a, speaker_a)] + [(sha256_hex(p.data), p.item.speaker) for p in pooled_a],
        [(sha_b, speaker_b)] + [(sha256_hex(p.data), p.item.speaker) for p in pooled_b],
        pooled=bool(pooled_a or pooled_b),
    )
    checks = evidence_checks(
        [(parsed_a, speaker_a)] + [(p.parsed, p.item.speaker) for p in pooled_a],
        [(parsed_b, speaker_b)] + [(p.parsed, p.item.speaker) for p in pooled_b],
        svc.settings.quality,
        (
            [(sha_a, fm_a)] + [(sha256_hex(p.data), None) for p in pooled_a],
            [(sha_b, fm_b)] + [(sha256_hex(p.data), None) for p in pooled_b],
        ),
    )
    job = run_comparison(
        svc,
        sid,
        cases,
        profile,
        (
            SideIn(data_a, fmt_a, parsed_a, speaker_a, fm_a, mapping_source_a),
            SideIn(data_b, fmt_b, parsed_b, speaker_b, fm_b, mapping_source_b),
        ),
        (pooled_a, pooled_b),
        RunOptions(
            writing_register=writing_register,
            case_reference=case_reference,
            examiner=examiner,
            case_id=case_id,
            known_file_id=known_file_id,
            questioned_file_id=questioned_file_id,
            shown_ids=shown_ids,
            phrasing=phrasing,
            genre_confirmed=confirm_declared_register,
            evidence=(checks, accept_review(reviewed, checks)),
        ),
    )
    response.headers["Location"] = f"/v1/comparisons/{job.job_id}"
    return _status(job)


@dataclass(frozen=True)
class SideIn:
    """One side's own account: the file's bytes, format, parse and the exact speaker."""

    data: bytes
    fmt: ChatFormat
    parsed: ParseResult
    speaker: str
    mapping: FieldMapping | None = None
    mapping_source: MappingSource | None = None


@dataclass(frozen=True)
class RunOptions:
    writing_register: str | None = None
    case_reference: str | None = None
    examiner: str | None = None
    case_id: str | None = None
    known_file_id: str | None = None
    questioned_file_id: str | None = None
    shown_ids: list[ReviewWarningId] | None = None
    phrasing: ReviewPhrasing | None = None
    spec: ComparisonSpec | None = None
    """T02: the confirmed specification this run scores (None = a direct comparison)."""
    evidence: tuple[EvidenceQuality, EvidenceReview | None] | None = None
    """T07: the evidence checks of the scored sides and the examiner's review of them."""
    genre_confirmed: str | None = None
    """T03: the declared genre the examiner confirmed for this run (equals writing_register)."""


def check_genre_confirmation(confirmed: str | None, declared: str | None) -> None:
    """T03: a genre confirmation names the declared genre exactly, or is refused."""
    if confirmed is not None and confirmed != declared:
        raise ApiError(
            422,
            "genre_not_declared",
            "A genre confirmation must name the declared kind of writing of this comparison.",
        )


def run_comparison(
    svc: Services,
    sid: str,
    cases: CaseStore | None,
    profile: ModelProfile,
    sides: tuple[SideIn, SideIn],
    pooled: tuple[list[_Pooled], list[_Pooled]],
    opts: RunOptions,
) -> Job:
    """Score one known (A) / questioned (B) pair, audit it, keep it in its case and session.
    The only scoring path: direct uploads and confirmed specifications (T02) both end here."""
    a, b = sides
    pooled_a, pooled_b = pooled
    job_id = str(uuid.uuid4())
    # A speaker whose messages are all excluded still gets a report: the quality gate
    # marks it insufficient and the result is INCONCLUSIVE.
    # Pooled sides (F6b) go through the same selection, windows and quality gate, so every
    # gate and the calibration band see the pooled sizes.
    corpus_a, quality_a, parts_a = prepare_pooled_side(
        [(a.parsed, a.speaker)] + [(p.parsed, p.item.speaker) for p in pooled_a],
        corpus_id=f"{job_id}-A",
        author_slot="A",
        quality_config=svc.settings.quality,
    )
    corpus_b, quality_b, parts_b = prepare_pooled_side(
        [(b.parsed, b.speaker)] + [(p.parsed, p.item.speaker) for p in pooled_b],
        corpus_id=f"{job_id}-B",
        author_slot="B",
        quality_config=svc.settings.quality,
    )

    try:
        report = compare(
            profile,
            corpus_a,
            quality_a,
            corpus_b,
            quality_b,
            declared_register=opts.writing_register,
            genre_confirmed=opts.genre_confirmed is not None,
            conversation=facts_for(
                [(a.parsed, a.speaker, a.data)]
                + [(p.parsed, p.item.speaker, p.data) for p in pooled_a],
                [(b.parsed, b.speaker, b.data)]
                + [(p.parsed, p.item.speaker, p.data) for p in pooled_b],
            ),
        )
    except Exception as e:
        log.error("scoring failed job=%s type=%s", SafeStr(job_id), SafeStr(type(e).__name__))
        raise ApiError(500, "internal_error", "Scoring failed.") from None

    pooled_out_a = [_pooled_out(p, x) for p, x in zip(pooled_a, parts_a, strict=True)]
    pooled_out_b = [_pooled_out(p, x) for p, x in zip(pooled_b, parts_b, strict=True)]
    report = _with_pool_notes(report, pooled_out_a, pooled_out_b)
    if opts.evidence is not None:  # T03: the T07 checks of the scored sides, as eligibility
        checks, review = opts.evidence
        report = ComparisonReport.model_validate(
            apply_evidence(
                report.model_dump(),
                [i.model_dump() for i in checks.issues],
                None if review is None else set(review.reviewed),
            )
        )

    now = svc.store.now()
    job = Job(
        job_id=job_id,
        owner=sid,
        status="INCONCLUSIVE" if report.decision == "INCONCLUSIVE" else "COMPLETED",
        stages_completed=_stages(report),
        model_profile=profile.model_profile,
        model_version=profile.model_version,
        created_at=now,
        expires_at=svc.store.job_expiry(),
        warnings=["Mock model profile: not a trained or calibrated model."]
        if profile.is_mock
        else [],
        report=report,
    )
    report_sha = sha256_hex(canonical(report.model_dump(mode="json")))
    spec = opts.spec
    evidence = Evidence(
        file_a=_evidence_file(
            (a.data, a.fmt, a.speaker), corpus_a, (a.mapping, a.mapping_source), pooled_out_a
        ),
        file_b=_evidence_file(
            (b.data, b.fmt, b.speaker), corpus_b, (b.mapping, b.mapping_source), pooled_out_b
        ),
        declared_register=opts.writing_register,
        review_warning_ids=opts.shown_ids,
        review_phrasing=opts.phrasing if opts.shown_ids is not None else None,
        spec_id=None if spec is None else spec.spec_id,
        spec_sha256=None if spec is None else spec.spec_sha256,
        screening_id=None
        if spec is None or spec.screening is None
        else spec.screening.screening_id,
        genre_confirmed=opts.genre_confirmed,
        evidence_quality=opts.evidence[0] if opts.evidence else None,
        evidence_review=opts.evidence[1] if opts.evidence else None,
    )
    try:
        entry = svc.audit.append(
            "comparison_created",
            job_id=job_id,
            **_audit_fields(evidence, report, report_sha, profile, svc.code_version)
            | {"case_reference": opts.case_reference, "examiner": opts.examiner},
        )
        if opts.case_id is not None and cases is not None:
            _record_in_case(
                cases,
                opts.case_id,
                job,
                entry["entry_sha256"],
                evidence,
                (opts.known_file_id, opts.questioned_file_id, pooled_a),
            )
    except OSError as e:
        # No unaudited results: if the trail cannot be written, the comparison fails.
        log.error("audit write failed job=%s type=%s", SafeStr(job_id), SafeStr(type(e).__name__))
        raise ApiError(500, "internal_error", "Could not record the audit trail.") from None
    manifest = build_manifest(
        RunFacts(
            job_id=job_id,
            analysed_at=now,
            report=report,
            evidence=evidence,
            profile=profile,
            spec=spec,
            file_ids=(opts.known_file_id, opts.questioned_file_id),
            quality=svc.settings.quality,
            build=local_build(svc.code_version, API_VERSION),
            report_sha256=report_sha,
            audit_entry_sha256=entry["entry_sha256"],
            audit_persistent=svc.audit.persistent,
        )
    )
    job = replace(
        job,
        evidence=evidence,
        case_reference=opts.case_reference,
        examiner=opts.examiner,
        report_sha256=report_sha,
        audit_entry_sha256=entry["entry_sha256"],
        manifest=manifest,
    )
    svc.store.add_job(job)
    log.info(
        "comparison created job=%s decision=%s n_a=%d n_b=%d",
        SafeStr(job_id),
        SafeStr(report.decision),
        len(corpus_a.messages),
        len(corpus_b.messages),
    )
    return job


def _case_store(request: Request, case_id: str | None) -> CaseStore:
    """The saved-case store; 404 when a given case doesn't exist."""
    cases: CaseStore = request.app.state.cases
    if case_id is not None and cases.get(case_id) is None:
        raise not_found()
    return cases


def _check_speaker(parsed: ParseResult, speaker: str, field: str) -> None:
    if not has_speaker(parsed, speaker):
        # Exact name match only. Do not echo the requested name back.
        raise ApiError(422, "speaker_not_found", f"{field} has no messages in its file.")


def _stages(report: ComparisonReport) -> list[Stage]:
    scored: list[Stage] = ["SCORED"] if report.components else []
    return ["VALIDATED", "PREPROCESSED", *scored, "REPORTED"]


def _with_pool_notes(
    report: ComparisonReport, known: list[PooledAccount], questioned: list[PooledAccount]
) -> ComparisonReport:
    """F6b: a pooled side is outside the calibrated conditions; the report's limitations say so."""
    notes = [
        _pool_note(side, out, report.calibration_population)
        for side, out in (("known", known), ("questioned", questioned))
        if out
    ]
    if not notes:
        return report
    return report.model_copy(update={"limitations": [*report.limitations, *notes]})


def _check_pool_files(n_files: int, items: list[PooledAccountIn]) -> None:
    if n_files > 2 * MAX_POOLED:
        raise ApiError(422, "invalid_pool", f"At most {2 * MAX_POOLED} pool_files.")
    if n_files and {it.file for it in items} != set(range(n_files)):
        raise ApiError(422, "invalid_pool", "Every pool file must hold a pooled account.")


async def _read_pool(
    uploads: list[UploadFile], svc: Services
) -> list[tuple[bytes, ChatFormat, ParseResult]]:
    out: list[tuple[bytes, ChatFormat, ParseResult]] = []
    for i, up in enumerate(uploads):
        field = f"pool_files[{i}]"
        data, fmt = await _read_upload(up, field, svc)
        out.append((data, fmt, _parse(svc, data, fmt, field)))
    return out


def _evidence_file(
    upload: tuple[bytes, ChatFormat, str],
    corpus: Corpus,
    mapping: tuple[FieldMapping | None, MappingSource | None],
    pooled: list[PooledAccount],
) -> EvidenceFile:
    data, fmt, speaker = upload
    fm, source = mapping
    return EvidenceFile(
        sha256=sha256_hex(data),
        n_bytes=len(data),
        format=fmt,
        speaker=speaker,
        n_messages_used=len(corpus.messages),
        mapping=fm,
        mapping_source=None if fm is None else source,
        pooled_with=pooled,
    )


def _audit_fields(
    ev: Evidence,
    report: ComparisonReport,
    report_sha: str,
    profile: ModelProfile,
    code_version: str,
) -> dict[str, Any]:
    """The comparison_created entry: hashes, counts, ids and codes only. Account names are
    hashed; mapped files give field paths, never values. A pooled side (F6b) is the examiner's
    assumption, recorded as such."""
    sides = (("a", ev.file_a), ("b", ev.file_b))
    out: dict[str, Any] = {
        "declared_register": ev.declared_register,
        "model_profile": profile.model_profile,
        "model_version": profile.model_version,
        "code_version": code_version,
        "decision": report.decision,
        "abstention_reason": report.abstention_reason,
        "log10_likelihood_ratio": report.log10_likelihood_ratio,
        "report_sha256": report_sha,
    }
    for side, f in sides:
        out |= {
            f"file_{side}_sha256": f.sha256,
            f"file_{side}_bytes": f.n_bytes,
            f"speaker_{side}_sha256": sha256_hex(f.speaker),
            f"n_messages_{side}": f.n_messages_used,
        }
        if f.mapping is not None:
            out[f"mapping_{side}"] = _mapping_dict(f.mapping)
        if f.mapping_source is not None:
            out[f"mapping_source_{side}"] = f.mapping_source
        if f.pooled_with:
            out[f"pooled_{side}"] = [
                {
                    "file_sha256": p.sha256,
                    "account_sha256": sha256_hex(p.speaker),
                    "file_id": p.file_id,
                    "link_basis": p.link_basis,
                    "n_messages": p.n_messages_used,
                    "n_duplicates_removed": p.n_duplicates_removed,
                }
                for p in f.pooled_with
            ]
    if ev.review_warning_ids is not None:
        out |= {"review_warning_ids": ev.review_warning_ids, "review_phrasing": ev.review_phrasing}
    if ev.file_a.pooled_with or ev.file_b.pooled_with:
        out["pool_link_source"] = "examiner_assumption"
    if ev.genre_confirmed is not None:
        out["genre_confirmed"] = ev.genre_confirmed
    if ev.evidence_quality is not None:
        r = ev.evidence_review
        out["evidence_checks"] = {
            "checks_sha256": ev.evidence_quality.checks_sha256,
            "issues": [i.code for i in ev.evidence_quality.issues],
            "reviewed": None if r is None else r.reviewed,
            "review_via": None if r is None else r.via,
        }
    if ev.spec_id is not None:
        out |= {
            "spec_id": ev.spec_id,
            "spec_sha256": ev.spec_sha256,
            "screening_id": ev.screening_id,
        }
    return out


def _record_in_case(
    cases: CaseStore,
    case_id: str,
    job: Job,
    entry_sha: str,
    ev: Evidence,
    sides: tuple[str | None, str | None, list[_Pooled]],
) -> None:
    """The comparison in its case's history (ids and codes only) and, when both exhibits are
    known, in the case's list of comparisons (with the account names, kept with the case)."""
    report = job.report
    pooled = {
        k: [{"file_id": p.file_id, "link_basis": p.link_basis} for p in f.pooled_with]
        for k, f in (("pooled_known", ev.file_a), ("pooled_questioned", ev.file_b))
        if f.pooled_with
    }
    shown = ev.review_warning_ids
    cases.record(
        case_id,
        "comparison_started",
        job_id=job.job_id,
        comparison_entry_sha256=entry_sha,
        decision=report.decision,
        **(
            {"warning_ids": shown, "review_phrasing": ev.review_phrasing}
            if shown is not None
            else {}
        ),
        **pooled,
        **({"spec_id": ev.spec_id} if ev.spec_id is not None else {}),
        **({"genre_confirmed": ev.genre_confirmed} if ev.genre_confirmed is not None else {}),
    )
    known_file_id, questioned_file_id, pooled_a = sides
    if not (known_file_id and questioned_file_id):
        return
    known = [{"file_id": known_file_id, "account": ev.file_a.speaker}]
    known += [
        {"file_id": p.item.file_id, "account": p.item.speaker} for p in pooled_a if p.item.file_id
    ]
    cases.add_comparison(
        case_id,
        {
            "job_id": job.job_id,
            "time": job.created_at.isoformat(),
            "questioned": {"file_id": questioned_file_id, "account": ev.file_b.speaker},
            "known": known,
            "decision": report.decision,
            "log10_likelihood_ratio": report.log10_likelihood_ratio,
            **({"spec_id": ev.spec_id} if ev.spec_id is not None else {}),
            "review": _review_facts(report, ev, known_file_id, questioned_file_id),
        },
    )


def _review_facts(
    report: ComparisonReport, ev: Evidence, known_file_id: str, questioned_file_id: str
) -> dict[str, Any]:
    """ER02: what the objection review reads of a comparison (codes and hashes only): the
    exhibits' bytes it ran on, its abstention reason and each condition that was not
    validated, with what that condition withholds."""
    shas = {known_file_id: ev.file_a.sha256, questioned_file_id: ev.file_b.sha256}
    shas |= {p.file_id: p.sha256 for p in ev.file_a.pooled_with if p.file_id}
    conds = report.eligibility.conditions if report.eligibility else []
    return {
        "exhibit_sha256": shas,
        "abstention_reason": report.abstention_reason,
        "conditions": [
            {"condition": c.condition, "state": c.state, "reason": c.reason,
             "withholds": list(c.withholds)}
            for c in conds
            if c.state != "validated"
        ],
    }  # fmt: skip


_NOT_FOUND = error_responses(400, 404)


@router.get(
    "/comparisons/{job_id}",
    response_model=JobStatusResponse,
    responses=_NOT_FOUND,
    tags=["comparisons"],
)
def get_comparison(job_id: str, svc: Svc, sid: Session) -> JobStatusResponse:
    job = svc.store.get_job(job_id, sid)
    if job is None:
        raise not_found()
    return _status(job)


@router.get(
    "/comparisons/{job_id}/report",
    response_model=ReportResponse,
    responses=_NOT_FOUND,
    tags=["comparisons"],
)
def get_report(job_id: str, svc: Svc, sid: Session) -> ReportResponse:
    job = svc.store.get_job(job_id, sid)
    if job is None:
        raise not_found()
    return ReportResponse(
        job_id=job.job_id,
        status=job.status,
        generated_at=job.created_at,
        deletion_deadline=job.expires_at,
        report=job.report,
        evidence=job.evidence,
        case_reference=job.case_reference,
        examiner=job.examiner,
        report_sha256=job.report_sha256,
        audit_entry_sha256=job.audit_entry_sha256,
        code_version=svc.code_version,
    )


@router.get(
    "/comparisons/{job_id}/report/document",
    response_class=HTMLResponse,
    responses=_NOT_FOUND,
    tags=["comparisons"],
    summary="Printable report for the examiner's signature (save as PDF from the browser)",
)
def get_report_document(job_id: str, svc: Svc, sid: Session) -> HTMLResponse:
    job = svc.store.get_job(job_id, sid)
    if job is None:
        raise not_found()
    entry = svc.audit.append("report_exported", job_id=job.job_id, report_sha256=job.report_sha256)
    html = render_document(
        job,
        code_version=svc.code_version,
        exported_at=entry["time"],
        audit_persistent=svc.audit.persistent,
    )
    return HTMLResponse(html, headers={"Cache-Control": "no-store"})


@router.delete(
    "/comparisons/{job_id}",
    status_code=204,
    responses=_NOT_FOUND,
    tags=["comparisons"],
)
def delete_comparison(job_id: str, svc: Svc, sid: Session) -> None:
    if not svc.store.delete_job(job_id, sid):
        raise not_found()
    svc.audit.append("comparison_deleted", job_id=job_id)
    log.info("comparison deleted job=%s", SafeStr(job_id))
