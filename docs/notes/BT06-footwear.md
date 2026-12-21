# BT06: footwear comparison (experimental examiner tooling)

Analysis > Multimedia examination > **Footwear comparison** (`#media?mt=footwear`, key 6).
HANDOFF.md "Build now" for BT06: image quality and candidate review with source regions,
insufficient-coverage states and gallery-completeness notes. Everything in "Withhold" stays out:
there is no retrieval, ranking, candidate list, score or source attribution anywhere in the case.

## Unmet gate (from HANDOFF.md)

Footwear source attribution and case retrieval claims are withheld until physical-shoe and
impression lineage is verified, format copies are deduplicated, and a held-out
same-design / absent-gallery study with quality strata and independent shoe uncertainty exists.
The quality screening limits below are not validated on casework either. The tool's outlined
EXPERIMENTAL notice says: "Examiner-marked comparison only: no retrieval, ranking or source
attribution, and the quality limits are not validated on casework."

## What was built

- **Contracts** (new module `packages/core/ryuzaki_core/schemas/footwear.py`; no existing schema
  edited): `FootwearImageDeclaration` (whole image ref, role `questioned` / `reference`, physical
  shoe (reference only, required), scene item (questioned only), impression method, capture,
  design, size (reference only), side, scale present, optional `ScaleMark`, coverage percent,
  impression `Rect`), `QualityRecord`, `FootwearComparison` (point pairs, region pairs with
  notes, `similarity` / `affine`), `Alignment`, `GalleryNoteDeclaration`, `FootwearPayload`,
  `FootwearResult` (AnalysisResult `footwear_review`, `derived_measurement`).
- **Core** (`packages/core/ryuzaki_core/footwear.py`, numpy only; PNG decoding reuses the RP07
  stdlib decoder). Revision `bt06-footwear-1`:
  - luminance 0.299R + 0.587G + 0.114B (alpha on white), in the marked region or the whole image;
  - contrast = p95 - p5; blur measure = var(4-neighbour Laplacian) / var(luminance); 4 decimals;
  - states: `insufficient_coverage` (declared coverage < 30%, the BT06 protocol's usable-area
    gate), `low_quality` (contrast < 0.2 or blur measure < 1.0), `not_assessed` (coverage not
    marked, or measures unavailable), else `within_screening_limits` (never "sufficient").
    Flags also record `scale_absent` / `scale_not_marked`. The contrast and blur limits were set
    on the synthetic fixtures only.
  - resolution: px/mm and ppi from the examiner's scale mark only, never estimated.
  - alignment: least squares from the examiner's pairs, reference px -> questioned px; similarity
    (closed form, >= 2 pairs, no reflection) or affine (>= 3, not collinear, a reflecting fit
    abstains `reflection`: a lift is a mirror image). Per-pair residuals, RMS, redundant degrees
    of freedom, and the scale the two scale marks imply, side by side with the fitted one.
- **API** (`apps/api/ryuzaki_api/footwear.py`, one import line in `app.py`):
  `GET /footwear`, `PUT /footwear/images/{file_id}`, `DELETE /footwear/images/{file_id}`,
  `PUT /footwear/comparisons`, `DELETE /footwear/comparisons/{comparison_id}`,
  `PUT /footwear/gallery`. Storage `<case>/footwear.json`; writes audited
  (`footwear_image_declared`, `..._withdrawn`, `footwear_comparison_saved`, `..._removed`,
  `footwear_gallery_declared`) with ids, roles and codes only; labels and notes never enter the
  trail or logs. Declarations bind the image revision; a changed or removed exhibit makes them
  `stale` (no quality, no alignment). Pixel measures read the original bytes inside the request
  only (cached by hash and region); no pixel is returned, so not a view.
- **Format copies**: linked through the ER09 declared-derivative mechanism
  (`POST /dependencies/declarations`, `derived_kind: copy`), plus identical bytes. A copy cannot
  be declared (422 `format_copy`); the gallery lists copies under their original.
- **UI** (`apps/web/components/case/media/footwear/`): Declaration form with an image viewer to
  mark the impression region and scale endpoints, "Link as format copy"; Image quality facts and
  flags; Comparison: the reference is chosen by the examiner from every declared reference in
  exhibit order (URL key `fwr`), both images opened through the audited content route,
  synchronized zoom and pan (toggle), point-pair and region-pair marking on the original pixel
  grid as the BT04 measure layer, notes per region, Save and align, overlay of the aligned
  reference with opacity; Reference gallery table and the completeness form. Registry: the media
  module's summary, gate and `stateKeys`, plus a `within` entry `footwear`.
- **ER07**: all six routes are classified in `tests/w1_g_api/test_review_sessions.py` and refused
  during a review session (the default).
- Settings > Methods and validation: **not built** (optional in the brief). Codex's footwear
  results are not on main and the case must not show them; a research view needs a committed
  run or a reader of Codex's files with its controls, which this lane did not add.

## Supported inputs

Whole image exhibits. Pixel measures: non-interlaced PNG (any colour type and depth) within the
RP07 decode bounds (8192 px side, 4 Mpx). JPEG, TIFF and others are declared and compared
normally, but their measures are `unavailable` (`format_unsupported`) and the state is
`not_assessed`.

## Fixtures

`scripts/make_footwear.py` -> `tests/fixtures/synthetic_only/footwear/` (stored-deflate PNGs,
byte-stable): E1 questioned partial (known similarity, scale 0.8), E2 reference S1, E3 RGB format
copy of E2, E4 reference S2, E5 blurred low-contrast questioned; `expected.json` holds the true
transform, scale-bar endpoints, landmark pairs and the gallery. Planted tread maps, not
footwear.

## Tests

- `uv run pytest tests/test_footwear.py`: fixtures current; exact recovery of known similarity,
  affine (shear) transforms; the fixture's transform from rounded landmarks; abstentions
  (too few, coincident, collinear, reflection); quality states (within limits, low quality,
  insufficient coverage, not assessed, JPEG unavailable, region too small); a copy reads the same
  pixels; declaration and comparison rules.
- `uv run pytest tests/w1_g_api/test_footwear_api.py`: declarations, format copy refusal,
  quality states, gallery, alignment against the known transform, refusals, stale after removal,
  no retrieval/ranking/candidate routes or payload fields, sentinels absent from audit and logs.
- `tests/w1_g_api/test_review_sessions.py` (ER07 classification).
- `E2E_PORT=8650 E2E_API_PORT=8660 npx playwright test e2e/case-footwear.spec.ts` (live API).

## Known limits

- The blur measure falls with magnification; it screens one capture, never compares captures.
- Synchronized views share zoom and pan in screen terms; they do not follow the alignment.
- One comparison per questioned/reference pair (saving again replaces it).
- The alignment is a 2-D map of the examiner's marks: no perspective correction, no distortion
  model; an oblique capture shows up only as residuals.
- The tool shortcut is 6 (the audio lane may take 5).
