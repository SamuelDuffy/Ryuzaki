"""Account preview (F6): a few of one account's messages, so the examiner can check they picked
the right person.

This route (and /v1/removed-sample) returns uploaded message text. The text goes to the
caller's browser and nowhere else: it is not logged, not stored (the file is read from the
request and dropped), never written to the audit trail or a saved case, and the response says
`Cache-Control: no-store`. When the file belongs to a saved case (`case_id` + `file_id`), the
viewing itself is recorded as `content_viewed` before the text is returned: the exhibit, the
upload's hash, the account's hash and how many messages were shown.

Messages are the account's usable messages as the comparison reads them (core `classify`),
first N and last N in file order, each cut to a fixed length.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, File, Form, Response, UploadFile
from textstyle_core.ingest import ParseResult
from textstyle_core.normalize import classify

from .cases import Store
from .errors import ApiError, error_responses
from .routes import Svc, _parse, _read_upload, mapping_form
from .transport import (
    ACCOUNT_SAMPLE_MAX,
    ACCOUNT_SAMPLE_MAX_CHARS,
    CASE_FILE_ID_PATTERN,
    CASE_ID_PATTERN,
    READER_MAX_CHARS,
    READER_PAGE_MAX,
    READER_QUERY_MAX,
    AccountMessagesResponse,
    AccountSampleResponse,
    ReaderMessage,
    SampleMessage,
)

account_sample_router = APIRouter(prefix="/v1", tags=["comparisons"])

_CASE_ID = Annotated[
    str | None,
    Form(
        pattern=CASE_ID_PATTERN,
        description="Saved case the file belongs to: the viewing is then recorded in the "
        "case history (file, hashed account, how many shown; never the text).",
    ),
]
_FILE_ID = Annotated[
    str | None,
    Form(pattern=CASE_FILE_ID_PATTERN, description="The file's exhibit id in that case."),
]
_MAPPING = Annotated[
    str | None, Form(max_length=2000, description="Field mapping (see /v1/parse-preview).")
]


def _usable(parsed: ParseResult, speaker: str, max_chars: int) -> list[SampleMessage]:
    """The account's usable messages as the comparison reads them (core `classify`), in file
    order, each cut to `max_chars`. 422 when the account has no messages at all."""
    usable: list[SampleMessage] = []
    found = False
    for raw in parsed.messages:
        if raw.speaker != speaker:
            continue
        found = True
        result = classify(raw.text, raw.speaker)
        if result.reason is not None:
            continue
        usable.append(
            SampleMessage(
                position=len(usable) + 1,
                timestamp_utc=raw.timestamp_utc,
                text=result.text[:max_chars],
                truncated=len(result.text) > max_chars,
            )
        )
    if not found:
        # Exact name match only. Do not echo the requested name back.
        raise ApiError(422, "speaker_not_found", "speaker has no messages in this file.")
    return usable


@account_sample_router.post(
    "/account-sample",
    response_model=AccountSampleResponse,
    responses=error_responses(400, 404, 413, 415, 422, 500),
    summary="A few of one account's messages, for the examiner's eyes only (never kept)",
)
async def account_sample(
    response: Response,
    svc: Svc,
    store: Store,
    file: Annotated[UploadFile, File()],
    speaker: Annotated[str, Form(min_length=1, max_length=200)],
    n: Annotated[int, Form(ge=1, le=ACCOUNT_SAMPLE_MAX)] = 5,
    mapping: _MAPPING = None,
    case_id: _CASE_ID = None,
    file_id: _FILE_ID = None,
) -> AccountSampleResponse:
    response.headers["Cache-Control"] = "no-store"
    store.check_view(case_id, file_id)
    fm = mapping_form(mapping, "mapping")
    data, fmt = await _read_upload(file, "file", svc, fm)
    usable = _usable(_parse(svc, data, fmt, "file", fm), speaker, ACCOUNT_SAMPLE_MAX_CHARS)
    first = usable[:n]
    last = usable[max(n, len(usable) - n) :]
    if case_id is not None and file_id is not None:
        # Recorded before the text is returned: no unrecorded viewing of a case file.
        store.record_view(
            case_id, file_id, data, "account_messages", len(first) + len(last), account=speaker
        )
    return AccountSampleResponse(n_messages=len(usable), first=first, last=last)


def _reader_messages(parsed: ParseResult) -> list[ReaderMessage]:
    """Every usable message in the file, in file order, numbered in the file and per speaker."""
    out: list[ReaderMessage] = []
    per_speaker: dict[str, int] = {}
    for raw in parsed.messages:
        result = classify(raw.text, raw.speaker)
        if result.reason is not None:
            continue
        per_speaker[raw.speaker] = per_speaker.get(raw.speaker, 0) + 1
        out.append(
            ReaderMessage(
                index=len(out) + 1,
                speaker=raw.speaker,
                account_position=per_speaker[raw.speaker],
                timestamp_utc=raw.timestamp_utc,
                text=result.text[:READER_MAX_CHARS],
                truncated=len(result.text) > READER_MAX_CHARS,
            )
        )
    return out


@account_sample_router.post(
    "/account-messages",
    response_model=AccountMessagesResponse,
    responses=error_responses(400, 404, 413, 415, 422, 500),
    summary="Messages for the reader, a page at a time: one account or the whole file (never kept)",
)
async def account_messages(
    response: Response,
    svc: Svc,
    store: Store,
    file: Annotated[UploadFile, File()],
    speaker: Annotated[
        str | None,
        Form(min_length=1, max_length=200, description="One account; omit for the whole file."),
    ] = None,
    offset: Annotated[int, Form(ge=0, le=10_000_000)] = 0,
    limit: Annotated[int, Form(ge=1, le=READER_PAGE_MAX)] = 50,
    start_at: Annotated[
        int | None,
        Form(
            ge=1,
            le=10_000_000,
            description="Start at the first matching message whose `index` is at least this "
            "(instead of `offset`): keeps the reader's place when it switches view.",
        ),
    ] = None,
    query: Annotated[
        str | None,
        Form(
            max_length=READER_QUERY_MAX,
            description="Only messages containing this text (case-insensitive). Never logged.",
        ),
    ] = None,
    mapping: _MAPPING = None,
    case_id: _CASE_ID = None,
    file_id: _FILE_ID = None,
) -> AccountMessagesResponse:
    """The same text guarantees as /v1/account-sample: shown to the caller only, never logged
    or kept, and a saved case's file is recorded as viewed before any text is returned."""
    response.headers["Cache-Control"] = "no-store"
    store.check_view(case_id, file_id)
    fm = mapping_form(mapping, "mapping")
    data, fmt = await _read_upload(file, "file", svc, fm)
    parsed = _parse(svc, data, fmt, "file", fm)
    if speaker is not None and not any(m.speaker == speaker for m in parsed.messages):
        # Exact name match only. Do not echo the requested name back.
        raise ApiError(422, "speaker_not_found", "speaker has no messages in this file.")
    in_view = [m for m in _reader_messages(parsed) if speaker is None or m.speaker == speaker]
    needle = (query or "").strip().casefold()
    matching = [m for m in in_view if needle in m.text.casefold()] if needle else in_view
    if start_at is not None:
        offset = next((i for i, m in enumerate(matching) if m.index >= start_at), len(matching))
    page = matching[offset : offset + limit]
    if case_id is not None and file_id is not None and page:
        kind = "chat_messages" if speaker is None else "account_messages"
        store.record_view(case_id, file_id, data, kind, len(page), account=speaker)
    return AccountMessagesResponse(
        n_messages=len(in_view), n_matching=len(matching), offset=offset, messages=page
    )
