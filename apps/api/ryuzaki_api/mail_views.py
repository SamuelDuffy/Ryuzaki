"""Mail and containers (FF08): mailbox records, MIME part ancestry, bounded archive listings,
attachment bytes by pointer and the safe HTML view.

- `GET /v1/cases/{case_id}/mail/containers?file_id*`: the scoped exhibits that are mailboxes or
  containers (mbox, eml, ZIP, PST/OST and detected but unopened archives), each with its
  support status and, when not read, the reason. Profiles come from content, never names.
- `GET /v1/cases/{case_id}/mail/exhibits/{file_id}`: one exhibit's records, parts (with byte
  spans), archive listings, repeated content and the limits applied. Metadata only: no body
  text and no subject.
- `POST /v1/cases/{case_id}/mail/html {pointer, file_sha256}`: one record's HTML body, rewritten
  for safe display (`ingest.mail_html`). Recorded as viewed before it is returned.
- `POST /v1/cases/{case_id}/mail/bytes {pointer, file_sha256}`: the decoded bytes of one part or
  archive member, as a download. Recorded before the bytes are returned.

Both reads name the exhibit's SHA-256, so a pointer never resolves against other bytes (409
`revision_incompatible`). Nothing is written to the case: bytes are decoded from the exhibit on
each request, so the exhibit stays the one original copy.
"""

from __future__ import annotations

import re
from typing import Annotated, Any

from fastapi import Query, Response
from pydantic import Field
from ryuzaki_core.ingest.archive_inspect import Budget, inspect_zip
from ryuzaki_core.ingest.mail_containers import (
    PointerError,
    html_view,
    is_mbox,
    pointer_bytes,
    profile_of,
    read_records,
    repeats,
    unopened_reason,
)
from ryuzaki_core.schemas.evidence import SHA256_PATTERN, MessageRef
from ryuzaki_core.schemas.mail import (
    ContainerProfile,
    HtmlReport,
    MailContainer,
    MailExhibit,
    MailLimits,
    MailPointer,
)

from .audit import sha256_hex
from .cases import (
    CaseIdPath,
    CaseStore,
    FileIdPath,
    Store,
    _audit_failed,
    _get,
    artifact_entries,
    cases_router,
)
from .errors import ApiError, error_responses
from .evidence_events import snapshot_source
from .transport import _In, _Out

LIMITS = MailLimits()


class MailContainersResponse(_Out):
    containers: list[MailContainer]
    limits: MailLimits


class MailReadRequest(_In):
    pointer: MailPointer
    file_sha256: str = Field(pattern=SHA256_PATTERN)


class MailHtmlResponse(_Out):
    pointer: MailPointer
    html: str
    """A complete document for a sandboxed frame; its own CSP blocks every network load."""
    report: HtmlReport


def _container(case: dict[str, Any], store: CaseStore, file_id: str) -> tuple[MailContainer, bytes]:
    """The exhibit as a mail container (404 `not_a_container` when it is not one)."""
    msg = next((f for f in case["files"] if f["file_id"] == file_id), None)
    art = next((a for a in artifact_entries(case) if a["file_id"] == file_id), None)
    if msg is None and art is None:
        raise ApiError(404, "not_found", "No exhibit has that label.")
    try:
        data = store.file_bytes(case["case_id"], file_id)
    except OSError:
        data = None
    if data is None:
        raise ApiError(409, "source_unavailable", "The exhibit can't be read now.")
    if msg is not None:
        if msg["preview"].get("format") != "email" or msg.get("mapping") is not None:
            raise ApiError(404, "not_a_container", "The exhibit is not a mailbox or container.")
        profile: ContainerProfile = "mbox" if is_mbox(data) else "eml"
        variant = None
        entry = msg
    else:
        found = profile_of(data)
        if found is None:
            raise ApiError(404, "not_a_container", "The exhibit is not a mailbox or container.")
        profile, variant = found
        entry = art
    reason = unopened_reason(profile)
    return (
        MailContainer(
            file_id=file_id,
            filename=str(entry.get("filename", ""))[-255:],
            exhibit_kind="message" if msg is not None else "artifact",
            profile=profile,
            support="unsupported" if reason else "read",
            reason=reason,
            variant=variant,
            sha256=sha256_hex(data),
            n_bytes=len(data),
        ),
        data,
    )


@cases_router.get(
    "/{case_id}/mail/containers",
    response_model=MailContainersResponse,
    responses=error_responses(400, 404),
    summary="Mailbox and container exhibits in the scope, with support status (metadata only)",
)
def mail_containers(
    case_id: CaseIdPath,
    response: Response,
    store: Store,
    file_id: Annotated[
        list[str] | None, Query(description="Exhibits to include (repeat); omit for all.")
    ] = None,
) -> MailContainersResponse:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    ids = [f["file_id"] for f in case["files"]] + [a["file_id"] for a in artifact_entries(case)]
    out = []
    for fid in ids:
        if file_id and fid not in file_id:
            continue
        try:
            out.append(_container(case, store, fid)[0])
        except ApiError:
            continue
    out.sort(key=lambda c: int(c.file_id[1:]))
    return MailContainersResponse(containers=out, limits=LIMITS)


