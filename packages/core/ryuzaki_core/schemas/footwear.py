"""Footwear impression review contracts (BT06, experimental examiner tooling).

The examiner declares an image exhibit as a questioned impression or a known reference, with
its lineage (the physical shoe for a reference, the scene item for a questioned impression,
the impression method and the capture). Format copies of one image are not declared again: they
are linked to their original through the ER09 declared-derivative mechanism (`derived_from`,
kind `copy`), and identical bytes are one image.

Each declared image gets a quality record: its pixel size, whether a scale is present (and, when
the examiner marks two points on it with their known separation, the pixels per millimetre),
the examiner's estimate of how much of the outsole is visible, and two deterministic, versioned
pixel measures in the examiner-marked impression region (a percentile contrast and a
Laplacian-to-intensity variance ratio for blur). Fixed screening limits turn these into explicit
`insufficient_coverage`, `low_quality` or `not_assessed` states; the limits are predeclared
screening constants, not validated thresholds.

A comparison puts one questioned image beside one examiner-chosen reference. The examiner marks
corresponding point pairs (a similarity or affine alignment is fitted from them only, with each
pair's residual) and corresponding regions with notes. A gallery-completeness note declares
which references exist and which designs and sizes are missing.

Nothing here retrieves, ranks, scores or proposes a reference, and nothing attributes an
impression to a shoe: every correspondence is the examiner's. Free text (shoe and design
labels, notes) stays in the case's own footwear storage; it never enters the audit trail.
"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import Field, model_validator

from .artifacts import ArtifactRef, ImageLocator, Point
from .evidence import AnalysisResult, _Frozen

FOOTWEAR_FEATURE = "footwear_review"
FOOTWEAR_PAYLOAD_VERSION: Literal["footwear-review-v1"] = "footwear-review-v1"
FOOTWEAR_ID_PATTERN = r"^[A-Za-z0-9_.-]{1,40}$"
LABEL_PATTERN = r"^[^\x00-\x1f\x7f]{1,60}$"
"""An examiner label (a shoe, a scene item, a design, a size): one line, at most 60 chars."""
NOTE_MAX = 500
PAIRS_MAX = 40
REGIONS_MAX = 40
GALLERY_ITEMS_MAX = 50
SCALE_LENGTH_MAX_MM = 2000.0

FootwearRole = Literal["questioned", "reference"]
ImpressionMethod = Literal[
    "scene_impression",
    "lift_gel",
    "lift_electrostatic",
    "lift_adhesive",
    "cast",
    "test_impression",
    "outsole_photograph",
    "other",
]
"""How the impression was made or recovered. A lift is a mirror image of the impression."""
CaptureMethod = Literal[
    "photograph_perpendicular",
    "photograph_oblique",
    "flatbed_scan",
    "screen_capture",
    "unknown",
]
"""How the image exhibit was captured from the impression or the shoe."""
FootwearSide = Literal["left", "right", "unknown"]


class Rect(_Frozen):
    """An axis-aligned rectangle on the original pixel grid (`x1`, `y1` exclusive)."""

    x0: int = Field(ge=0)
    y0: int = Field(ge=0)
    x1: int = Field(ge=1)
    y1: int = Field(ge=1)

    @model_validator(mode="after")
    def _check(self) -> Rect:
        if self.x1 <= self.x0 or self.y1 <= self.y0:
            raise ValueError("a rectangle has a positive width and height")
        return self

    def within(self, width: int, height: int) -> bool:
        return self.x1 <= width and self.y1 <= height


class ScaleMark(_Frozen):
    """Two points on a scale in the image and their known separation in millimetres."""

    start: Point
    end: Point
    length_mm: float = Field(gt=0, le=SCALE_LENGTH_MAX_MM)

    @model_validator(mode="after")
    def _check(self) -> ScaleMark:
        if self.start == self.end:
            raise ValueError("the scale points differ")
        return self


class FootwearImageDeclaration(_Frozen):
    """The examiner's declaration for one whole image exhibit."""

    image: ArtifactRef
    role: FootwearRole
    physical_shoe: str | None = Field(default=None, pattern=LABEL_PATTERN)
    """A reference's physical shoe (required for a reference; never on a questioned image,
    whose source is what is being examined)."""
    scene_item: str | None = Field(default=None, pattern=LABEL_PATTERN)
    """A questioned impression's scene item or lift label (questioned only)."""
    impression_method: ImpressionMethod
    capture: CaptureMethod
    design: str | None = Field(default=None, pattern=LABEL_PATTERN)
    """The outsole design label (required for a reference)."""
    size: str | None = Field(default=None, pattern=LABEL_PATTERN)
    """The reference shoe's size as labelled (reference only)."""
    side: FootwearSide = "unknown"
    scale_present: bool
    scale_mark: ScaleMark | None = None
    coverage_percent: int | None = Field(default=None, ge=0, le=100)
    """The examiner's estimate of the share of the outsole visible (None: not marked)."""
    impression_region: Rect | None = None
    """The examiner-marked impression region (None: the measures read the whole image)."""

    @model_validator(mode="after")
    def _check(self) -> FootwearImageDeclaration:
        loc = self.image.locator
        if not isinstance(loc, ImageLocator) or loc.region is not None or self.image.derivative:
            raise ValueError("a footwear declaration names a whole image")
        if self.role == "reference":
            if self.physical_shoe is None or self.design is None:
                raise ValueError("a reference names its physical shoe and design")
            if self.scene_item is not None:
                raise ValueError("a scene item belongs to a questioned impression")
        elif self.physical_shoe is not None or self.size is not None:
            raise ValueError("a questioned impression has no declared shoe or size")
        if self.scale_mark is not None and not self.scale_present:
            raise ValueError("a scale mark needs a scale in the image")
        return self


