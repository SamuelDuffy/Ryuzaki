"""Media gallery previews of image exhibits (review platform RP07).

- `POST /v1/cases/{case_id}/artifacts/previews {refs}`: the preview status of up to
  `PREVIEWS_MAX` image refs: `ready` with its `DerivativeRef` (kind `preview`), or
  `unavailable` with a fixed reason. Each ref is resolved on its own (`resolve_ref`, fixed codes),
  so one malformed, oversized or stale item never hides the others. Metadata only (sizes, the
  pixel mapping, the EXIF capture time as device metadata), so nothing is recorded as viewed.
- `POST /v1/cases/{case_id}/artifacts/preview {ref}`: the preview bytes of one image ref that
  carries its preview derivative. PNG only (allowlisted by magic bytes), recorded as viewed
  (`content_viewed`, kind `artifact_image`, with the derivative id and kind) before the bytes
  are returned, sent `no-store`, `nosniff` and `CSP: sandbox`.

Previews are made locally the first time they are asked for: a PNG with the stdlib decoder
(`ingest.image_preview`: bounded dimensions, pixels and inflated size), a JPEG, WebP or TIFF
page with the pinned Pillow decoder (`ingest.image_render`, FF02: bounded before decoding,
turned upright by the declared orientation, which the response states). A HEIC is read but not
decoded here (`codec_unavailable`). `size` asks for a thumbnail (256 px) or a view (1,600 px);
a TIFF page ref (`PageLocator`) asks for that page. They are recorded once as
`derivative_added`, and kept inside the case's own storage:
`<case>/derivatives/preview/<file_id>/<derivative_id>.{png,json}`. They go with the exhibit
(`delete_file`) and with the case (`delete`, purge). The original bytes are only read. The
derivative id is the digest of the original's hash and parse revision and the preview recipe,
and the bytes are deterministic, so a reopened case gives the same derivative and hash.
"""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast, get_args

from fastapi import Response
from ryuzaki_core.ingest.artifact_readers import IMAGE_FORMAT_READERS, MEDIA_TYPES
from ryuzaki_core.ingest.image_metadata import ImageMetadata
from ryuzaki_core.ingest.image_preview import (
    PNG_SIGNATURE,
    PREVIEW_MAX_SIDE,
    PREVIEW_REVISION,
    PreviewError,
    make_preview,
)
from ryuzaki_core.ingest.image_render import decoder_recipe, decoder_support, render_preview
from ryuzaki_core.schemas.artifacts import ArtifactRef, DerivativeRef, PageLocator
from ryuzaki_core.schemas.evidence import digest_id
from ryuzaki_core.schemas.image_formats import ImageFormatSupport

from .artifacts_routes import _content_unsupported, _kept_bytes
from .audit import sha256_hex
from .case_manifest import ExhibitRead, resolve_ref
from .cases import CaseIdPath, CaseStore, Store, _audit_failed, _get, _write_atomic, cases_router
from .errors import ApiError, error_responses
from .routes import Services, Svc
from .transport_previews import (
    PREVIEW_SIDES,
    ExifCaptureTime,
    MediaPreview,
    PreviewContentRequest,
    PreviewSize,
    PreviewsRequest,
    PreviewsResponse,
    PreviewUnavailableReason,
)

_REASONS = frozenset(get_args(PreviewUnavailableReason))
_LOCK = threading.Lock()
_HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "sandbox",
}


@dataclass(frozen=True)
class _Kept:
    """A preview as kept in the case: the derivative and its bytes, or why there is none."""

    derivative: DerivativeRef | None
    reason: PreviewUnavailableReason | None
    meta: dict[str, Any]
    png: bytes | None = None


def preview_derivative_id(
    base: ArtifactRef, page: int = 0, max_side: int = PREVIEW_MAX_SIDE, decoder: str | None = None
) -> str:
    """The preview's id: the original (hash, revision) and the preview recipe. The same
    original always names the same derivative. A PNG thumbnail keeps its RP07 recipe (and id);
    a page other than the first and a Pillow-made preview (`decoder`, its pinned versions) add
    their part."""
    recipe: dict[str, Any] = {
        "kind": "preview",
        "case_id": base.case_id,
        "file_id": base.file_id,
        "file_sha256": base.file_sha256,
        "parse_revision": base.parse_revision,
        "preview_revision": PREVIEW_REVISION,
        "max_side": max_side,
    }
    if page:
        recipe["page_index"] = page
    if decoder is not None:
        recipe["decoder"] = decoder
    return digest_id(recipe)


def _page(ref: ArtifactRef) -> int:
    return ref.locator.page_index if isinstance(ref.locator, PageLocator) else 0


