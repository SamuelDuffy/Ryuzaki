"""Document reader routes (FF04): structure, the original text layer, page images, page OCR and
the original file.

- `GET /v1/cases/{id}/documents/{file_id}/structure`: every unit (page, slide, paragraph, cell)
  of a document exhibit with its ref, processing status and issue codes, the part failures,
  and each page's OCR derivative state. Metadata only: no text, so nothing is recorded.
- `POST /v1/cases/{id}/documents/view {ref}`: one unit's ORIGINAL text layer (positioned lines
  for a page or slide, a paragraph, a cell's value as written with its formula). Recorded as
  viewed (`content_viewed`, kind `document_text`) before it is returned.
- `POST /v1/cases/{id}/documents/ocr {ref}`: a page's OCR derivative words and polygons (the
  latest one not revoked, with its status and provenance): a derivative, never the original.
  Recorded as viewed (kind `document_ocr`).
- `POST /v1/cases/{id}/documents/page-image {ref}`: the primary image a PDF page draws, as
  stored (JPEG) or wrapped losslessly as PNG: the pixel grid page OCR polygons lie on.
  Recorded as viewed (kind `document_page_image`), sent `no-store`, `nosniff`, `CSP: sandbox`.
- `POST /v1/cases/{id}/documents/original {ref}`: the exhibit's original bytes, unchanged, as
  an attachment (the examiner's own viewer renders it). Recorded as viewed (kind
  `document_original`).

Every ref goes through `case_manifest.resolve_ref`. The document is read again from the
hash-checked kept bytes on every content request. Nothing here logs or echoes text, a file
name or a font name: errors use fixed codes.
"""

from __future__ import annotations

from collections import Counter
from typing import Annotated, Any

from fastapi import Path as PathParam
from fastapi import Response
from ryuzaki_core.documents import (
    ISSUE_TEXT,
    DocumentError,
    DocumentRead,
    Unit,
    page_image_bytes,
    read_document,
)
from ryuzaki_core.schemas.artifacts import ArtifactRef, PageLocator, RecordLocator, WholeLocator

from . import derivatives
from .artifacts_routes import _kept_bytes, _record_artifact_view
from .audit import sha256_hex
from .case_manifest import ExhibitRead, resolve_ref, unit_native_id
from .cases import CaseIdPath, CaseStore, Store, _get, artifact_entries, cases_router
from .errors import ApiError, error_responses
from .evidence_events import artifact_source
from .routes import Svc
from .transport import CASE_FILE_ID_PATTERN
from .transport_documents import (
    DOCUMENT_VIEW_CHARS_MAX,
    DOCUMENT_VIEW_LINES_MAX,
    DocumentImageInfo,
    DocumentIssueText,
    DocumentLine,
    DocumentOcrView,
    DocumentPartFailure,
    DocumentStructure,
    DocumentUnitMeta,
    DocumentView,
    DocumentViewRequest,
    OcrState,
    OcrWord,
)
from .transport_search import DerivativeRecord

FileIdPath = Annotated[str, PathParam(pattern=CASE_FILE_ID_PATTERN)]
_HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "sandbox",
}
_OOXML_TYPES = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "pdf": "application/pdf",
    "office_encrypted": "application/octet-stream",
}
_EXT = {"docx": "docx", "xlsx": "xlsx", "pptx": "pptx", "pdf": "pdf", "office_encrypted": "bin"}


def _not_document() -> ApiError:
    return ApiError(422, "content_unsupported", "This artifact is not a document unit.")


def _unit_ref(base: ArtifactRef, u: Unit) -> ArtifactRef:
    loc: Any = (
        PageLocator(page_index=u.index)
        if u.kind in ("page", "slide")
        else RecordLocator(record_index=u.index, native_record_id=unit_native_id(u))
    )
    return base.model_copy(update={"locator": loc})


def page_ocr(
    store: CaseStore, case_id: str, ref: ArtifactRef, page_index: int
) -> DerivativeRecord | None:
    """The page's latest OCR derivative that is not revoked, for this exact revision."""
    found = [
        r
        for r in derivatives.records(store, case_id)
        if r.kind == "text_ocr"
        and r.page_index == page_index
        and (r.file_id, r.file_sha256, r.parse_revision)
        == (ref.file_id, ref.file_sha256, ref.parse_revision)
        and r.status != "revoked"
    ]
    return found[-1] if found else None