# -- quality ----------------------------------------------------------------------------------

QualityFlag = Literal[
    "coverage_not_marked",
    "insufficient_coverage",
    "low_contrast",
    "blurred",
    "scale_absent",
    "scale_not_marked",
    "measures_unavailable",
]
QualityState = Literal[
    "within_screening_limits", "low_quality", "insufficient_coverage", "not_assessed"
]
"""`insufficient_coverage`: the declared visible outsole is below the screening limit.
`low_quality`: the region's contrast or blur measure is below its limit. `not_assessed`: coverage
is not marked or the measures could not be read. `within_screening_limits`: none of these;
never a statement that the image suffices for any conclusion."""
MeasuresReason = Literal[
    "format_unsupported", "decode_failed", "source_unavailable", "region_too_small"
]


class QualityMethod(_Frozen):
    revision: str
    min_coverage_percent: int
    min_contrast: float
    min_sharpness: float
    min_region_side_px: int
    contrast: str
    sharpness: str


class ImageMeasures(_Frozen):
    status: Literal["measured", "unavailable"]
    reason: MeasuresReason | None = None
    region: Rect
    """The pixels measured: the marked impression region, or the whole image."""
    contrast: float | None = None
    sharpness: float | None = None

    @model_validator(mode="after")
    def _check(self) -> ImageMeasures:
        measured = self.status == "measured"
        if measured != (self.reason is None) or measured != (self.contrast is not None):
            raise ValueError("measured results carry values, unavailable ones a reason")
        return self


class QualityRecord(_Frozen):
    file_id: str
    width: int = Field(ge=1)
    height: int = Field(ge=1)
    scale_present: bool
    px_per_mm: float | None = None
    """From the examiner's scale mark only; never estimated."""
    ppi: float | None = None
    coverage_percent: int | None = None
    region_marked: bool
    measures: ImageMeasures
    flags: tuple[QualityFlag, ...]
    state: QualityState
    method: QualityMethod


# -- comparison -------------------------------------------------------------------------------

AlignModel = Literal["similarity", "affine"]
AlignReason = Literal["too_few_pairs", "coincident_points", "collinear_points", "reflection"]
"""Why no alignment was fitted: fewer pairs than the model needs (2 similarity, 3 affine); the
points of one image coincide; an affine fit's points lie close to a line; the affine fit
mirrors the reference (a lift is a mirror image: check the lineage)."""


class PointPair(_Frozen):
    pair_id: str = Field(pattern=FOOTWEAR_ID_PATTERN)
    questioned: Point
    reference: Point


class RegionPair(_Frozen):
    region_id: str = Field(pattern=FOOTWEAR_ID_PATTERN)
    questioned: Rect
    reference: Rect
    note: str = Field(default="", max_length=NOTE_MAX)


