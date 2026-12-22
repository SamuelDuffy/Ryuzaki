"""The derivative store (review platform RP04): text derivatives of an image, kept apart from
the original and indexed only once the examiner approves them.

    <case_id>/derivatives/<derivative_id>.json        the uploaded sidecar, bytes unchanged
    <case_id>/derivatives/<derivative_id>.state.json  status, provenance and audit positions

- `POST /v1/cases/{id}/artifacts/derivatives` (multipart `file` = the sidecar JSON, `ref` =
  the image's `ArtifactRef`): checked against the image (its revision, size, polygons inside
  the pixel grid), stored `pending`, audited `derivative_added`. FF04: `ref` may instead name
  a document page (`PageLocator`, no region) that draws an image; the sidecar's grid is that
  page's primary image (the one `/documents/page-image` returns) and the record keeps
  `page_index`.
- `POST .../derivatives/{derivative_id}/approve`: `pending` -> `approved` (audited); from now
  the words are searchable, with provenance (method, engine, version, approval position).
- `POST .../derivatives/{derivative_id}/revoke`: -> `revoked` (audited); its rows leave the
  index at once (deleted, segments merged, WAL truncated). The sidecar stays for provenance.
- `GET .../derivatives`: metadata only (never the words).

There is no OCR engine here: the sidecar comes from elsewhere and this store only records,
checks and gates it. Nothing here logs or echoes a word, filename or engine output.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Any

from fastapi import File, Form, Response, UploadFile
from fastapi import Path as PathParam
from pydantic import ValidationError
from ryuzaki_core.schemas.artifacts import ArtifactRef, ImageDimensions, ImageLocator, PageLocator
from ryuzaki_core.schemas.evidence import DIGEST_ID_PATTERN, digest_id

from . import search_index
from .audit import sha256_hex
from .case_manifest import ExhibitRead, resolve_ref
from .cases import (
    CaseIdPath,
    CaseStore,
    Store,
    _audit_failed,
    _get,
    _write_atomic,
    _write_new,
    cases_router,
)
from .errors import ApiError, error_responses
from .routes import Svc
from .transport_search import DerivativeList, DerivativeRecord, Sidecar

DerivativeIdPath = Annotated[str, PathParam(pattern=DIGEST_ID_PATTERN)]
SIDECAR_MAX_BYTES = 1024 * 1024
DERIVATIVES_MAX = 200


def derivatives_dir(store: CaseStore, case_id: str) -> Path:
    return store._case_dir(case_id) / "derivatives"


def _state_path(d: Path, derivative_id: str) -> Path:
    return d / f"{derivative_id}.state.json"


def records(store: CaseStore, case_id: str) -> list[DerivativeRecord]:
    """Every derivative of the case, oldest first."""
    d = derivatives_dir(store, case_id)
    if not d.is_dir():
        return []
    out = []
    for p in d.glob("*.state.json"):
        try:
            out.append(DerivativeRecord.model_validate_json(p.read_bytes()))
        except (OSError, ValidationError):
            continue
    return sorted(out, key=lambda r: r.added_seq)


def sidecar(store: CaseStore, case_id: str, rec: DerivativeRecord) -> Sidecar | None:
    """The kept sidecar of a derivative, if its bytes are still the ones recorded."""
    try:
        data = (derivatives_dir(store, case_id) / f"{rec.derivative_id}.json").read_bytes()
    except OSError:
        return None
    if sha256_hex(data) != rec.derivative_sha256:
        return None
    try:
        return Sidecar.model_validate_json(data)
    except ValidationError:
        return None


def ocr_text(sc: Sidecar) -> str:
    """The derivative's searched text: its words joined by one space, in order."""
    return " ".join(w.text for w in sc.words)


def _get_record(store: CaseStore, case_id: str, derivative_id: str) -> DerivativeRecord:
    try:
        data = _state_path(derivatives_dir(store, case_id), derivative_id).read_bytes()
        return DerivativeRecord.model_validate_json(data)
    except (OSError, ValidationError):
        raise ApiError(404, "derivative_not_found", "No derivative has that id.") from None


