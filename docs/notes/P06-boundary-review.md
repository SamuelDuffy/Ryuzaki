# P06: Author boundaries (examiner review) and the Multiple authors research view

Roadmap: [06-multiple-authors.md](../roadmap/06-multiple-authors.md). HANDOFF lane: Phase 06,
"Build now" column only. Branch `p06-boundary-review`.

## Unmet gate (HANDOFF "Withhold")

No multi-author case conclusion. The withheld evidence is writer- and source-disjoint paragraph
and chat cohorts with independently known boundaries, same-writer register and topic changes,
and short intrusions, measured for boundary localization, false alerts per document, grouping
and abstention. Codex's pilot is a reused sentence-level PAN training release. Its pooled F1 is
below the roadmap's .70 target, and on the medium slice the contextual model falls below the
all-boundary control. So **no model boundary prediction appears in a case**. The case module
records examiner observations only.

## (A) Analysis > Author boundaries (EXPERIMENTAL, examiner-only)

- **Contracts**: `packages/core/ryuzaki_core/schemas/boundary_review.py` is a new module, and
  no existing contract was changed.
  - `BoundaryMark` is two adjacent `MessageRef`s with a basis and a reason.
  - `StyleGroup` is a label from "Style A" to "Style Z", two or more member segments named by
    their first message, and a reason.
  - `BoundaryMarks` and `StyleGroups` are the two saved records.
  - `BoundarySequence` is the view.
  - Every record carries `observation_class: examiner_assertion` and `claim_enabled: false`.
- **Computation** (`ryuzaki_core/boundary_review.py`): pure and deterministic, with no text in
  the output.
  - Units are one account's messages of its exhibit. They are ordered by UTC, then source
    ordinal.
  - Undated messages, assumed times (unless the scope includes them) and scoring-ineligible
    messages are excluded and counted by code.
  - Tokens are counted with `regex-v1` after core `classify`.
  - Gaps longer than 90 days are flagged as coverage breaks, not boundaries. Same-time
    neighbours are flagged.
- **Segmentation and grouping are separate.**
  - Segments come only from marks that are `ok`, meaning their two messages are still adjacent
    units. Other marks are `stale` and are kept, not moved.
  - Groups are saved through their own route with their own revision. A group never changes a
    segment.
  - A group member that no longer starts a segment is reported `segment_missing`. It is never
    re-mapped.
- **Coverage floor**: `SEGMENT_MIN_TOKENS = 256` and `SEGMENT_MIN_UNITS = 3`.
  - These are the roadmap's provisional minimum. No existing constant covered a segment, so
    they are declared here.
  - A segment below the floor reads "Insufficient text" and cannot be grouped (422
    `insufficient_segment`).
  - Sequence states: `ready`, `insufficient_text` (the sequence cannot hold two segments that
    meet the floor), `missing_order`, `input_cap` (more than 5,000 units) and `empty`.
- **Routes** (`apps/api/ryuzaki_api/boundary_review.py`, all no-store):
  - `GET /v1/cases/{id}/boundary-review?account_ref=&include_assumed=&snapshot_id=`
  - `PUT .../boundary-review/marks`: a new or moved mark must be between adjacent units, else
    422 `not_adjacent`.
  - `PUT .../boundary-review/groups`
  - A save with a stale `base_revision` is refused with 409 `boundary_review_conflict`.
  - Storage is `<case>/boundary_review.json`.
  - The audit events are `boundary_marks_saved` and `style_groups_saved`. They record the
    account ref, revision, counts and SHA-256, never a reason.
- **ER07**: all three routes are refused during a review session by default. They are
  classified in `tests/w1_g_api/test_review_sessions.py`.
- **UI** (`components/case/boundaries/BoundaryView.tsx`, registry id `boundaries`, URL keys
  `ba` and `bi`):
  - The setup chooses one account.
  - The Sequence table lists one message per row. Selecting a row opens the message in the
    shared inspector (the audited original) and shows the "Mark a possible boundary" form.
  - Segments, Boundary marks and Style groups are separate tables. A segment, mark or group
    opens in the module's inspector, which offers Remove and links to the messages on either
    side.
  - The outlined EXPERIMENTAL notice carries the gate sentence.
- **Supported input**: chat mode only (one account of one message exhibit). Document paragraph
  mode is not built: there is no paragraph adapter with preserved offsets yet.

## (B) Settings > Methods and validation > Multiple authors

- `GET /v1/research/phase06` (`research_phase06.py`) reads `phase06_followup/results.json` and
  the Phase 06 row of `HANDOFF.md`. They come from `app.state.forensic_research_dir`, else
  `RYUZAKI_FORENSIC_RESEARCH_DIR`, else `<repo>/experiments/forensic_research`. That folder is
  Codex's and is not committed.
- Values pass through unchanged. Nothing is derived, not even precision or recall. A test
  checks that every number in the response is a number in the file.
- An absent, malformed or oversized file gives `status: unavailable` with a reason and no
  numbers. The HANDOFF cells are passed through as text.
- The page (`app/(classic)/research/multiple-authors`) shows:
  - per slice: contextual, logistic, style-only and all-boundary F1, and both paired 95%
    intervals;
  - whether contextual F1 falls below the all-boundary control (on Codex's file, the medium
    slice does);
  - counts and accuracy per rule, including the no-boundary and all-boundary controls;
  - documents per partition, duplicate-component exclusions, cross-partition components,
    archive exclusions and the hashes;
  - the Withhold and Build-now gate beside these. Numbers are shown to 4 places, with the full
    value in the title.
- The e2e API serves a **fictional** fixture
  (`tests/fixtures/synthetic_only/forensic_research_fictional`). A parity test
  (`test_parity_with_codex_results_file`) runs against Codex's own file when it is present.

## Tests

```sh
uv run pytest -q tests/boundary_review tests/w1_g_api/test_boundary_review.py \
  tests/w1_g_api/test_research_phase06.py tests/w1_g_api/test_review_sessions.py
cd apps/web && E2E_PORT=8701 E2E_API_PORT=8711 npx playwright test --project=chromium-live --no-deps \
  case-boundaries research-multiple-authors --workers=2
```

## Limits

- Chat mode only. Document paragraphs, ambiguity bands and keyboard shortcuts for marking are
  not built.
- There is no model output, by design. The research view shows aggregate benchmark figures from
  a reused sentence-level benchmark.
- The HANDOFF gate is parsed from the markdown table row starting `| Phase 06`. If Codex changes
  the table shape, the view shows the gate as unavailable.