class FootwearComparison(_Frozen):
    """One questioned image beside one examiner-chosen reference, with the examiner's marks."""

    questioned: ArtifactRef
    reference: ArtifactRef
    model: AlignModel = "similarity"
    pairs: tuple[PointPair, ...] = Field(default=(), max_length=PAIRS_MAX)
    regions: tuple[RegionPair, ...] = Field(default=(), max_length=REGIONS_MAX)

    @model_validator(mode="after")
    def _check(self) -> FootwearComparison:
        if self.questioned.file_id == self.reference.file_id:
            raise ValueError("a comparison joins two images")
        if len({p.pair_id for p in self.pairs}) != len(self.pairs):
            raise ValueError("pair ids are unique")
        if len({r.region_id for r in self.regions}) != len(self.regions):
            raise ValueError("region ids are unique")
        return self


class PairResidual(_Frozen):
    pair_id: str
    dx: float
    dy: float
    distance: float


class Alignment(_Frozen):
    """The examiner's point pairs fitted as reference pixels -> questioned pixels.

    `matrix` is `(a, b, c, d, e, f)`: x' = a x + c y + e, y' = b x + d y + f (CSS order)."""

    status: Literal["aligned", "abstained"]
    reasons: tuple[AlignReason, ...] = ()
    model: AlignModel
    revision: str
    n_pairs: int = Field(ge=0)
    matrix: tuple[float, float, float, float, float, float] | None = None
    rotation_deg: float | None = None
    scale: float | None = None
    rms_px: float | None = None
    """Root-mean-square residual in questioned pixels; zero by construction at the minimum
    number of pairs (no redundancy to check)."""
    residual_dof: int | None = None
    residuals: tuple[PairResidual, ...] = ()
    expected_scale: float | None = None
    """The scale the two images' marked scales imply (questioned px/mm over reference px/mm)."""

    @model_validator(mode="after")
    def _check(self) -> Alignment:
        if (self.status == "aligned") != (self.matrix is not None):
            raise ValueError("an aligned result carries its matrix")
        if (self.status == "abstained") != bool(self.reasons):
            raise ValueError("an abstention says why")
        return self


# -- gallery ----------------------------------------------------------------------------------


class GalleryNoteDeclaration(_Frozen):
    """The examiner's statement of what the reference gallery lacks."""

    missing_designs: tuple[str, ...] = Field(default=(), max_length=GALLERY_ITEMS_MAX)
    missing_sizes: tuple[str, ...] = Field(default=(), max_length=GALLERY_ITEMS_MAX)
    note: str = Field(default="", max_length=NOTE_MAX)

    @model_validator(mode="after")
    def _check(self) -> GalleryNoteDeclaration:
        if not all(
            re.fullmatch(LABEL_PATTERN, x) for x in self.missing_designs + self.missing_sizes
        ):
            raise ValueError("each missing design or size is one label")
        return self


class GalleryReference(_Frozen):
    file_id: str
    physical_shoe: str
    design: str
    size: str | None
    side: FootwearSide
    copies: tuple[str, ...]


class GalleryState(_Frozen):
    references: tuple[GalleryReference, ...]
    n_physical_shoes: int
    designs: tuple[str, ...]
    sizes: tuple[str, ...]
    declared: GalleryNoteDeclaration | None
    declared_seq: int | None = None


# -- payload ----------------------------------------------------------------------------------


class FootwearImageState(_Frozen):
    declaration: FootwearImageDeclaration
    state: Literal["active", "stale"]
    """`stale`: the exhibit changed or left the case since the declaration."""
    declared_seq: int
    quality: QualityRecord | None = None
    copies: tuple[str, ...] = ()
    """Exhibits linked as format copies of this image."""


class FormatCopy(_Frozen):
    file_id: str
    source_file_id: str
    basis: Literal["examiner_declared", "identical_sha256"]
    declaration_id: str | None = None


class FootwearComparisonState(_Frozen):
    comparison_id: str
    comparison: FootwearComparison
    state: Literal["active", "stale"]
    saved_seq: int
    alignment: Alignment | None = None


class FootwearPayload(_Frozen):
    version: Literal["footwear-review-v1"] = FOOTWEAR_PAYLOAD_VERSION
    status: Literal["experimental"] = "experimental"
    images: tuple[FootwearImageState, ...]
    copies: tuple[FormatCopy, ...]
    comparisons: tuple[FootwearComparisonState, ...]
    gallery: GalleryState
    quality_method: QualityMethod
    limits: str


class FootwearResult(AnalysisResult):
    """`AnalysisResult` with the footwear review payload typed (same JSON and `result_id`)."""

    payload: FootwearPayload  # type: ignore[assignment]