def _read_kept(store: CaseStore, case_id: str, ref: ArtifactRef) -> tuple[bytes, DocumentRead]:
    data = _kept_bytes(store, case_id, ref)
    try:
        return data, read_document(data)
    except DocumentError:
        raise ApiError(
            409, "source_unavailable", "The referenced exhibit can't be read now."
        ) from None


def _resolved_unit(
    svc: Any, store: CaseStore, case_id: str, ref: ArtifactRef
) -> tuple[ExhibitRead, bytes, DocumentRead, Unit]:
    case = _get(store, case_id)
    read = resolve_ref(svc, store, case, ref)
    loc = ref.locator
    if read.document is None or ref.derivative is not None:
        raise _not_document()
    if not isinstance(loc, PageLocator | RecordLocator) or getattr(loc, "region", None):
        raise _not_document()
    index = loc.page_index if isinstance(loc, PageLocator) else loc.record_index
    data, doc = _read_kept(store, case_id, ref)
    u = doc.unit(index)
    if u is None:
        raise ApiError(404, "ref_not_found", "No artifact has that reference.")
    return read, data, doc, u


@cases_router.get(
    "/{case_id}/documents/{file_id}/structure",
    response_model=DocumentStructure,
    responses=error_responses(400, 404, 409, 422),
    summary="A document exhibit's units, processing status, issues and page OCR state (no text)",
)
def document_structure(
    case_id: CaseIdPath, file_id: FileIdPath, response: Response, svc: Svc, store: Store
) -> DocumentStructure:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    entry = next((a for a in artifact_entries(case) if a["file_id"] == file_id), None)
    if entry is None:
        raise ApiError(404, "not_found", "No document exhibit has that id.")
    src = artifact_source(entry)
    base = ArtifactRef(
        case_id=case_id,
        file_id=file_id,
        file_sha256=src.file_sha256,
        parse_revision=src.parse_revision,
        locator=WholeLocator(),
    )
    read = resolve_ref(svc, store, case, base)
    doc = read.document
    if doc is None:
        raise ApiError(422, "content_unsupported", "This exhibit is not a document.")
    units = []
    for u in doc.units:
        ref = _unit_ref(base, u)
        img = u.primary_image()
        ocr_state: OcrState = "none"
        ocr_id = None
        if u.kind == "page":
            rec = page_ocr(store, case_id, base, u.index)
            if rec is not None:
                ocr_state, ocr_id = rec.status, rec.derivative_id
        units.append(
            DocumentUnitMeta(
                index=u.index,
                ref=ref,
                artifact_id=ref.artifact_id(),
                unit=u.kind,
                number=u.number,
                address=u.address,
                status=u.status,
                issues=list(u.issues),
                width=u.width,
                height=u.height,
                n_chars=u.n_chars,
                image=None
                if img is None
                else DocumentImageInfo(
                    obj=img.obj,
                    width=img.width,
                    height=img.height,
                    encoding=img.encoding,
                    box=list(img.box),
                    extractable=img.encoding != "unsupported",
                ),
                ocr=ocr_state,
                ocr_derivative_id=ocr_id,
            )
        )
    codes = {c for u in doc.units for c in u.issues} | set(doc.issues)
    codes |= {f.code for f in doc.failures}
    return DocumentStructure(
        file_id=file_id,
        file_sha256=src.file_sha256,
        parse_revision=src.parse_revision,
        format=doc.format,
        status=doc.status,
        issues=list(doc.issues),
        failures=[DocumentPartFailure(part=f.part, code=f.code) for f in doc.failures],
        units=units,
        counts=dict(sorted(Counter(u.status for u in doc.units).items())),
        issue_text=[DocumentIssueText(code=c, text=ISSUE_TEXT.get(c, c)) for c in sorted(codes)],
    )


