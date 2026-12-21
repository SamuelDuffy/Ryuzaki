# Wave 7 gap 4: video structure and authenticity review (experimental)

Plan row: `docs/roadmap/competitor-gaps.md`, "4 · Video structure and authenticity review".
Extends BT02 (`docs/notes/BT02.md`). Everything here is EXPERIMENTAL and labelled so. The output
consists of observations about the container. It makes no edit, tampering or authenticity verdict.

## What was built

- **Reader** `packages/core/ryuzaki_core/ingest/mp4_structure.py` (`MP4_STRUCTURE_VERSION = "1"`,
  pure Python, standard library only). It reuses BT02's box walk and timing map. No frame is decoded.
  - **Box layout:** every top-level and movie-tree box, with its path (`moov/trak[1]/mdia/...`,
    trak index = stream index), byte offset, size and header size, up to 400 boxes.
  - **Container facts:** `ftyp` major and minor brand and compatible brands. Whether `moov` comes
    before or after `mdat`, the number of `mdat` boxes, `free`/`skip` boxes and whether the file is
    fragmented. From `mvhd`: timescale, duration, and creation and modification times as raw counts
    since 1904. Each time also has a calendar reading **with no zone**, because the format does not
    state one. These times are never placed on UTC or in the Timeline.
  - **Track facts:** `tkhd` (enabled flag, duration, presentation size) and `mdhd` (timescale,
    duration, language). Every `stsd` entry with its codec code, its size and its configuration box.
    `avcC` and `hvcC` are parsed for profile, level and NAL length size. Samples per description,
    from `stsc`'s description index. The byte range of the coded samples.
  - **Corrupt tracks fail clearly.** The track is `failed` and has no positions, explanations or
    candidates when:
    - a coded sample lies outside the file;
    - the chunk tables place fewer samples than `stsz` lists;
    - the size, chunk or offset tables are missing;
    - a sample names a description that does not exist;
    - no description exists;
    - or BT02's table reasons apply.

    Fixed codes: `TrackFailure` in `schemas/video_structure.py`.
  - **Codec and framing warnings, read without decoding:**
    - `codec_config_missing` and `codec_config_malformed`.
    - `codec_not_inspected` (a note: a video codec other than AVC or HEVC).
    - `multiple_sample_descriptions` (a note).
    - `nal_length_mismatch`: the AVC/HEVC length prefixes do not add up to the sample size.
    - `sync_flag_disagrees`: `stss` disagrees with the IDR (AVC type 5) or IRAP (HEVC 16–23) NAL
      types.
    - `zero_size_sample`, `samples_overlap` (across all tracks), `sample_outside_mdat` and
      `decode_delta_zero`.

    Each warning gives its count, the first decode index and the first byte offset.
  - **Timestamp discontinuities** (closed kinds):
    - `long_interval` and `empty_edit`, BT02's gaps under the same predeclared `GAP_FACTOR = 2`;
    - `edit_boundary`: two consecutive media edits whose media time does not continue. The length
      is the media jump, exact;
    - `sample_description_change`: consecutive samples in decode order use different `stsd`
      entries.

    Each one gives the frames before and after it: display and decode index, PTS in the stream's
    time base, exact seconds, byte offset and size, plus its locator key `v<stream>.<pts>`. Each
    also lists its alternate explanations (a closed list per kind, none preferred; see
    `EXPLANATIONS`). The PTS and locators come only from an **available** BT02 map. A description
    change in a readable track with an unavailable map is still listed, without PTS. Withheld
    streams say why (`track_failed`, `timing_map_unavailable`, `timing_map_ambiguous`).
- **BT02 change** (`mp4_timing.py`, `MP4_TIMING_VERSION` 1 → 2): a track whose tables can't place
  every coded sample inside the file is now `unavailable` (`track_tables_malformed`, an existing
  code). Before, its map was `available` but no digests could be computed. Its frame locators no
  longer resolve. The version bump changes the parse revision of existing MP4 exhibits, so
  older frame refs become stale. That is the designed behaviour for a reader whose meaning changed.
  `sample_positions()` is now shared.
- **Route** `POST /v1/cases/{case_id}/exhibits/{file_id}/video-structure`
  (`apps/api/ryuzaki_api/video_structure.py`, one import line in `app.py`). It returns a
  `video_structure` AnalysisResult with these properties:
  - `derived_measurement`, payload `experimental`, bound to the case snapshot, `no-store`;
  - metadata only: no sample bytes and no filename;
  - status `ready`, or `partial` (`track_*` and `candidates_*` reasons), or `insufficient`
    (`no_readable_video_track`);
  - errors: 404 `exhibit_not_found`, 422 `not_video_exhibit`, 409 `source_unavailable` /
    `snapshot_changed`.

  It is classified as refused during a review session (ER07 test list).
- **Original bytes preserved.** The payload's `original` gives the SHA-256 and the byte count. It
  states that the reading used the bytes kept at intake, checked against that hash, read-only.
  `POST /artifacts/content` now also returns an MP4 video's original bytes. It requires the whole
  locator. It returns `video/mp4` only when the bytes parse as MP4 with a video track. The request
  is recorded as `content_viewed`, kind `artifact_video`, before the bytes are sent (new audit kind
  in `transport.py`; `caseHistory.ts` gives it the text "Saved the original video bytes"). The UI's
  "Save original" downloads them unchanged.
