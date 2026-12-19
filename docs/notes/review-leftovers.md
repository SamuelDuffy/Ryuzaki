# Full-site review leftovers

The open items from `full-site-review.md` ("Remaining issues"). Branch `review-leftovers`, cut
from `rename-to-ryuzaki` (PR #70) with `main` merged.

## What was built

1. **Exhibit file names on the manifest.**
   - New schema module `ryuzaki_core/schemas/exhibit_files.py`. `NamedCaseManifest` is
     `CaseManifest` (`manifest-v1`, unchanged) plus one optional, separately versioned field,
     `exhibit_files` (`exhibit-files-v1`): every exhibit's file name, in exhibit order. A
     validator keeps the names in the manifest's order. No existing schema module and no hashed
     Phase 01 contract was edited.
   - `GET /v1/cases/{id}/manifest` answers with it (`build_named_manifest`). All exhibits are
     named, message ones too, so any list can use one source.
   - While a review session is active the names are blinded to "label + extension", like every
     other file name (`session_view`); a test proves it.
   - The review-session plan shows "E19 original-vfr.mp4" instead of "E19 · Video". The Type
     column stays.
2. **Video transcodes in Sources and derivatives.**
   - A video's intake declaration `transcode_of` becomes a `derived_from` relation, basis
     `examiner_declared` (examiner assertion), derived kind `copy`, basis code `other`, with a
     digest declaration id. It is used by the "with your declared links" count, not by the
     computed-only count.
   - It is not listed under `declarations` and cannot be withdrawn there: it belongs to the
     video's revision. The table reads "transcode of E19 · Declared by you when the video was
     added", with no Withdraw button.
   - A transcode of an exhibit that is not a video in the case (or the same exhibit) is left out.
   - The declare route treats a transcode as an existing link (409 `already_declared`) and in
     its cycle check.
   - `DEPENDENCY_REVISION` 1 -> 2, so dependency result ids change.
3. **Exhibits with no relation are not drawn.** The graph draws only related exhibits,
   derivatives and comparisons. The others are one line of links under it: "No recorded
   relation (n): E13, E22, ...". With no relation at all the graph and its legend are not drawn.
   The table still lists every exhibit.
4. **Communications follows the case time policy.**
   - Core: `relationships.TimeWindow` wraps the scope. In a dated range a time read as UTC from a
     zoneless source counts only when assumed times are included. With no range every
     observation counts, as before. `ego_view(..., include_assumed=True)` keeps its old
     behaviour for other callers. `RELATIONSHIPS_REVISION` 2 -> 3.
   - API: the four communications routes take `include_assumed` (default false, as the
     Timeline). It is in the config digest and in the paging query digests.
     `CaseCommunicationsResponse` gains `time_policy` (transport, additive).
   - UI: the three calls send the workspace's time policy, and the heading shows the policy tag
     ("Explicit times only") in a dated range.
5. **1280 px tidy (Map time cells, Evidence notes), between 1101 and 1360 px only.**
   - Map point table: the placed time stays on one line ("(assumed)" may go to the next), the
     time as written breaks after its date and before its offset (`<wbr>`), and the no-offset
     status is short ("no offset"; the placed time already reads "(assumed)"); the full
     sentence is on hover and in the detail pane. The other statuses are unchanged. Cells have
     6 px side padding, as in the Evidence table. Measured on the review case at 1280 px, row
     heights went from 121-249 px to 85-143 px; no time cell is taller than the tallest other cell.
   - Evidence table: the item may go under its exhibit tag (each kept whole) and Notes keeps at
     least 7.5rem. Note rows went from 4 lines (87 px) to 3 (68 px). No sideways scroll.

## Decisions

- File names for every exhibit, not only non-message ones: one list for every consumer.
- The sidebar still reads names from the artifact table's sources (unchanged, owner-approved);
  it could move to `exhibit_files` later and drop one request.
- The transcode link is labelled from the payload alone: a declared relation that is not one of
  the route's declarations was declared at intake (only videos declare that today).

## Known limits

- An intake transcode carries no audit position (`audit_seq` null).
- The Overview and the modules still have different page widths (decision 5 in
  case-workspace-ui.md), and the perf follow-ups in the integration notes still apply.

## Tests

- `tests/w1_g_api/test_exhibit_files_and_transcodes.py` (5): names in order, additive and
  ordered, blinded in a session; transcodes as declared links with their counts; no duplicate
  or cyclic declaration.
- `tests/w1_g_api/test_communications.py` (+2): the time policy in the core view, and in every
  communications route.
- `tests/w1_g_api/test_artifact_manifest.py`: the no-cell-value scan now skips the listed file
  names (E7's name contains a short cell value).
- `apps/web/e2e/full-site-review.spec.ts`: a new serial test for all of the above.

Nothing here needs Codex evaluation: no method or metric changed.