@cases_router.post(
    "/{case_id}/documents/view",
    response_model=DocumentView,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="One document unit's original text layer (recorded as viewed before it is returned)",
)
def document_view(
    case_id: CaseIdPath, body: DocumentViewRequest, response: Response, svc: Svc, store: Store
) -> DocumentView:
    response.headers["Cache-Control"] = "no-store"
    ref = body.ref
    _, data, _, u = _resolved_unit(svc, store, case_id, ref)
    lines = [
        DocumentLine(text=ln.text[:DOCUMENT_VIEW_CHARS_MAX], x=ln.x, y=ln.y, size=ln.size)
        for ln in u.lines[:DOCUMENT_VIEW_LINES_MAX]
    ]
    truncated = len(u.lines) > DOCUMENT_VIEW_LINES_MAX or len(u.text) > DOCUMENT_VIEW_CHARS_MAX
    _record_artifact_view(store, case_id, ref, data, "document_text")
    return DocumentView(
        ref=ref,
        artifact_id=ref.artifact_id(),
        unit=u.kind,
        status=u.status,
        text=u.text[:DOCUMENT_VIEW_CHARS_MAX],
        lines=lines,
        truncated=truncated,
        formula=u.formula,
        fonts_missing=list(u.fonts_missing),
        width=u.width,
        height=u.height,
        view_sha256=sha256_hex(u.text),
    )


@cases_router.post(
    "/{case_id}/documents/ocr",
    response_model=DocumentOcrView,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="A page's OCR derivative words and polygons (a derivative; recorded as viewed)",
)
def document_ocr(
    case_id: CaseIdPath, body: DocumentViewRequest, response: Response, svc: Svc, store: Store
) -> DocumentOcrView:
    response.headers["Cache-Control"] = "no-store"
    ref = body.ref
    _, data, _, u = _resolved_unit(svc, store, case_id, ref)
    img = u.primary_image()
    rec = page_ocr(store, case_id, ref, u.index) if u.kind == "page" else None
    sc = derivatives.sidecar(store, case_id, rec) if rec is not None else None
    if rec is None or sc is None or img is None:
        raise ApiError(404, "derivative_not_found", "This page has no OCR derivative.")
    _record_artifact_view(store, case_id, ref, data, "document_ocr")
    return DocumentOcrView(
        ref=ref,
        artifact_id=ref.artifact_id(),
        derivative_id=rec.derivative_id,
        derivative_sha256=rec.derivative_sha256,
        engine=rec.engine,
        engine_version=rec.engine_version,
        approved_seq=rec.approved_seq,
        status=rec.status,
        width=img.width,
        height=img.height,
        words=[
            OcrWord(text=w.text, polygon=[{"x": p.x, "y": p.y} for p in w.polygon])
            for w in sc.words
        ],
    )


@cases_router.post(
    "/{case_id}/documents/page-image",
    response_class=Response,
    responses={
        200: {"content": {"image/png": {}, "image/jpeg": {}}, "description": "The page image"},
        **error_responses(400, 404, 409, 422, 500),
    },
    summary="The primary image a PDF page draws (recorded as viewed before it is returned)",
)
def document_page_image(
    case_id: CaseIdPath, body: DocumentViewRequest, svc: Svc, store: Store
) -> Response:
    ref = body.ref
    _, data, _, u = _resolved_unit(svc, store, case_id, ref)
    img = u.primary_image() if u.kind == "page" else None
    got = page_image_bytes(data, img.obj) if img is not None else None
    if got is None:
        raise ApiError(422, "content_unsupported", "This page's image can't be extracted here.")
    _record_artifact_view(store, case_id, ref, data, "document_page_image")
    return Response(content=got[0], media_type=got[1], headers=_HEADERS)


@cases_router.post(
    "/{case_id}/documents/original",
    response_class=Response,
    responses={
        200: {"content": {"application/octet-stream": {}}, "description": "The original file"},
        **error_responses(400, 404, 409, 422, 500),
    },
    summary="A document exhibit's original bytes, unchanged (recorded as viewed first)",
)
def document_original(
    case_id: CaseIdPath, body: DocumentViewRequest, svc: Svc, store: Store
) -> Response:
    ref = body.ref
    case = _get(store, case_id)
    read = resolve_ref(svc, store, case, ref)
    if read.document is None or ref.derivative is not None:
        raise _not_document()
    data = _kept_bytes(store, case_id, ref)
    fmt = read.document.format
    _record_artifact_view(store, case_id, ref, data, "document_original")
    headers = {
        **_HEADERS,
        "Content-Disposition": f'attachment; filename="{ref.file_id}-original.{_EXT[fmt]}"',
    }
    return Response(content=data, media_type=_OOXML_TYPES[fmt], headers=headers)