def _save(store: CaseStore, case_id: str, rec: DerivativeRecord) -> None:
    _write_atomic(
        _state_path(derivatives_dir(store, case_id), rec.derivative_id),
        rec.model_dump_json().encode(),
    )


def _audit(store: CaseStore, case_id: str, event: str, rec: DerivativeRecord) -> int:
    try:
        entry = store.record(
            case_id,
            event,
            file_id=rec.file_id,
            file_sha256=rec.file_sha256,
            derivative_id=rec.derivative_id,
            derivative_kind=rec.kind,
        )
    except OSError:
        raise _audit_failed() from None
    return int(entry["seq"])


def _refused(code: str, message: str) -> ApiError:
    return ApiError(422, code, message)


def _grid(read: ExhibitRead, page_index: int | None) -> ImageDimensions | None:
    """The pixel grid a derivative's polygons lie on: the image's, or (FF04) the primary image
    of a document page. None when the ref names neither."""
    if page_index is None:
        return read.exhibit.dimensions if read.exhibit.artifact_kind == "image" else None
    unit = read.document.unit(page_index) if read.document is not None else None
    img = unit.primary_image() if unit is not None and unit.kind == "page" else None
    return None if img is None else ImageDimensions(width=img.width, height=img.height)


@cases_router.post(
    "/{case_id}/artifacts/derivatives",
    status_code=201,
    response_model=DerivativeRecord,
    responses=error_responses(400, 404, 409, 413, 422, 500),
    summary="Upload an OCR sidecar for an image (kept pending until approved; never echoed)",
)
async def add_derivative(
    case_id: CaseIdPath,
    svc: Svc,
    store: Store,
    file: Annotated[UploadFile, File(description="The OCR sidecar JSON (words with polygons).")],
    ref: Annotated[str, Form(max_length=4000, description="The image's ArtifactRef as JSON.")],
) -> DerivativeRecord:
    case = _get(store, case_id)
    try:
        image = ArtifactRef.model_validate_json(ref)
    except ValidationError:
        raise ApiError(400, "invalid_ref", "ref: expected an ArtifactRef as JSON.") from None
    loc = image.locator
    if not isinstance(loc, ImageLocator | PageLocator) or loc.region or image.derivative:
        raise _refused("locator_unsupported", "A derivative is made from a whole image or page.")
    read = resolve_ref(svc, store, case, image)
    page_index = loc.page_index if isinstance(loc, PageLocator) else None
    dims = _grid(read, page_index)
    if dims is None:
        raise _refused(
            "locator_unsupported", "A derivative is made from a readable image or a page image."
        )
    data = await file.read(SIDECAR_MAX_BYTES + 1)
    if len(data) > SIDECAR_MAX_BYTES:
        raise ApiError(413, "payload_too_large", f"sidecar exceeds {SIDECAR_MAX_BYTES} bytes.")
    try:
        sc = Sidecar.model_validate(json.loads(data.decode("utf-8")))
    except (UnicodeDecodeError, json.JSONDecodeError, ValidationError):
        raise _refused("invalid_sidecar", "The sidecar is not a valid OCR sidecar.") from None
    src = sc.source
    if src is not None and (
        (src.file_sha256 is not None and src.file_sha256 != image.file_sha256)
        or (src.width is not None and src.width != dims.width)
        or (src.height is not None and src.height != dims.height)
    ):
        raise _refused("derivative_source_mismatch", "The sidecar was made from another image.")
    if any(p.x > dims.width or p.y > dims.height for w in sc.words for p in w.polygon):
        raise _refused("region_out_of_range", "A word's polygon lies outside the image.")
    existing = records(store, case_id)
    if len(existing) >= DERIVATIVES_MAX:
        raise ApiError(409, "case_full", f"A case holds at most {DERIVATIVES_MAX} derivatives.")
    sha = sha256_hex(data)
    derivative_id = digest_id({"image": image.artifact_id(), "derivative_sha256": sha})
    if any(r.derivative_id == derivative_id for r in existing):
        raise ApiError(409, "conflict", "This sidecar is already stored for this image.")
    d = derivatives_dir(store, case_id)
    rec = DerivativeRecord(
        derivative_id=derivative_id,
        kind="text_ocr",
        derivative_sha256=sha,
        file_id=image.file_id,
        file_sha256=image.file_sha256,
        parse_revision=image.parse_revision,
        method=sc.method,
        engine=sc.engine,
        engine_version=sc.engine_version,
        n_words=len(sc.words),
        status="pending",
        added_at=store.now(),
        added_seq=0,
        page_index=page_index,
    )
    try:
        d.mkdir(mode=0o700, parents=True, exist_ok=True)
        _write_new(d / f"{derivative_id}.json", data)
    except FileExistsError:
        raise ApiError(409, "conflict", "This sidecar is already stored for this image.") from None
    except OSError:
        raise _audit_failed() from None
    rec = rec.model_copy(update={"added_seq": _audit(store, case_id, "derivative_added", rec)})
    _save(store, case_id, rec)
    return rec