- **UI**: Analysis > Multimedia examination > Video timing. Below the timing map is a "Structure"
  section (`components/case/media/VideoStructure.tsx`, `lib/videoStructure.ts`,
  `lib/api/videoStructure.ts`). It has these panels:
  - Original bytes (Save original);
  - Container;
  - Tracks;
  - Codec and framing warnings;
  - Timestamp discontinuities.

  Selecting a discontinuity (URL key `vc`) opens a panel with these parts:
  - the frames before and after it, with PTS and byte offsets;
  - its exact length;
  - its frame locator, checked live through `/artifacts/resolve`;
  - its alternate explanations;
  - the sentence "not a finding that the file was edited, and no verdict on its authenticity";
  - **Open in Timeline**.

  The box layout is in a collapsed details table. Every table is a `DataTable`. There is no new
  navigation.
- **Timeline link.** The link opens `#timeline` scoped to the exhibit and selects it
  (`x = E<n>.<rev>.w`). It also passes `vf=<stream>.<pts>.<den>`. The Timeline's "In the timeline"
  inspector section shows "Video frame: stream s, PTS p at 1/den (… s of media time, not a clock
  time)". It does not bucket the frame: a PTS is media time and is not placed on a clock.

## Fixtures and oracle

`scripts/make_video_structure.py` writes `tests/fixtures/synthetic_only/video_structure/`. It uses
the BT02 writer's `box`/`full` primitives and shares no code with the reader. `expected.json` is
written by hand. The sample byte offsets in it are the writer's own record of where it placed each
sample.

| Exhibit | Scenario | Expected |
| --- | --- | --- |
| E1 avc-original | audio + AVC 1/30000, 8 frames, `avcC`, creation time set | clean: no warning, no candidate; created "2027-08-01 21:20:00, zone not stated" |
| E2 avc-remux | E1's coded samples (same bytes) at 1/90000, `moov` after `mdat`, brand mp42; declared transcode of E1 | same digests, `moov_before_mdat` false, PTS 3003·k |
| E3 avc-vfr-gap | VFR, one frame shown 5005 | `long_interval` display 6 → 7, PTS 7007–12012, 1001/6000 s |
| E4 codec-change | two `stsd` entries (64×48 p66, 128×96 p100) in two chunks | `sample_description_change` decode 3 → 4, PTS 4004, `avc1#1 -> avc1#2`; note `multiple_sample_descriptions` |
| E5 two-edits | empty edit 0.1 s, media edits that skip media frames 4–5 | `empty_edit` 0–3000; `edit_boundary` display 3 (PTS 6000) → display 4 = decode 6 (PTS 7000), jump 1/15 s |
| E6 corrupt-track | video chunk offset past EOF | video `failed` `sample_outside_file`, BT02 `track_tables_malformed`, candidates withheld `track_failed`; audio readable |
| E7 framing-warnings | a NAL prefix overrun at decode 2; sync flags disagree at decode 3 and 5 | `nal_length_mismatch` (1, first 2), `sync_flag_disagrees` (2, first 3) |

Tests:
- `tests/bt02_video_timing/test_mp4_structure.py` (core, 31). Covers generator reproducibility,
  the oracle, exact frame and PTS resolution for the original, remux and VFR fixtures, byte
  offsets, chunk-table-short, missing config, overlap, and the bytes left unchanged.
- `tests/w1_g_api/test_video_structure_api.py` (API, 4). Covers status and reasons, locators that
  resolve while PTS ±1 does not, the original bytes returned byte-identical and audited, a frame
  ref refused, and snapshot errors.
- `apps/web/e2e/case-video-structure.spec.ts` (2, live API).

Commands:

```
uv run pytest tests/bt02_video_timing tests/w1_g_api/test_video_structure_api.py
cd apps/web && E2E_PORT=2607 npx playwright test --project=chromium-live --no-deps e2e/case-video-structure.spec.ts
```

## Decisions

- **No verdict anywhere.** Each candidate kind has a closed list of ordinary explanations. Removal
  or trimming is listed among them, alongside capture and muxer causes, and nothing ranks them.
  The notice says so.
- **Candidates need an available map for positions.** An ambiguous or unavailable map withholds
  long intervals and edit boundaries, as BT02 does.
- **mvhd times stay native.** There is no UTC placement and no Timeline bucket.
- **The "decode warnings" are framing-level.** No decoder is pinned in this repo, so no picture or
  slice is decoded. That would need a pinned FFmpeg (see below).

## Known limits

- MP4/ISO-BMFF only, unfragmented (fragmented files: BT02's `fragmented_unsupported`). Only
  `avcC`/`hvcC` are parsed. Other configuration boxes (`esds`, `av1C`, `vpcC`) are named but not
  parsed, and other video codecs get the `codec_not_inspected` note.
- No slice or picture decoding. Decode errors inside a correct-length NAL unit are not seen.
- The sync check reads NAL types only. Open-GOP CRA/BLA frames count as IRAP, as HEVC defines them.
- Files are read in memory and the reading is recomputed on each request.
- An edit boundary is found from the edit list only. A splice that re-wrote clean tables shows
  nothing here.

## Needs Codex evaluation (authorized real files only)

- Agreement of the box layout, `avcC`/`hvcC` profile and level, and the NAL framing checks with a
  pinned ffprobe (`-show_streams -show_packets`) on phone, dashcam, body-worn and CCTV exports.
- How often `sync_flag_disagrees` and `nal_length_mismatch` occur in unedited camera originals,
  per device family. This is their false-alarm base rate, which is not known.
- How often edit boundaries and description changes occur in originals versus common re-shares
  and NLE exports. This is needed before the review can say anything about frequency.
