"""Single-plane measurement on one image exhibit (BT04, experimental).

`POST /v1/cases/{case_id}/measure/plane` takes the examiner's declaration (controls with known
plane coordinates, the lengths to measure, held-out check lengths, placement uncertainty and an
optional lens-distortion bound) for one image ref and returns a `plane_measurement`
AnalysisResult (`derived_measurement`, payload status `experimental`). Nothing is detected in
the image and no pixel is read: every point is the examiner's, in original pixels. Abstentions
carry fixed reason codes. Not audited as viewing: no exhibit content is returned.

Errors use the repository envelope with fixed codes; no value from the request is echoed.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from fastapi import Response
from pydantic import Field
from textstyle_core.photogrammetry import PHOTOGRAMMETRY_REVISION, MeasureError, measure_plane
from textstyle_core.schemas import CaseSnapshot, CoverageCount, EvidenceScope
from textstyle_core.schemas.artifacts import ArtifactRef
from textstyle_core.schemas.photogrammetry import (
    PLANE_MEASURE_FEATURE,
    PlaneMeasureDeclaration,
    PlaneMeasureResult,
)

from .audit import canonical, sha256_hex
from .case_manifest import resolve_ref
from .cases import CaseIdPath, Store, _get, cases_router
from .device_logs import check_pin
from .errors import ApiError, error_responses
from .routes import Svc
from .transport import _In, _Out


class PlaneMeasureRequest(_In):
    snapshot_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    image: ArtifactRef
    declaration: PlaneMeasureDeclaration


class CasePlaneMeasureResponse(_Out):
    """A `plane_measurement` result (experimental) on one image of the case snapshot."""

    snapshot: CaseSnapshot
    result: PlaneMeasureResult


def _status(payload: Any) -> tuple[str, tuple[str, ...]]:
    reasons: Counter[str] = Counter(payload.fit.reasons)
    for m in payload.measurements:
        reasons.update(m.reasons)
    if not payload.distortion_declared:
        reasons["lens_distortion_not_declared"] += 1
    if not any(c.status in ("agrees", "disagrees") for c in payload.checks):
        reasons["no_check_length"] += 1
    n_measured = sum(m.status == "measured" for m in payload.measurements)
    if payload.fit.status == "abstained" or (payload.measurements and n_measured == 0):
        status = "insufficient"
    else:
        status = "partial" if reasons else "ready"
    return status, tuple(sorted(reasons))


@cases_router.post(
    "/{case_id}/measure/plane",
    response_model=CasePlaneMeasureResponse,
    responses=error_responses(400, 404, 409, 422),
    summary="Measure lengths on one calibrated scene plane of an image (experimental)",
)
def measure_plane_route(
    case_id: CaseIdPath, body: PlaneMeasureRequest, response: Response, svc: Svc, store: Store
) -> CasePlaneMeasureResponse:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    snapshot = check_pin(case, body.snapshot_id)
    read = resolve_ref(svc, store, case, body.image)
    dims = read.exhibit.dimensions
    if read.exhibit.artifact_kind != "image" or dims is None or body.image.derivative is not None:
        raise ApiError(422, "not_an_image", "The reference names no image with known dimensions.")
    if body.image.locator.kind != "image" or body.image.locator.region is not None:
        raise ApiError(422, "whole_image_required", "Name the whole image (no region).")
    decl = body.declaration
    try:
        payload = measure_plane(decl, body.image, dims.width, dims.height)
    except MeasureError as e:
        raise ApiError(422, e.code, e.message) from None
    status, reasons = _status(payload)
    scope = EvidenceScope(
        case_id=case_id, snapshot_id=snapshot.snapshot_id, file_ids=(body.image.file_id,)
    )
    result = PlaneMeasureResult.seal(
        feature=PLANE_MEASURE_FEATURE,
        feature_revision=PHOTOGRAMMETRY_REVISION,
        case_id=case_id,
        snapshot_id=snapshot.snapshot_id,
        scope=scope,
        config_sha256=sha256_hex(
            canonical(
                {
                    "photogrammetry": PHOTOGRAMMETRY_REVISION,
                    "image": body.image.model_dump(mode="json"),
                    "declaration": decl.model_dump(mode="json"),
                }
            )
        ),
        status=status,
        reasons=reasons,
        observation_class="derived_measurement",
        coverage=(
            CoverageCount(name="controls", count=len(decl.controls), unit="points"),
            CoverageCount(
                name="lengths_measured",
                count=sum(m.status == "measured" for m in payload.measurements),
                unit="lengths",
                denominator=len(decl.measurements),
                denominator_name="lengths_declared",
            ),
            CoverageCount(
                name="checks_agreeing",
                count=sum(c.status == "agrees" for c in payload.checks),
                unit="checks",
                denominator=len(decl.checks),
                denominator_name="checks_declared",
            ),
        ),
        payload=payload,
    )
    return CasePlaneMeasureResponse(snapshot=snapshot, result=result)
