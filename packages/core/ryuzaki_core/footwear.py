"""Footwear impression review (BT06, experimental): image quality measures and point-pair
alignment. numpy only; the PNG decoder is the stdlib one of the RP07 previews.

Quality measures (revision `FOOTWEAR_REVISION`), on the luminance (0.299 R + 0.587 G + 0.114 B,
alpha composited on white, scaled to 0..1) of the examiner-marked impression region, or of the
whole image when no region is marked:
- contrast: the 95th minus the 5th percentile (linear interpolation);
- sharpness: the variance of the 4-neighbour Laplacian over the variance of the luminance
  (0 for a flat region). Blur lowers it; it also falls with magnification, so it is a screening
  measure, never a comparison across captures.
Both are rounded to 4 decimals. JPEG and other formats have no stdlib decoder: their measures
are `unavailable` (`format_unsupported`), never guessed.

The screening limits are predeclared constants. The coverage limit (30%) follows the BT06
research protocol's usable-area gate; the contrast and sharpness limits were set on the
synthetic fixtures only. None is validated on casework.

Alignment fits the examiner's point pairs (reference pixel -> questioned pixel) by least
squares: a similarity (rotation, uniform scale, translation; at least 2 pairs, no reflection)
or an affine map (at least 3 pairs, not collinear; a reflecting fit abstains). It reports each
pair's residual. It is a registration of the examiner's marks, never a match score.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

import numpy as np
from numpy.typing import NDArray

from .ingest.image_preview import _CHANNELS, PreviewError, _chunks, _inflate, _unfilter
from .schemas.footwear import (
    Alignment,
    AlignModel,
    AlignReason,
    FootwearImageDeclaration,
    ImageMeasures,
    PairResidual,
    PointPair,
    QualityFlag,
    QualityMethod,
    QualityRecord,
    QualityState,
    Rect,
    ScaleMark,
)

FOOTWEAR_REVISION = "bt06-footwear-1"
MIN_COVERAGE_PERCENT = 30
MIN_CONTRAST = 0.2
MIN_SHARPNESS = 1.0
MIN_REGION_SIDE_PX = 8
COLLINEAR_RATIO = 0.05
"""An affine fit needs the points' smaller spread at least this share of the larger one."""
MM_PER_INCH = 25.4

QUALITY_METHOD = QualityMethod(
    revision=FOOTWEAR_REVISION,
    min_coverage_percent=MIN_COVERAGE_PERCENT,
    min_contrast=MIN_CONTRAST,
    min_sharpness=MIN_SHARPNESS,
    min_region_side_px=MIN_REGION_SIDE_PX,
    contrast="p95 - p5 of luminance (0..1) in the region",
    sharpness="var(4-neighbour Laplacian) / var(luminance) in the region",
)


