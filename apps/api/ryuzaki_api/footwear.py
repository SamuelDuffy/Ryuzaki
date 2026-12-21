"""Footwear impression review (BT06, experimental examiner tooling).

- `GET /v1/cases/{case_id}/footwear`: every image declaration with its quality record, the
  format copies among images, every saved comparison with its alignment, and the gallery
  (declared references, their designs and sizes, and the examiner's completeness note), as a
  `footwear_review` AnalysisResult (`derived_measurement`, payload status `experimental`).
- `PUT /v1/cases/{case_id}/footwear/images/{file_id}`: declare (or re-declare) one whole image
  as a questioned impression or a known reference, with its lineage, scale, coverage and
  impression region. An image linked as a format copy of another (ER09 `derived_from`, kind
  `copy`, or identical bytes) is refused: the original is declared once.
- `DELETE .../footwear/images/{file_id}`: withdraw a declaration.
- `PUT /v1/cases/{case_id}/footwear/comparisons`: save one questioned image beside one declared
  reference with the examiner's point pairs and corresponding regions; the alignment is fitted
  from the pairs only. `DELETE .../footwear/comparisons/{comparison_id}`.
- `PUT /v1/cases/{case_id}/footwear/gallery`: the gallery-completeness note.

Nothing here retrieves, ranks, scores or suggests a reference, and no route attributes an
impression to a shoe. The quality measures read the original bytes inside the request only
(not a view: no pixel is returned). Writes are audited with exhibit ids, roles and codes;
labels and notes stay in `<case_id>/footwear.json` and never enter the trail or a log.
Errors use the repository envelope with fixed codes; no request value is echoed.
"""

from __future__ import annotations

import json
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Annotated, Any

from fastapi import Path as PathParam
from fastapi import Response
from pydantic import Field
from ryuzaki_core.footwear import (
    FOOTWEAR_REVISION,
    QUALITY_METHOD,
    align,
    image_measures,
    px_per_mm,
    quality_record,
)
from ryuzaki_core.schemas import CoverageCount, EvidenceScope
from ryuzaki_core.schemas.artifacts import ArtifactRef, Point
from ryuzaki_core.schemas.evidence import (
    DIGEST_ID_PATTERN,
    EVIDENCE_FILE_ID_PATTERN,
    CaseSnapshot,
    SnapshotSource,
    digest_id,
    exhibit_number,
)
from ryuzaki_core.schemas.footwear import (
    FOOTWEAR_FEATURE,
    FootwearComparison,
    FootwearComparisonState,
    FootwearImageDeclaration,
    FootwearImageState,
    FootwearPayload,
    FootwearResult,
    FormatCopy,
    GalleryNoteDeclaration,
    GalleryReference,
    GalleryState,
    ImageMeasures,
    Rect,
)

from .artifacts_routes import _kept_bytes
from .audit import canonical, sha256_hex
from .case_manifest import resolve_ref
from .cases import CaseIdPath, CaseStore, Store, _audit_failed, _get, _write_atomic, cases_router
from .dependencies import _declaration, _kinds, read_declarations
from .errors import ApiError, error_responses
from .evidence_events import case_snapshot
from .routes import Services, Svc
from .transport import _In, _Out

FileIdPath = Annotated[str, PathParam(pattern=EVIDENCE_FILE_ID_PATTERN)]
ComparisonIdPath = Annotated[str, PathParam(pattern=DIGEST_ID_PATTERN)]
IMAGES_MAX = 200
COMPARISONS_MAX = 200
LIMITS = (
    "Examiner tooling only. Roles, lineage, coverage, regions, point pairs and notes are the "
    "examiner's declarations; the contrast and blur measures are deterministic screening "
    "measures with predeclared limits that are not validated on casework. An alignment fits "
    "the examiner's point pairs and is not a match score. Nothing retrieves, ranks or proposes "
    "a reference, and nothing attributes an impression to a shoe. The gallery lists what was "
    "declared: a shoe missing from it is not detected."
)


class FootwearComparisonRequest(_In):
    comparison: FootwearComparison


class CaseFootwearResponse(_Out):
    """The case's footwear review state (experimental examiner tooling)."""

    snapshot: CaseSnapshot
    result: FootwearResult


class FootwearImageSaved(_Out):
    image: FootwearImageState


class FootwearComparisonSaved(_Out):
    comparison: FootwearComparisonState


class FootwearGallerySaved(_Out):
    gallery: GalleryNoteDeclaration
    declared_seq: int = Field(ge=0)


# -- storage ----------------------------------------------------------------------------------


