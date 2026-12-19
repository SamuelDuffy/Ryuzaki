# One image-metadata reader (RP07, RP08, RP11)

Base: `origin/rp11-combined-timeline` (RP11, PR #53) merged with `origin/main` (RP07 gallery,
RP08 locations, RP09 exhibits).

## The problem

Three lanes each read a PNG `eXIf` chunk their own way:

- RP07 (`image_preview.exif_capture_time`): the gallery's capture time.
- RP08 (`location_records.png_exif_gps`): the GPS IFD, wired into `image_png` without a
  version bump.
- RP11 (`artifact_times.image_time`): the row's and Timeline's time, read beside the reader.
  The manifest said `time: unsupported_by_reader` while the row showed a time.

There were three TIFF parsers with different bounds, CRC rules and error handling. There were
also two rules for an image time. RP07's test asserted that the E7 row was undated, while RP11
placed it.

## What was built

- **`packages/core/textstyle_core/ingest/image_metadata.py`** is the only EXIF/eXIf parser.
  - `read_image_metadata(data)` returns `ImageMetadata(time, gps)`.
  - **Chunk walk.** Every chunk up to the first `eXIf`, or up to IEND, must pass its CRC.
    `eXIf` is at most 64 KiB, and nothing is inflated.
  - **TIFF.** One parser handles both byte orders. Each IFD holds at most 512 entries. Every
    offset, count and value is bounds-checked. Pointers must be LONG or IFD with count 1.
  - **Time.** `TimeReading` has the status `read`, `absent` or `unreadable`, plus a
    `CaptureTime` holding the tag, wall time, offset, utc and the value as written.
  - **GPS.** RP08's `LocationReading`, unchanged.
  - **Statuses.** Time and GPS each have their own status. A chunk or TIFF header that does not
    read makes both `unreadable`.
- **`image_png` reader version 1 → 2** (`IMAGE_METADATA_VERSION`). The reader now states
  `time` and `location` from this reading:
  - `provided`;
  - `absent_in_source`;
  - `unknown`: present but unreadable. Also incomplete or out-of-range GPS coordinates.

  `ArtifactRead.image` and `ExhibitRead.image` carry the reading. The routes use it and never
  parse again.
- **The lanes now read the same object:**
  - **Rows and Timeline.** `artifacts_routes` places the time with `artifact_times.image_time`
    from the reading. The `reads=` exception in `_field_split` is gone.
  - **Gallery and detail (`previews._capture_time`).** They read `read.image.time`.
  - **Locations.** The route reads `read.image.gps`.
- **Removed:**
  - `image_preview.exif_capture_time`, `ExifTime` and its IFD and ASCII helpers;
  - `_Png.exif` and the preview's unbounded-walk flag;
  - `location_records.png_exif`, `_Tiff`, `png_exif_gps` and the GPS helpers;
  - the eXIf, TIFF and IFD code in `artifact_times`.

  `PNG_SIGNATURE` is defined once and re-exported under the old import paths.
- **Detail text.** `ImageView`'s Time line no longer says "not read / not placed". It states
  the row's status: placed by the recorded offset, assumed, absent or unreadable.

## Semantics kept

- **Explicit time only with an offset.** UTC is worked out only from the offset tag that
  matches the time tag: `OffsetTimeOriginal` for `DateTimeOriginal`, `OffsetTime` for
  `DateTime`. It is never borrowed from another tag, the GPS stamp or a zone.
- **Assumed otherwise, labelled.** A time with no offset is read as UTC and marked `assumed`
  (`zoneless_read_as_utc`). It is counted only under the assumed policy (RP11). The gallery
  still shows it as "no offset recorded" with no UTC (RP07).
- **GPS precision as stated.** RP08's reading is unchanged: the written DMS, accuracy, datum, GPS
  time (`utc_by_format`) and the exact conversions listed. The GPS time is never used as the
  capture time.
- **Nothing inferred.**
  - An unreadable `DateTimeOriginal` is `unreadable`; the reader does not fall back to
    `DateTime`.
  - A written offset that does not read makes the time `unreadable`. Before this, RP07 treated
    it as "no offset".
  - A broken chunk walk makes the metadata `unreadable`, not `absent`.

## Decisions

