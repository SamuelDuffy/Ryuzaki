# W7 Foundation: citations and release gate

Plan row: `docs/roadmap/competitor-gaps.md`, "Foundation · Citations and release gate" (S).
Base: `origin/main` at `589a5a2`. This is a backend lane with no new UI. The lead review panel
(AI-3) is the gate's existing consumer in the browser.

## The interface (stable: changes go through this lane)

ASR, CDR, semantic Q&A (SR01–SR06, LE11), exports and the FF01, FF03–04, FF06–09 and FF12 tasks
call this interface. They must not resolve or gate citations on their own.

**Contract.** The contract module is `packages/core/ryuzaki_core/schemas/citations.py` (new,
`citation-v1`).

- `ResolvedCitation` has these fields:
  - `index`, `artifact_id`, `ref`, `status` (`available` | `unavailable`);
  - `reason` and a fixed `detail` sentence;
  - `artifact_kind`;
  - `opens_with`, the audited view that opens the original: `evidence_message`,
    `artifact_record`, `artifact_image`, `artifact_audio`, or `None` when no audited view
    exists;
  - `opened`, which is `None` unless a gate was asked for.
- `CitationGate` has `satisfied`, `blocked_by` (`no_citations`, `citation_unavailable`,
  `not_openable`, `originals_not_opened`), `n_cited`, `n_available`, `n_opened` and
  `citations`.
- `CitationUnavailableReason` values are listed in check order:
  1. `ref_malformed` (fabricated or truncated);
  2. `ref_other_case`;
  3. `source_deleted`;
  4. `revision_incompatible` (stale);
  5. `source_unavailable`;
  6. `locator_unsupported`;
  7. `locator_out_of_range` (a fabricated position);
  8. `derivative_not_found`, `derivative_revoked`, `derivative_changed`,
     `derivative_not_approved`.

**Python.** The module is `apps/api/ryuzaki_api/citations.py`. Call these functions under the
case store's lock:

- `resolve_citation(svc, store, case, raw, index=0) -> ResolvedCitation`
  - `raw` is an `ArtifactRef` or raw JSON, such as an agent's output or a cached result.
  - It never raises for a bad citation.
- `resolve_read(svc, store, case, ref) -> ExhibitRead`
  - It raises `ApiError` with the reason as `code`.
  - Use it when a route must refuse, as lead review queueing does.
- `citation_gate(svc, store, case, refs, after) -> CitationGate`
  - `after` holds the trail events after the feature's own start event. Use
    `events_after(store.history(case_id), start_seq)`.
  - `None` means not started, so nothing counts as opened.
- `opens(event, ref, view_ids)`, `view_ids(svc, store, case, ref)` and `opens_with(ref)` are
  the opening test the gate uses.

**HTTP.** `POST /v1/cases/{id}/citations/resolve {citations: [...≤200], opened_since_seq?}`
returns a `CitationGate`.

- It returns metadata only and records nothing.
- Responses are `no-store`.
- It is refused during an ER07 review session.
- A malformed citation is answered `ref_malformed` and is not refused (422 is only for a bad
  envelope).

**How a new assisted feature uses it.**

1. Record your own start event (for example `<feature>_started` with your ids). Keep its `seq`.
2. Show the interpretation only when
   `citation_gate(..., events_after(history, seq)).satisfied`. Then record your reveal event.
3. Cached or exported prose must pass the same test. `lead_reviews.revealed_lead_ids` is the
   example to follow.

## What was built

- **Resolver.** Every citation goes through RP01 `resolve_ref`, with the same check order and
  codes.
  - Before that call the derivative is stripped. The cited derivative is then checked against
    the store that keeps it.
  - RP04/RP10 derivatives (`derivatives.records`) are matched by id, kind, exhibit revision,
    status and hash. A future `text_transcript` is checked the same way once ASR stores it
    there.
  - RP07 previews are checked by their deterministic id and their kept bytes.
  - Before this change a ref with a derivative never resolved (`_in_range` returned False).