def _path(store: CaseStore, case_id: str) -> Path:
    return store._case_dir(case_id) / "footwear.json"


def _read(store: CaseStore, case_id: str) -> dict[str, Any]:
    try:
        data: dict[str, Any] = json.loads(_path(store, case_id).read_bytes())
    except FileNotFoundError:
        data = {}
    data.setdefault("images", {})
    data.setdefault("comparisons", {})
    data.setdefault("gallery", None)
    return data


def _write(store: CaseStore, case_id: str, data: dict[str, Any]) -> None:
    try:
        _write_atomic(_path(store, case_id), json.dumps(data).encode())
    except OSError:
        raise ApiError(500, "storage_failed", "The footwear record could not be saved.") from None


def _audit(store: CaseStore, case_id: str, event: str, **fields: Any) -> int:
    try:
        return int(store.record(case_id, event, **fields)["seq"])
    except OSError:
        raise _audit_failed() from None


# -- quality measures (cached by bytes and region) --------------------------------------------

_CACHE: OrderedDict[tuple[str, str, tuple[int, int, int, int]], ImageMeasures] = OrderedDict()
_CACHE_LOCK = threading.Lock()
_CACHE_MAX = 128


def _measures(store: CaseStore, case_id: str, ref: ArtifactRef, region: Rect) -> ImageMeasures:
    key = (ref.file_sha256, FOOTWEAR_REVISION, (region.x0, region.y0, region.x1, region.y1))
    with _CACHE_LOCK:
        hit = _CACHE.get(key)
        if hit is not None:
            _CACHE.move_to_end(key)
            return hit
    try:
        data: bytes | None = _kept_bytes(store, case_id, ref)
    except ApiError:
        data = None
    out = image_measures(data, region)
    if data is not None:
        with _CACHE_LOCK:
            _CACHE[key] = out
            while len(_CACHE) > _CACHE_MAX:
                _CACHE.popitem(last=False)
    return out


# -- state ------------------------------------------------------------------------------------


def _current(ref: ArtifactRef, current: dict[str, SnapshotSource]) -> bool:
    src = current.get(ref.file_id)
    return src is not None and (src.file_sha256, src.parse_revision) == (
        ref.file_sha256,
        ref.parse_revision,
    )


def format_copies(
    store: CaseStore, case: dict[str, Any], snapshot: CaseSnapshot
) -> list[FormatCopy]:
    """Image exhibits that are copies of another image: declared `copy` links (ER09) and
    identical bytes (the later exhibit is the copy)."""
    kinds = _kinds(case)
    current = {s.file_id: s for s in snapshot.sources}
    images = {f for f, k in kinds.items() if k == "image" and f in current}
    out: list[FormatCopy] = []
    for e in read_declarations(store, case["case_id"]):
        d = _declaration(e, current)
        if d.state == "active" and d.derived_kind == "copy":
            a, b = d.derived.file_id, d.source.file_id
            if a in images and b in images:
                out.append(
                    FormatCopy(
                        file_id=a,
                        source_file_id=b,
                        basis="examiner_declared",
                        declaration_id=d.declaration_id,
                    )
                )
    first: dict[str, str] = {}
    for fid in sorted(images, key=exhibit_number):
        sha = current[fid].file_sha256
        if sha in first:
            out.append(FormatCopy(file_id=fid, source_file_id=first[sha], basis="identical_sha256"))
        else:
            first[sha] = fid
    return sorted(out, key=lambda c: (exhibit_number(c.file_id), c.basis))


def _dims(
    svc: Services, store: CaseStore, case: dict[str, Any], ref: ArtifactRef
) -> tuple[int, int]:
    read = resolve_ref(svc, store, case, ref)
    dims = read.exhibit.dimensions
    if read.exhibit.artifact_kind != "image" or dims is None or ref.derivative is not None:
        raise ApiError(422, "not_an_image", "The reference names no image with known dimensions.")
    return dims.width, dims.height


def _within(points: list[Point], rects: list[Rect], width: int, height: int) -> bool:
    return all(p.x <= width and p.y <= height for p in points) and all(
        r.within(width, height) for r in rects
    )


