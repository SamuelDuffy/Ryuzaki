"""Account preview (F6): a few of one account's messages, so the examiner can check they picked
the right person.

This is the only route that returns uploaded message text. The text goes to the caller's
browser and nowhere else: it is not logged, not stored (the file is read from the request and
dropped), not written to the audit trail or a saved case, and the response says
`Cache-Control: no-store`. Messages are the account's usable messages as the comparison reads
them (core `classify`), first N and last N in file order, each cut to a fixed length.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, File, Form, Response, UploadFile
from textstyle_core.normalize import classify

from .errors import ApiError, error_responses
from .routes import Svc, _parse, _read_upload, mapping_form
from .transport import (
    ACCOUNT_SAMPLE_MAX,
    ACCOUNT_SAMPLE_MAX_CHARS,
    AccountSampleResponse,
    SampleMessage,
)

account_sample_router = APIRouter(prefix="/v1", tags=["comparisons"])


@account_sample_router.post(
    "/account-sample",
    response_model=AccountSampleResponse,
    responses=error_responses(400, 413, 415, 422),
    summary="A few of one account's messages, for the examiner's eyes only (never kept)",
)
async def account_sample(
    response: Response,
    svc: Svc,
    file: Annotated[UploadFile, File()],
    speaker: Annotated[str, Form(min_length=1, max_length=200)],
    n: Annotated[int, Form(ge=1, le=ACCOUNT_SAMPLE_MAX)] = 5,
    mapping: Annotated[
        str | None, Form(max_length=2000, description="Field mapping (see /v1/parse-preview).")
    ] = None,
) -> AccountSampleResponse:
    response.headers["Cache-Control"] = "no-store"
    fm = mapping_form(mapping, "mapping")
    data, fmt = await _read_upload(file, "file", svc, fm)
    parsed = _parse(svc, data, fmt, "file", fm)
    usable: list[SampleMessage] = []
    found = False
    for raw in parsed.messages:
        if raw.speaker != speaker:
            continue
        found = True
        result = classify(raw.text, raw.speaker)
        if result.reason is not None:
            continue
        text = result.text
        usable.append(
            SampleMessage(
                position=len(usable) + 1,
                timestamp_utc=raw.timestamp_utc,
                text=text[:ACCOUNT_SAMPLE_MAX_CHARS],
                truncated=len(text) > ACCOUNT_SAMPLE_MAX_CHARS,
            )
        )
    if not found:
        # Exact name match only. Do not echo the requested name back.
        raise ApiError(422, "speaker_not_found", "speaker has no messages in this file.")
    first = usable[:n]
    last = usable[max(n, len(usable) - n) :]
    return AccountSampleResponse(n_messages=len(usable), first=first, last=last)