@cases_router.get(
    "/{case_id}/artifacts/derivatives",
    response_model=DerivativeList,
    responses=error_responses(400, 404),
    summary="The case's text derivatives (metadata and status only, never the words)",
)
def list_derivatives(case_id: CaseIdPath, response: Response, store: Store) -> DerivativeList:
    response.headers["Cache-Control"] = "no-store"
    _get(store, case_id)
    return DerivativeList(derivatives=records(store, case_id))


@cases_router.post(
    "/{case_id}/artifacts/derivatives/{derivative_id}/approve",
    response_model=DerivativeRecord,
    responses=error_responses(400, 404, 409, 500),
    summary="Approve a pending derivative: its words become searchable, with provenance",
)
def approve_derivative(
    case_id: CaseIdPath, derivative_id: DerivativeIdPath, svc: Svc, store: Store
) -> DerivativeRecord:
    case = _get(store, case_id)
    rec = _get_record(store, case_id, derivative_id)
    if rec.status != "pending":
        raise ApiError(
            409, "derivative_state", f"Only a pending derivative can be approved ({rec.status})."
        )
    if rec.kind == "redacted":
        from . import redaction  # RP10: its leakage checks run again; a failure blocks approval

        redaction.require_clean(svc, store, case, rec)
    seq = _audit(store, case_id, "derivative_approved", rec)
    rec = rec.model_copy(update={"status": "approved", "approved_seq": seq})
    _save(store, case_id, rec)
    return rec


@cases_router.post(
    "/{case_id}/artifacts/derivatives/{derivative_id}/revoke",
    response_model=DerivativeRecord,
    responses=error_responses(400, 404, 409, 500),
    summary="Revoke a derivative: its words leave the search index at once",
)
def revoke_derivative(
    case_id: CaseIdPath, derivative_id: DerivativeIdPath, store: Store
) -> DerivativeRecord:
    _get(store, case_id)
    rec = _get_record(store, case_id, derivative_id)
    if rec.status == "revoked":
        raise ApiError(409, "derivative_state", "This derivative is already revoked.")
    # Under the index lock, so no search re-indexes it in between; out of the index first, so a
    # failed audit write never leaves revoked words searchable.
    with search_index.index_lock():
        with search_index.open_index(store._case_dir(case_id), create=False) as db:
            if db is not None:
                search_index.remove_source(db, rec.file_id, rec.derivative_id)
        if rec.kind == "redacted":
            from . import redaction  # RP10: the sanitized bytes are deleted, provenance stays

            redaction.discard(store, case_id, rec)
        seq = _audit(store, case_id, "derivative_revoked", rec)
        rec = rec.model_copy(update={"status": "revoked", "revoked_seq": seq})
        _save(store, case_id, rec)
    return rec


def approved(store: CaseStore, case_id: str) -> list[DerivativeRecord]:
    """The approved OCR derivatives (the searched ones; RP10 redactions are never indexed)."""
    return [r for r in records(store, case_id) if r.status == "approved" and r.kind == "text_ocr"]


def provenance(rec: DerivativeRecord) -> dict[str, Any]:
    return {
        "derivative_id": rec.derivative_id,
        "kind": rec.kind,
        "derivative_sha256": rec.derivative_sha256,
        "method": rec.method,
        "engine": rec.engine,
        "engine_version": rec.engine_version,
        "approved_seq": rec.approved_seq or 0,
    }