def _image_state(
    store: CaseStore,
    case_id: str,
    entry: dict[str, Any],
    current: dict[str, SnapshotSource],
    copies: tuple[str, ...],
    dims: dict[str, tuple[int, int]],
) -> FootwearImageState:
    decl = FootwearImageDeclaration.model_validate(entry["declaration"])
    if not _current(decl.image, current) or decl.image.file_id not in dims:
        return FootwearImageState(
            declaration=decl, state="stale", declared_seq=entry["declared_seq"], copies=copies
        )
    w, h = dims[decl.image.file_id]
    region = decl.impression_region or Rect(x0=0, y0=0, x1=w, y1=h)
    quality = quality_record(decl, w, h, _measures(store, case_id, decl.image, region))
    return FootwearImageState(
        declaration=decl,
        state="active",
        declared_seq=entry["declared_seq"],
        quality=quality,
        copies=copies,
    )


def _expected_scale(images: dict[str, FootwearImageDeclaration], q: str, r: str) -> float | None:
    a, b = images.get(q), images.get(r)
    if a is None or b is None or a.scale_mark is None or b.scale_mark is None:
        return None
    return px_per_mm(a.scale_mark) / px_per_mm(b.scale_mark)


def _comparison_state(
    cid: str,
    entry: dict[str, Any],
    current: dict[str, SnapshotSource],
    images: dict[str, FootwearImageDeclaration],
) -> FootwearComparisonState:
    comp = FootwearComparison.model_validate(entry["comparison"])
    live = _current(comp.questioned, current) and _current(comp.reference, current)
    q, r = comp.questioned.file_id, comp.reference.file_id
    return FootwearComparisonState(
        comparison_id=cid,
        comparison=comp,
        state="active" if live else "stale",
        saved_seq=entry["saved_seq"],
        alignment=align(comp.pairs, comp.model, _expected_scale(images, q, r)) if live else None,
    )


def _gallery(states: list[FootwearImageState], data: dict[str, Any]) -> GalleryState:
    refs = [
        s.declaration for s in states if s.state == "active" and s.declaration.role == "reference"
    ]
    by_file = {s.declaration.image.file_id: s.copies for s in states}
    g = data.get("gallery")
    return GalleryState(
        references=tuple(
            GalleryReference(
                file_id=d.image.file_id,
                physical_shoe=d.physical_shoe or "",
                design=d.design or "",
                size=d.size,
                side=d.side,
                copies=by_file.get(d.image.file_id, ()),
            )
            for d in refs
        ),
        n_physical_shoes=len({d.physical_shoe for d in refs}),
        designs=tuple(sorted({d.design for d in refs if d.design})),
        sizes=tuple(sorted({d.size for d in refs if d.size})),
        declared=GalleryNoteDeclaration.model_validate(g["declaration"]) if g else None,
        declared_seq=g["declared_seq"] if g else None,
    )


def _image_dims(
    svc: Services, store: CaseStore, case: dict[str, Any], refs: list[ArtifactRef]
) -> dict[str, tuple[int, int]]:
    out: dict[str, tuple[int, int]] = {}
    for ref in refs:
        try:
            out[ref.file_id] = _dims(svc, store, case, ref)
        except ApiError:
            continue
    return out


def build_footwear(
    svc: Services, store: CaseStore, case: dict[str, Any], snapshot: CaseSnapshot
) -> FootwearResult:
    case_id = case["case_id"]
    data = _read(store, case_id)
    current = {s.file_id: s for s in snapshot.sources}
    copies = format_copies(store, case, snapshot)
    copies_of: dict[str, list[str]] = {}
    for c in copies:
        copies_of.setdefault(c.source_file_id, []).append(c.file_id)
    entries = sorted(
        data["images"].values(), key=lambda e: exhibit_number(e["declaration"]["image"]["file_id"])
    )
    refs = [ArtifactRef.model_validate(e["declaration"]["image"]) for e in entries]
    dims = _image_dims(svc, store, case, [r for r in refs if _current(r, current)])
    states = [
        _image_state(store, case_id, e, current, tuple(copies_of.get(r.file_id, ())), dims)
        for e, r in zip(entries, refs, strict=True)
    ]
    active = {s.declaration.image.file_id: s.declaration for s in states if s.state == "active"}
    comps = [
        _comparison_state(cid, e, current, active)
        for cid, e in sorted(data["comparisons"].items(), key=lambda kv: kv[1]["saved_seq"])
    ]
    gallery = _gallery(states, data)
    roles = [d.role for d in active.values()]
    reasons: list[str] = []
    if not states:
        reasons.append("no_images_declared")
    else:
        if "questioned" not in roles:
            reasons.append("no_questioned_declared")
        if "reference" not in roles:
            reasons.append("no_reference_declared")
        if gallery.declared is None:
            reasons.append("gallery_note_not_declared")
        if len(active) < len(states) or any(c.state == "stale" for c in comps):
            reasons.append("stale_declarations")
    status = "insufficient" if not states else ("partial" if reasons else "ready")
    payload = FootwearPayload(
        images=tuple(states),
        copies=tuple(copies),
        comparisons=tuple(comps),
        gallery=gallery,
        quality_method=QUALITY_METHOD,
        limits=LIMITS,
    )
    file_ids = tuple(sorted(active, key=exhibit_number))
    result = FootwearResult.seal(
        feature=FOOTWEAR_FEATURE,
        feature_revision=FOOTWEAR_REVISION,
        case_id=case_id,
        snapshot_id=snapshot.snapshot_id,
        scope=EvidenceScope(case_id=case_id, snapshot_id=snapshot.snapshot_id, file_ids=file_ids),
        config_sha256=sha256_hex(canonical({"footwear": FOOTWEAR_REVISION})),
        status=status,
        reasons=tuple(reasons),
        observation_class="derived_measurement",
        coverage=(
            CoverageCount(name="questioned_images", count=roles.count("questioned"), unit="images"),
            CoverageCount(name="reference_images", count=roles.count("reference"), unit="images"),
            CoverageCount(name="physical_shoes", count=gallery.n_physical_shoes, unit="shoes"),
            CoverageCount(name="format_copies", count=len(copies), unit="images"),
            CoverageCount(
                name="comparisons_aligned",
                count=sum(
                    c.alignment is not None and c.alignment.status == "aligned" for c in comps
                ),
                unit="comparisons",
                denominator=len(comps),
                denominator_name="comparisons_saved",
            ),
        ),
        payload=payload,
    )
    assert isinstance(result, FootwearResult)
    return result