class MeasureUnavailable(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


# -- decoding ---------------------------------------------------------------------------------


def _samples(rows: list[bytearray], width: int, depth: int, channels: int) -> NDArray[np.int64]:
    """Unfiltered rows as (height, width, channels) integer samples at their own depth."""
    buf = np.frombuffer(b"".join(bytes(r) for r in rows), dtype=np.uint8).reshape(len(rows), -1)
    if depth == 8:
        return buf[:, : width * channels].reshape(len(rows), width, channels).astype(np.int64)
    if depth == 16:
        wide = buf[:, : width * channels * 2].reshape(len(rows), width, channels, 2)
        return (wide[..., 0].astype(np.int64) << 8) | wide[..., 1]
    bits = np.unpackbits(buf, axis=1)[:, : width * depth].reshape(len(rows), width, depth)
    weights = 1 << np.arange(depth - 1, -1, -1)
    return (bits.astype(np.int64) @ weights)[..., None]


def luminance(png: bytes) -> NDArray[np.float64]:
    """The image's luminance in 0..1 (raises `MeasureUnavailable`)."""
    try:
        p = _chunks(png)
        if p.interlace:
            raise MeasureUnavailable("format_unsupported")
        channels = _CHANNELS[p.colour]
        bits = channels * p.depth
        stride = (p.width * bits + 7) // 8
        rows = _unfilter(
            _inflate(p.idat, p.height * (stride + 1)), p.height, stride, max(1, bits // 8)
        )
    except PreviewError as e:
        raise MeasureUnavailable(
            "format_unsupported" if e.code == "format_unsupported" else "decode_failed"
        ) from None
    s = _samples(rows, p.width, p.depth, channels).astype(np.float64) / ((1 << p.depth) - 1)
    if p.colour == 3:
        pal = np.frombuffer(p.palette, dtype=np.uint8).reshape(-1, 3).astype(np.float64) / 255
        idx = (s[..., 0] * ((1 << p.depth) - 1)).astype(np.int64)
        if idx.max() >= len(pal):
            raise MeasureUnavailable("decode_failed")
        s = pal[idx]
    if p.colour in (4, 6):
        alpha = s[..., -1:]
        s = s[..., :-1] * alpha + (1 - alpha)
    if s.shape[-1] == 1:
        return np.asarray(s[..., 0], dtype=np.float64)
    out = 0.299 * s[..., 0] + 0.587 * s[..., 1] + 0.114 * s[..., 2]
    return np.asarray(out, dtype=np.float64)


# -- quality ----------------------------------------------------------------------------------


def measure(gray: NDArray[np.float64], region: Rect) -> tuple[float, float]:
    """(contrast, sharpness) of the region (raises `MeasureUnavailable`)."""
    g = gray[region.y0 : region.y1, region.x0 : region.x1]
    if min(g.shape) < MIN_REGION_SIDE_PX:
        raise MeasureUnavailable("region_too_small")
    lo, hi = np.percentile(g, [5, 95])
    lap = 4 * g[1:-1, 1:-1] - g[:-2, 1:-1] - g[2:, 1:-1] - g[1:-1, :-2] - g[1:-1, 2:]
    var = float(g.var())
    sharp = float(lap.var()) / var if var > 1e-12 else 0.0
    return round(float(hi - lo), 4), round(sharp, 4)


def image_measures(
    png: bytes | None, region: Rect, unavailable: str | None = None
) -> ImageMeasures:
    """The measures of one image's region, or why they are unavailable."""
    if png is None:
        return ImageMeasures(
            status="unavailable", reason=unavailable or "source_unavailable", region=region
        )
    try:
        contrast, sharp = measure(luminance(png), region)
    except MeasureUnavailable as e:
        return ImageMeasures(status="unavailable", reason=e.code, region=region)
    return ImageMeasures(status="measured", region=region, contrast=contrast, sharpness=sharp)


def px_per_mm(mark: ScaleMark) -> float:
    d = math.hypot(mark.end.x - mark.start.x, mark.end.y - mark.start.y)
    return d / mark.length_mm


def quality_record(
    decl: FootwearImageDeclaration, width: int, height: int, measures: ImageMeasures
) -> QualityRecord:
    flags: list[QualityFlag] = []
    cov = decl.coverage_percent
    if cov is None:
        flags.append("coverage_not_marked")
    elif cov < MIN_COVERAGE_PERCENT:
        flags.append("insufficient_coverage")
    if measures.status != "measured":
        flags.append("measures_unavailable")
    else:
        if (measures.contrast or 0.0) < MIN_CONTRAST:
            flags.append("low_contrast")
        if (measures.sharpness or 0.0) < MIN_SHARPNESS:
            flags.append("blurred")
    if not decl.scale_present:
        flags.append("scale_absent")
    elif decl.scale_mark is None:
        flags.append("scale_not_marked")
    state: QualityState
    if "insufficient_coverage" in flags:
        state = "insufficient_coverage"
    elif "low_contrast" in flags or "blurred" in flags:
        state = "low_quality"
    elif "coverage_not_marked" in flags or "measures_unavailable" in flags:
        state = "not_assessed"
    else:
        state = "within_screening_limits"
    ppmm = px_per_mm(decl.scale_mark) if decl.scale_mark else None
    return QualityRecord(
        file_id=decl.image.file_id,
        width=width,
        height=height,
        scale_present=decl.scale_present,
        px_per_mm=round(ppmm, 4) if ppmm else None,
        ppi=round(ppmm * MM_PER_INCH, 1) if ppmm else None,
        coverage_percent=cov,
        region_marked=decl.impression_region is not None,
        measures=measures,
        flags=tuple(flags),
        state=state,
        method=QUALITY_METHOD,
    )


# -- alignment --------------------------------------------------------------------------------


def _abstain(model: AlignModel, n: int, reason: AlignReason) -> Alignment:
    return Alignment(
        status="abstained", reasons=(reason,), model=model, revision=FOOTWEAR_REVISION, n_pairs=n
    )


def _spread(p: NDArray[np.float64]) -> NDArray[np.float64]:
    return np.linalg.svd(p - p.mean(axis=0), compute_uv=False)


def fit(
    r: NDArray[np.float64], q: NDArray[np.float64], model: AlignModel
) -> NDArray[np.float64] | AlignReason:
    """The 2x3 map from reference points `r` to questioned points `q`, or why there is none."""
    need = 2 if model == "similarity" else 3
    if len(r) < need:
        return "too_few_pairs"
    sr, sq = _spread(r), _spread(q)
    if sr[0] < 1 or sq[0] < 1:
        return "coincident_points"
    if model == "similarity":
        rc, qc = r - r.mean(axis=0), q - q.mean(axis=0)
        z = rc[:, 0] + 1j * rc[:, 1]
        w = qc[:, 0] + 1j * qc[:, 1]
        c = np.vdot(z, w) / np.vdot(z, z).real
        m = np.array([[c.real, -c.imag], [c.imag, c.real]])
        t = q.mean(axis=0) - m @ r.mean(axis=0)
        return np.column_stack([m, t])
    if sr[1] < COLLINEAR_RATIO * sr[0] or sq[1] < COLLINEAR_RATIO * sq[0]:
        return "collinear_points"
    a = np.column_stack([r, np.ones(len(r))])
    sol, *_ = np.linalg.lstsq(a, q, rcond=None)
    m = sol.T
    if np.linalg.det(m[:, :2]) <= 0:
        return "reflection"
    return np.asarray(m, dtype=np.float64)


def align(
    pairs: Sequence[PointPair], model: AlignModel, expected_scale: float | None = None
) -> Alignment:
    n = len(pairs)
    r = np.array([[p.reference.x, p.reference.y] for p in pairs], dtype=np.float64).reshape(-1, 2)
    q = np.array([[p.questioned.x, p.questioned.y] for p in pairs], dtype=np.float64).reshape(-1, 2)
    m = fit(r, q, model)
    if isinstance(m, str):
        return _abstain(model, n, m)
    pred = r @ m[:, :2].T + m[:, 2]
    d = pred - q
    dist = np.hypot(d[:, 0], d[:, 1])
    lin = m[:, :2]
    params = 4 if model == "similarity" else 6
    return Alignment(
        status="aligned",
        model=model,
        revision=FOOTWEAR_REVISION,
        n_pairs=n,
        matrix=tuple(
            round(float(v), 6)
            for v in (lin[0, 0], lin[1, 0], lin[0, 1], lin[1, 1], m[0, 2], m[1, 2])
        ),
        rotation_deg=round(math.degrees(math.atan2(lin[1, 0], lin[0, 0])), 4),
        scale=round(math.sqrt(abs(float(np.linalg.det(lin)))), 6),
        rms_px=round(float(np.sqrt((dist**2).mean())), 4),
        residual_dof=2 * n - params,
        residuals=tuple(
            PairResidual(
                pair_id=p.pair_id,
                dx=round(float(d[i, 0]), 4),
                dy=round(float(d[i, 1]), 4),
                distance=round(float(dist[i]), 4),
            )
            for i, p in enumerate(pairs)
        ),
        expected_scale=round(expected_scale, 6) if expected_scale else None,
    )