def _orientation(read: ExhibitRead) -> int | None:
    facts = read.image_facts
    return None if facts is None else facts.orientation


def _make(read: ExhibitRead, data: bytes, page: int, max_side: int) -> tuple[Any, int | None]:
    """(Preview, orientation applied) or PreviewError."""
    reader = read.exhibit.capabilities.reader
    if reader in IMAGE_FORMAT_READERS:
        if read.header is None:
            raise PreviewError("corrupt")
        r = render_preview(read.header, data, page, max_side, _orientation(read))
        return r.preview, r.orientation_applied
    if page:
        raise PreviewError("format_unsupported")
    return make_preview(data, max_side), None


def support_table() -> list[ImageFormatSupport]:
    """This host's image coverage: every image profile, its reader and whether (and with which
    pinned decoder) a preview can be made here, or why not."""
    rows = [
        ImageFormatSupport(
            format="png",
            reader="image_png",
            media_type="image/png",
            preview="available",
            decoder="stdlib zlib (non-interlaced PNG)",
        )
    ]
    for reader, fmt in IMAGE_FORMAT_READERS.items():
        s = decoder_support(fmt)
        rows.append(
            ImageFormatSupport(
                format=fmt,
                reader=reader,
                media_type=MEDIA_TYPES[reader] or "",  # type: ignore[index]
                preview="available" if s.available else "unavailable",
                decoder=s.decoder,
                reason=s.reason,
            )
        )
    return rows


def _whole(ref: ArtifactRef) -> ArtifactRef:
    return ref.model_copy(update={"derivative": None})


def _kept(
    store: CaseStore, base: ArtifactRef, data: bytes, read: ExhibitRead, size: PreviewSize
) -> _Kept:
    """The kept preview of `base` (made, recorded and written on first use)."""
    page, max_side = _page(base), PREVIEW_SIDES[size]
    fmt = IMAGE_FORMAT_READERS.get(read.exhibit.capabilities.reader)
    decoder = None if fmt is None else decoder_recipe(fmt)
    did = preview_derivative_id(base, page, max_side, decoder)
    folder = store._case_dir(base.case_id) / "derivatives" / "preview" / base.file_id
    meta_path, png_path = folder / f"{did}.json", folder / f"{did}.png"
    with _LOCK:
        try:
            meta: dict[str, Any] | None = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            meta = None
        if meta is not None and meta.get("status") == "unavailable":
            return _Kept(None, cast(PreviewUnavailableReason, meta["reason"]), meta)
        if meta is not None and meta.get("status") == "ready":
            try:
                png = png_path.read_bytes()
            except OSError:
                png = None
            if png is not None and sha256_hex(png) == meta["derivative_sha256"]:
                return _Kept(_derivative(did, meta), None, meta, png)
        # Made now (first use, or the kept bytes are missing or changed: made again, the same).
        try:
            p, turned = _make(read, data, page, max_side)
        except PreviewError as e:
            meta = {"status": "unavailable", "reason": e.code}
            _write(folder, meta_path, meta)
            return _Kept(None, e.code, meta)
        meta = {
            "status": "ready",
            "derivative_sha256": sha256_hex(p.png),
            "width": p.width,
            "height": p.height,
            "source_width": p.source_width,
            "source_height": p.source_height,
            "page_index": page,
            "orientation_applied": turned,
            "decoder": None if fmt is None else decoder_support(fmt).decoder,
        }
        derivative = _derivative(did, meta)
        try:
            store.record(
                base.case_id,
                "derivative_added",
                file_id=base.file_id,
                file_sha256=base.file_sha256,
                parse_revision=base.parse_revision,
                artifact_id=base.artifact_id(),
                derivative_id=did,
                derivative_kind="preview",
            )
        except OSError:
            raise _audit_failed() from None
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        _write_atomic(png_path, p.png)
        _write(folder, meta_path, meta)
        return _Kept(derivative, None, meta, p.png)


def _write(folder: Path, path: Path, meta: dict[str, Any]) -> None:
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    _write_atomic(path, json.dumps(meta, sort_keys=True).encode())


def _derivative(did: str, meta: dict[str, Any]) -> DerivativeRef:
    return DerivativeRef(
        derivative_id=did, kind="preview", derivative_sha256=meta["derivative_sha256"]
    )