# -- routes -----------------------------------------------------------------------------------


@cases_router.get(
    "/{case_id}/footwear",
    response_model=CaseFootwearResponse,
    responses=error_responses(400, 404),
    summary="Footwear review: declarations, quality records, comparisons, gallery (experimental)",
)
def case_footwear(
    case_id: CaseIdPath, response: Response, svc: Svc, store: Store
) -> CaseFootwearResponse:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    snapshot = case_snapshot(case)
    return CaseFootwearResponse(
        snapshot=snapshot, result=build_footwear(svc, store, case, snapshot)
    )


@cases_router.put(
    "/{case_id}/footwear/images/{file_id}",
    response_model=FootwearImageSaved,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Declare an image as a questioned impression or a known reference (experimental)",
)
def declare_footwear_image(
    case_id: CaseIdPath,
    file_id: FileIdPath,
    body: FootwearImageDeclaration,
    response: Response,
    svc: Svc,
    store: Store,
) -> FootwearImageSaved:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    if body.image.file_id != file_id:
        raise ApiError(422, "file_mismatch", "The image belongs to another exhibit than the path.")
    w, h = _dims(svc, store, case, body.image)
    points = [body.scale_mark.start, body.scale_mark.end] if body.scale_mark else []
    rects = [body.impression_region] if body.impression_region else []
    if not _within(points, rects, w, h):
        raise ApiError(422, "point_out_of_bounds", "A mark lies outside the image.")
    snapshot = case_snapshot(case)
    if any(c.file_id == file_id for c in format_copies(store, case, snapshot)):
        raise ApiError(
            422, "format_copy", "This image is a format copy of another: declare the original."
        )
    with store._lock:
        data = _read(store, case_id)
        if file_id not in data["images"] and len(data["images"]) >= IMAGES_MAX:
            raise ApiError(409, "declarations_full", "This case holds no more footwear images.")
        seq = _audit(
            store,
            case_id,
            "footwear_image_declared",
            file_id=file_id,
            file_sha256=body.image.file_sha256,
            role=body.role,
            impression_method=body.impression_method,
            capture=body.capture,
        )
        entry = {"declaration": body.model_dump(mode="json"), "declared_seq": seq}
        data["images"][file_id] = entry
        _write(store, case_id, data)
    current = {s.file_id: s for s in snapshot.sources}
    copies = tuple(
        c.file_id for c in format_copies(store, case, snapshot) if c.source_file_id == file_id
    )
    return FootwearImageSaved(
        image=_image_state(store, case_id, entry, current, copies, {file_id: (w, h)})
    )