- **Gate.** This is AI-3's gate, generalized rather than duplicated.
  - `lead_reviews.py` now calls `citations.resolve_citation`, `opens`, `view_ids` and
    `opens_with`. Its old private copies (`_opens`, `_record_view_ids`) are gone.
  - The AI-1 safety count `citations_unresolved` uses the same resolver.
  - **Bug fixed.** AI-3 counted any `artifact_image` or `evidence_message` view as opening the
    original, including a RP07 preview view and a RP10 redacted-copy view, both of which carry
    a `derivative_id`. A view with a derivative no longer counts.
  - **Generalization.** Audio-range citations can now be opened with the audited whole-WAV view
    (`artifact_audio`), so lead review accepts them. Page, video-frame and whole-file
    citations have `opens_with = None` and can never satisfy the gate (lead review still
    refuses them with `citation_not_viewable`).
  - `LeadOriginal` gained `reason`, the resolver's reason.
- **Cached results keep the gate.**
  - `GET .../investigations/{job}/leads` used to return every stored draft's prose with no
    review. It is the deprecated cached read; the web app no longer calls it.
  - It now returns a draft only when that lead's review revealed it in the current round. The
    rest are listed in `withheld_lead_ids`.
  - A reopened review, for example after an exhibit is deleted, withholds the prose again.
  - The evaluation harness (`gate_run.py`, synthetic only) reads the drafts in process through
    `investigations.stored_lead_drafts`, so no HTTP route serves ungated prose. The committed
    gate run's inputs are unchanged.
- **Export and offline replay (RP09).** `python -m ryuzaki_api.exhibit_verify PACKAGE
  --citations FILE.json` (standard library only) replays each cited ref against the package.
  - **`replayed`**: an available item has exactly that ref and the package holds the original
    with that SHA-256. The answer gives the position: exhibit, hash, revision, locator, original
    path, and the export index for a message.
  - **`unavailable`**: one of `ref_malformed`, `not_in_package`, `item_unavailable`,
    `original_not_included` or `original_changed`.
  - The new `citations` check passes only if every citation replays. Exports carry no assisted
    interpretation: neither the Phase 01 case export nor the RP09 package includes lead prose.

## Limits and open contract question

- **No byte-range locator.** The row asks for "byte, page, message or time range". The RP01
  `SourceLocator` contract has message, record (with `source_line`), page, image region, video
  frame (PTS and time base) and audio sample range, but no byte range. Adding a
  `ByteRangeLocator` changes `ryuzaki_core/schemas/artifacts.py`, which other lanes share, so it
  was not done here. The owner needs to decide. Byte positions are only reachable today through
  a record's `source_line`.
- Page and video-frame citations resolve, but no audited view opens them yet, so they block
  the gate (`not_openable`). They become openable when a viewer records `content_viewed` for
  them; `opens_with` then gains one line.
- "Opened" means the audited view was returned. Reading it is not proven (the same limit as
  AI-3).
- Single user, with no principal (the ER07 limit).

## Tests

- `tests/w1_g_api/test_citations.py` has 5 tests:
  - positions and views;
  - stale, fabricated, malformed, cross-case and deleted refs, and that resolving records
    nothing;
  - OCR derivative states, including revoked;
  - the gate: views before the start do not count, a preview does not count, and the original
    does;
  - offline replay from a package, through both the API and the CLI.
- `tests/w1_g_api/test_lead_summaries.py`: the cached read is withheld, then shown after the
  reveal, then withheld again after it reopens.
- `test_investigations.py` and `test_ai_gate_runs.py` now read the drafts in process.
- `test_review_sessions.py` classifies the new route.
- Commands: `uv run pytest -q -m "not slow"`, `uv run ruff check`, `uv run mypy apps/api
  packages/core`, and `npx tsc --noEmit` and `npx playwright test e2e/case-lead-review.spec.ts`
  in `apps/web`.