def _capture_time(meta: ImageMetadata | None) -> ExifCaptureTime | None:
    """The `image_png` reader's capture time (the reading the row's time is placed from); None
    when the image has none or it does not read."""
    t = None if meta is None else meta.time.time
    if t is None:
        return None
    return ExifCaptureTime(
        tag=t.tag,
        local=t.wall.isoformat(),
        offset=t.offset,
        offset_status="recorded" if t.offset else "absent",
        utc=None if t.utc is None else t.utc.isoformat().replace("+00:00", "Z"),
    )


def _status(
    svc: Services, store: CaseStore, case: dict[str, Any], ref: ArtifactRef, size: PreviewSize
) -> MediaPreview:
    base = _whole(ref)
    aid = base.artifact_id()

    def unavailable(reason: PreviewUnavailableReason, **more: Any) -> MediaPreview:
        return MediaPreview(ref=base, artifact_id=aid, status="unavailable", reason=reason, **more)

    try:
        read = resolve_ref(svc, store, case, base)
        if read.exhibit.artifact_kind != "image":
            return unavailable("not_an_image")
        data = _kept_bytes(store, case["case_id"], base)
    except ApiError as e:
        return unavailable(
            cast(PreviewUnavailableReason, e.code) if e.code in _REASONS else "source_unavailable"
        )
    dims = read.exhibit.dimensions
    capture = _capture_time(read.image)
    facts = read.image_facts
    kept = _kept(store, base, data, read, size)
    if kept.derivative is None:
        return unavailable(
            kept.reason or "corrupt",
            source_width=dims.width if dims else None,
            source_height=dims.height if dims else None,
            capture_time=capture,
            image=facts,
            page_index=_page(base),
            size=size,
        )
    return MediaPreview(
        ref=base,
        artifact_id=aid,
        status="ready",
        derivative=kept.derivative,
        width=kept.meta["width"],
        height=kept.meta["height"],
        source_width=kept.meta["source_width"],
        source_height=kept.meta["source_height"],
        media_type="image/png",
        capture_time=capture,
        image=facts,
        page_index=kept.meta.get("page_index", 0),
        orientation_applied=kept.meta.get("orientation_applied"),
        decoder=kept.meta.get("decoder"),
        size=size,
    )


@cases_router.post(
    "/{case_id}/artifacts/previews",
    response_model=PreviewsResponse,
    responses=error_responses(400, 404, 422, 500),
    summary="Preview status of image refs (made locally on first use; metadata only)",
)
def artifact_previews(
    case_id: CaseIdPath, body: PreviewsRequest, response: Response, svc: Svc, store: Store
) -> PreviewsResponse:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    return PreviewsResponse(
        previews=[_status(svc, store, case, ref, body.size) for ref in body.refs],
        preview_revision=PREVIEW_REVISION,
        max_side=PREVIEW_SIDES[body.size],
        support=support_table(),
    )


@cases_router.post(
    "/{case_id}/artifacts/preview",
    response_class=Response,
    responses={
        200: {"content": {"image/png": {}}, "description": "The preview bytes (PNG)"},
        **error_responses(400, 404, 409, 422, 500),
    },
    summary="An image preview's bytes by its ref (recorded as viewed before they are returned)",
)
def artifact_preview(
    case_id: CaseIdPath, body: PreviewContentRequest, svc: Svc, store: Store
) -> Response:
    case = _get(store, case_id)
    wanted = body.ref.derivative
    if wanted is None or wanted.kind != "preview":
        raise _content_unsupported()
    base = _whole(body.ref)
    read = resolve_ref(svc, store, case, base)
    if read.exhibit.artifact_kind != "image":
        raise _content_unsupported()
    data = _kept_bytes(store, case_id, base)
    kept = _kept(store, base, data, read, body.size)
    if kept.derivative is None or kept.png is None:
        raise ApiError(422, "preview_unavailable", "No preview can be made of this image.")
    if wanted.derivative_id != kept.derivative.derivative_id:
        raise ApiError(404, "ref_not_found", "No artifact has that reference.")
    if wanted.derivative_sha256 != kept.derivative.derivative_sha256:
        raise ApiError(409, "derivative_changed", "This preview changed since it was listed.")
    if not kept.png.startswith(PNG_SIGNATURE):
        raise _content_unsupported()
    # Recorded before the bytes are returned: no unrecorded viewing (500 and no bytes on failure).
    try:
        store.record(
            case_id,
            "content_viewed",
            kind="artifact_image",
            file_id=base.file_id,
            file_sha256=base.file_sha256,
            parse_revision=base.parse_revision,
            artifact_id=base.artifact_id(),
            derivative_id=wanted.derivative_id,
            derivative_kind="preview",
            n_shown=1,
        )
    except OSError:
        raise _audit_failed() from None
    return Response(content=kept.png, media_type="image/png", headers=_HEADERS)