1. **`unreadable` maps to the manifest's `unknown`.** `FieldStatus` has no `unreadable`, and
   `schemas/artifacts.py` is a shared contract that was not edited. `unknown` ("not
   established") is the nearest status. The row carries the exact reason in
   `time_status: unreadable`.
2. **`DateTime` is used only when there is no `DateTimeOriginal`.** This is RP07's existing
   rule, now applied to rows as well, so the gallery and the row never disagree. The preview
   and detail label the tag (`EXIF DateTime`).
3. **The location view lists an image whose GPS IFD does not read** (`location: unknown`) as an
   unplotted point with its reason. Before this the manifest called it `absent_in_source` and
   it was hidden.
4. **Location CSV rows in the table** keep their time as written (`native_only`, RP08's
   decision). The merge of RP11 and RP08 crashed here: `entry["declaration"]` was a KeyError
   for `location_csv`. `record_time(..., fmt=None)` now keeps the time without placing it.

## Pinned values changed, and why

| Value | Old | New | Why |
| --- | --- | --- | --- |
| `READERS["image_png"].version` | `1` | `2` | The reader now reads time and location itself, so the same bytes give more fields. |
| Every image `parse_revision` (E7, E12, gallery fixtures) | reader v1 digest | reader v2 digest | Follows from the version. Old image refs, saved selections and kept previews get `revision_incompatible`, handled by the existing stale-snapshot paths. Previews are made again on first use (their id binds the parse revision). |
| `ARTIFACT_TIME_REVISION` | `1` | `2` | Placement changed: an image with `DateTime` and no `DateTimeOriginal` is now placed (by its own `OffsetTime`, or assumed). It is bound into the `config_sha256` of the timeline and artifact-coverage results. |
| `tests/test_artifact_schemas.py` revision test | compared against a hand-made reader v`2` | compared against the old v`1` | v2 is now the real reader; the test still checks that a version change moves the revision. |
| `tests/w1_g_api/test_previews.py` E7 row assertion | `timestamp is None`, `not_read` | `explicit`, same UTC as the capture time | RP07's assertion was written before RP11. The row and the preview now read the same reading. |

No committed fixture, expected file or e2e spec pins an image parse revision or derivative id;
they are all computed when the tests run. `expected.json` values (E7 UTC, E12 GPS) are
unchanged.

## Tests

- **`tests/test_image_metadata.py`** (30 tests): the parser suite. Each case runs on
  little-endian and big-endian TIFF.
  - explicit, offset-less and `DateTime`-only times;
  - an offset tag that is never borrowed;
  - unreadable values that never fall back;
  - missing tags;
  - GPS as stated, GPS with nothing stated, and GPS problems (incomplete, out of range, bad
    minutes, zero denominator, bad reference, wrong type, zero accuracy);
  - time and location read independently;
  - malformed chunks: bad CRC, truncation, no IEND, oversized eXIf, not a PNG, damaged IDAT;
  - malformed TIFF: bad magic, IFD past the end or inside the header, too many entries, value
    pointer past the end, wrong pointer type, non-ASCII;
  - the reader's field table.
- **`tests/w1_g_api/test_image_metadata_consistency.py`** (2 tests). On E7 plus six built PNGs,
  for time, location and dimensions, the manifest status equals the row's
  provided/missing/unsupported state.
  - **Time.** The row's time status matches, the gallery has a capture time exactly when the
    time is provided, and explicit ⇔ offset recorded, with the same UTC.
  - **Location.** The location view lists a point exactly when the image has a GPS IFD, and
    plots it exactly when the location is provided.
  - **Timeline.** `locate` counts exactly the rows the table places.
- **Kept, adapted to the one reader:**
  - RP07: `tests/test_image_preview.py`, `tests/w1_g_api/test_previews.py`;
  - RP08: `tests/w1_g_api/test_locations.py`. The damaged-GPS test now keeps the chunk CRC
    valid, so it damages only the GPS IFD;
  - RP11: `tests/w1_g_api/test_timeline_mixed.py`, `tests/w1_g_api/test_artifacts_routes.py`.
- **Playwright** (`--workers=2`, ports 6400/6410): the gallery, locations, timeline-mixed and
  artifacts specs, plus the regression set. The 8 specs, 18 live tests, all passed (the mocked project the live one depends on also ran: 166 passed in total).

## Known limits

- PNG `eXIf` only. JPEG EXIF waits for a JPEG reader, which can call `read_image_metadata`'s
  TIFF part.
- `SubSecTime*`, altitude, bearing and DOP are not read.
- `FieldStatus` cannot say `unreadable`. A contract change, outside this lane, would let the
  manifest say it directly.

## For Codex evaluation

Nothing statistical. Worth checking: the parser against real-world TIFF layouts, such as values
in the offset field, MakerNote pointers and duplicate tags (the first one is kept).