@cases_router.delete(
    "/{case_id}/footwear/images/{file_id}",
    status_code=204,
    responses=error_responses(400, 404, 500),
    summary="Withdraw an image's footwear declaration (kept in the audit trail)",
)
def withdraw_footwear_image(case_id: CaseIdPath, file_id: FileIdPath, store: Store) -> Response:
    _get(store, case_id)
    with store._lock:
        data = _read(store, case_id)
        if file_id not in data["images"]:
            raise ApiError(404, "not_found", "No footwear declaration for that exhibit.")
        _audit(store, case_id, "footwear_image_withdrawn", file_id=file_id)
        del data["images"][file_id]
        _write(store, case_id, data)
    return Response(status_code=204)


def comparison_id(comp: FootwearComparison) -> str:
    return digest_id({"questioned": comp.questioned.file_id, "reference": comp.reference.file_id})


@cases_router.put(
    "/{case_id}/footwear/comparisons",
    response_model=FootwearComparisonSaved,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Save one questioned image beside one declared reference, with your marks",
)
def save_footwear_comparison(
    case_id: CaseIdPath, body: FootwearComparisonRequest, response: Response, svc: Svc, store: Store
) -> FootwearComparisonSaved:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    comp = body.comparison
    qw, qh = _dims(svc, store, case, comp.questioned)
    rw, rh = _dims(svc, store, case, comp.reference)
    if not _within(
        [p.questioned for p in comp.pairs], [r.questioned for r in comp.regions], qw, qh
    ) or not _within(
        [p.reference for p in comp.pairs], [r.reference for r in comp.regions], rw, rh
    ):
        raise ApiError(422, "point_out_of_bounds", "A mark lies outside its image.")
    snapshot = case_snapshot(case)
    current = {s.file_id: s for s in snapshot.sources}
    cid = comparison_id(comp)
    with store._lock:
        data = _read(store, case_id)
        decls = {
            f: FootwearImageDeclaration.model_validate(e["declaration"])
            for f, e in data["images"].items()
        }
        q, r = decls.get(comp.questioned.file_id), decls.get(comp.reference.file_id)
        if q is None or q.role != "questioned" or q.image != comp.questioned:
            raise ApiError(422, "not_questioned", "Declare the first image as questioned first.")
        if r is None or r.role != "reference" or r.image != comp.reference:
            raise ApiError(422, "not_reference", "Declare the second image as a reference first.")
        if cid not in data["comparisons"] and len(data["comparisons"]) >= COMPARISONS_MAX:
            raise ApiError(409, "comparisons_full", "This case holds no more comparisons.")
        seq = _audit(
            store,
            case_id,
            "footwear_comparison_saved",
            comparison_id=cid,
            file_id=comp.questioned.file_id,
            reference_file_id=comp.reference.file_id,
            model=comp.model,
            n_pairs=len(comp.pairs),
            n_regions=len(comp.regions),
        )
        entry = {"comparison": comp.model_dump(mode="json"), "saved_seq": seq}
        data["comparisons"][cid] = entry
        _write(store, case_id, data)
    return FootwearComparisonSaved(comparison=_comparison_state(cid, entry, current, decls))


@cases_router.delete(
    "/{case_id}/footwear/comparisons/{comparison_id}",
    status_code=204,
    responses=error_responses(400, 404, 500),
    summary="Remove a saved footwear comparison (kept in the audit trail)",
)
def remove_footwear_comparison(
    case_id: CaseIdPath, comparison_id: ComparisonIdPath, store: Store
) -> Response:
    _get(store, case_id)
    with store._lock:
        data = _read(store, case_id)
        if comparison_id not in data["comparisons"]:
            raise ApiError(404, "not_found", "No comparison has that id.")
        _audit(store, case_id, "footwear_comparison_removed", comparison_id=comparison_id)
        del data["comparisons"][comparison_id]
        _write(store, case_id, data)
    return Response(status_code=204)


@cases_router.put(
    "/{case_id}/footwear/gallery",
    response_model=FootwearGallerySaved,
    responses=error_responses(400, 404, 500),
    summary="Declare which reference designs and sizes the gallery lacks (experimental)",
)
def declare_footwear_gallery(
    case_id: CaseIdPath, body: GalleryNoteDeclaration, response: Response, store: Store
) -> FootwearGallerySaved:
    response.headers["Cache-Control"] = "no-store"
    _get(store, case_id)
    with store._lock:
        data = _read(store, case_id)
        seq = _audit(
            store,
            case_id,
            "footwear_gallery_declared",
            n_missing_designs=len(body.missing_designs),
            n_missing_sizes=len(body.missing_sizes),
        )
        data["gallery"] = {"declaration": body.model_dump(mode="json"), "declared_seq": seq}
        _write(store, case_id, data)
    return FootwearGallerySaved(gallery=body, declared_seq=seq)