@cases_router.get(
    "/{case_id}/mail/exhibits/{file_id}",
    response_model=MailExhibit,
    responses=error_responses(400, 404, 409),
    summary="One mailbox or container: records, MIME parts with byte spans, archive listings "
    "and repeated content (metadata only)",
)
def mail_exhibit(
    case_id: CaseIdPath, file_id: FileIdPath, response: Response, store: Store
) -> MailExhibit:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    container, data = _container(case, store, file_id)
    budget = Budget(LIMITS)
    records = []
    not_listed = 0
    archive = None
    if container.profile in ("mbox", "eml"):
        imported = container.exhibit_kind == "message"
        reads, not_listed = read_records(data, file_id, LIMITS, budget, imported=imported)
        src = None
        if imported:
            f = next(x for x in case["files"] if x["file_id"] == file_id)
            src = snapshot_source(f)
        for r in reads:
            row = None
            if src is not None and r.row_index is not None:
                row = MessageRef(
                    case_id=case_id,
                    file_id=file_id,
                    file_sha256=src.file_sha256,
                    parse_revision=src.parse_revision,
                    row_index=r.row_index,
                )
            records.append(r.record.model_copy(update={"row": row}))
    elif container.profile == "zip":
        archive = inspect_zip(data, budget)
    return MailExhibit(
        container=container,
        records=records,
        n_records_not_listed=not_listed,
        archive=archive,
        repeats=repeats(file_id, records, archive),
        limits=LIMITS,
    )


_STATUS = {"ref_not_found": 404, "pointer_invalid": 422, "no_html_body": 422}


def _checked(store: CaseStore, case_id: str, body: MailReadRequest) -> tuple[MailContainer, bytes]:
    case = _get(store, case_id)
    container, data = _container(case, store, body.pointer.file_id)
    if container.sha256 != body.file_sha256:
        raise ApiError(
            409, "revision_incompatible", "The pointer names other bytes of this exhibit."
        )
    if container.support != "read":
        raise ApiError(422, "container_unsupported", container.reason or "Not read.")
    return container, data


def _record(store: CaseStore, case_id: str, kind: str, data: bytes, ptr: MailPointer) -> None:
    """Recorded before anything is returned: no unrecorded viewing (500 and nothing returned)."""
    try:
        store.record(
            case_id,
            "content_viewed",
            kind=kind,
            file_id=ptr.file_id,
            file_sha256=sha256_hex(data),
            n_shown=1,
            pointer=ptr.model_dump(mode="json"),
        )
    except OSError:
        raise _audit_failed() from None


def _pointer_error(e: PointerError) -> ApiError:
    return ApiError(_STATUS.get(e.code, 422), e.code, e.message)


@cases_router.post(
    "/{case_id}/mail/html",
    response_model=MailHtmlResponse,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="One record's HTML body rewritten for safe display (recorded as viewed first)",
)
def mail_html(
    case_id: CaseIdPath, body: MailReadRequest, response: Response, store: Store
) -> MailHtmlResponse:
    response.headers["Cache-Control"] = "no-store"
    _, data = _checked(store, case_id, body)
    ptr = body.pointer
    if ptr.item is None or ptr.members:
        raise ApiError(422, "pointer_invalid", "The HTML view names one mailbox record.")
    try:
        html, report = html_view(data, ptr.item, LIMITS)
    except PointerError as e:
        raise _pointer_error(e) from None
    _record(store, case_id, "mail_html", data, ptr)
    return MailHtmlResponse(pointer=ptr, html=html, report=report)


_SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")


@cases_router.post(
    "/{case_id}/mail/bytes",
    response_class=Response,
    responses={
        200: {"content": {"application/octet-stream": {}}, "description": "The decoded bytes."},
        **error_responses(400, 404, 409, 422, 500),
    },
    summary="The decoded bytes of one attachment, inline part or archive member, by pointer "
    "(recorded as viewed first)",
)
def mail_bytes(case_id: CaseIdPath, body: MailReadRequest, store: Store) -> Response:
    _, data = _checked(store, case_id, body)
    try:
        out, name = pointer_bytes(data, body.pointer, LIMITS)
    except PointerError as e:
        raise _pointer_error(e) from None
    _record(store, case_id, "mail_bytes", data, body.pointer)
    safe = (_SAFE_NAME.sub("_", name or "")[-120:].strip("._")) or "part.bin"
    return Response(
        content=out,
        media_type="application/octet-stream",
        headers={
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "sandbox",
            "Content-Disposition": f'attachment; filename="{safe}"',
            "X-Content-SHA256": sha256_hex(out),
        },
    )
