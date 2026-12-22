# Gap 11: reviewed number-to-alias links

Plan: `docs/roadmap/competitor-gaps.md`, row "11 · Reviewed number-to-alias links" (S). Branch
`w7-number-alias`, from origin/main with `origin/w7-cdr` (PR #120) merged in. It builds on the
CDR number and time semantics in `docs/notes/cdr-normalize.md`, and extends the case account
links, Phase 11 entities (examiner-reviewed links, append-only history) and LE12 (scoped
cross-case correlation, revocation invalidates saved results).

## What was built

- **Contract** `packages/core/ryuzaki_core/schemas/number_links.py` (`number-link-v1`, a new
  module). A link holds:
  - the number as the CDR normalizer compares it (`CdrNumberKey`);
  - the alias: one account of one message exhibit, as its parse preview names it;
  - the scope: an optional UTC validity window (half-open);
  - the source records: CDR rows by `RecordLocator` ref, the side (served or other party) and
    the cell as written;
  - the rationale: basis code, the examiner's stated confidence (`limited`, `moderate`,
    `strong`; a level, never a probability) and a note;
  - the status, `assertion` (true only when confirmed) and the append-only history;
  - controls, computed on every read.
- **Rules** `packages/core/ryuzaki_core/number_links.py`:
  - Transitions: proposed to confirmed or rejected, confirmed to revoked. Nothing else, and
    nothing is deleted.
  - Controls, never resolved silently:
    - `shared_number`: another live link for the same number to another alias, with an
      overlapping window;
    - `recycled_number`: the same, with a disjoint window;
    - `same_label_other_exhibit`: an account with the same label (case-folded) in another
      exhibit, which the link does not cover;
    - `number_not_e164`: never matched across cases;
    - `source_unresolved`: the alias exhibit or a source exhibit was deleted or changed.
  - Rejected and revoked links are never rivals.
  - `cdr_identifiers`: a CDR export's served and other-party numbers as record identifiers,
    under the column they were written in.
- **API** `apps/api/ryuzaki_api/number_links.py`. Every answer is `no-store`.
  - `GET /v1/cases/{id}/number-links` lists links and exports. A non-empty answer is recorded
    first as `content_viewed`, kind `number_links` (count only).
  - `POST /number-links` proposes a link. Each source goes through `resolve_ref` (other case,
    deleted, changed revision). It must be a CDR row that holds the number under the same key.
    The alias must be an account of a message exhibit. Errors: `unknown_alias`,
    `source_not_cdr_row`, `duplicate_source`, `number_not_in_source`, `sources_disagree`,
    `link_note_missing`, and 409 `link_exists` (same number, alias and an overlapping window
    while live).
  - `POST /number-links/{link_id}/decisions {op, reason?, note?}`: confirm, reject or revoke.
    A revocation needs a reason code. A wrong transition is 409 `link_state_conflict`.
  - `POST /number-links/export {link_ids?}`: only confirmed links whose sources resolve. Others
    are counted in `n_not_exported`. The export is recorded (id, SHA-256, link ids) and audited
    `case_exported`, `export_kind: number_links`. Notes are never exported.
  - Exports are listed `current` or `invalidated`, with the links that are no longer confirmed.
  - Audit events: `number_link_proposed`, `_confirmed`, `_rejected` and `_revoked`. They hold
    the link id, the basis and reason codes, the alias exhibit, the source count, and SHA-256 of
    the number and account. They never hold the number, the label or a note.
  - Storage: `<case>/number_links.json`, deleted with the case.
  - All four routes are refused during an ER07 review session (`test_review_sessions.py`).
- **Seen in other cases** (`correlation.py`, contract `xcase-v3`). The pool boundary, the audit
  in both cases and identifiers-only results are unchanged.
  - CDR exports are now read for correlation: each row's served and other-party numbers are
    `record_column` identifiers with `RecordLocator` refs. The `/identifiers` inspector route
    shows them too.
  - A confirmed link whose sources resolve adds its number to the alias's messages, field
    `confirmed_number_link`:
    - querying such a message gives the number (with `link_id`);
    - a member case's confirmed links give hits on the alias's messages (with `link_id` and
      the window).
  - Proposals, rejected, revoked and unresolved links are never read. A same-named account in
    another exhibit gets nothing from the link.
  - A number with no E.164 form is still only a collision, never a match.
- **UI**: Connections > Number links (registry module `number-links`, `NumberLinksView.tsx`).
  - The "Propose a link" form has the number (from the case's CDR rows), the cited rows
    (ticked by default), the alias (exhibit and account), the window as UTC days, the basis,
    the confidence and the note.
  - "Number-to-alias links" lists proposed and confirmed links, one per row, with their
    controls.
  - "Rejected and revoked" lists withdrawn links. A revoked link leaves the current table
    there, and keeps its identities and history.
  - The inspector shows scope and rationale, the controls, the cited rows (each with Open
    source), the history, and Confirm / Reject, or the Revoke form with a reason.
  - "Exports" has "Export confirmed links" (a JSON download) and the earlier exports with their
    state.
  - "Seen in other cases" labels the new field and the link window. The case history has
    wording for the four events, the view and the export.

## Decisions

- **Not a merge.**
  - A confirmed link never touches `case.links` (account-to-account), the communications
    graph or comparisons.
  - Two links that share a number or an alias never chain.
  - A link is between one number key and one (exhibit, account). A same label elsewhere is
    another account.
- **Deleting a source exhibit** keeps the link record and flags `source_unresolved`. Such a
  link is then left out of exports and correlation, but stays listed. Deleting an alias exhibit
  does the same.
- **Excluded rows can be cited.** A CDR row excluded for its time or as a duplicate still
  shows the number as written. The form marks it "excluded row".
- **Contract change.** `schemas/correlation.py` went from `xcase-v2` to `xcase-v3`. The change
  is additive only: the `confirmed_number_link` field, an optional `link_id` on the identifier,
  and `link_id` / `link_valid_from` / `link_valid_to` on a hit. Two existing tests now expect
  v3 and `link_id: null`. No hashed Phase 01 contract changed. Hotspot additions:
  - four event names and three `CaseEvent` fields;
  - the `number_links` view kind and export kind;
  - one import in `app.py`;
  - the `number-links` tab;
  - a `cdr` source kind in `identifiers.py`.

## HANDOFF gate

No research method or model output. These are examiner assertions with cited sources; the
correlation stays exact equality. A link is not evidence of who used a phone beyond the
examiner's stated basis (`LIMITS` in the payload).

## Tests

- `uv run pytest tests/number_links tests/w1_g_api/test_number_links.py tests/w1_g_api/test_correlation.py tests/w1_g_api/test_correlation_identifiers.py tests/w1_g_api/test_review_sessions.py tests/w1_g_api/test_cdr_api.py`
  - Core: transitions, window overlap, controls (shared, recycled, revoked and rejected
    rivals, same alias, same label case-folded, unresolved), export state, and CDR identifiers
    for both profiles.
  - API:
    - a proposal cites rows and is not an assertion;
    - refusals, including foreign, stale and non-CDR sources;
    - every transition;
    - shared and recycled controls;
    - revocation invalidating exports;
    - an unresolved source;
    - correlation: the CDR numbers, the confirmed link on both sides, the proposal and
      revoked link never read, the same label not covered, and the other pool never read;
    - the trail holds no number, label or note.
- E2E (live API), from `apps/web`:
  `E2E_PORT=4100 E2E_API_PORT=4110 npx playwright test e2e/case-number-links.spec.ts`. It
  covers propose, confirm, export, revoke, export invalidation and the audit text. Neighbours:
  `case-cdr`, `case-correlation`, `case-correlation-phone`. With `CASE_SHOTS=<dir>` it writes
  `number-links-confirmed.png` and `number-links-revoked.png`.

## Known limits

- **Accounts.** The alias is an account of a message exhibit, by its preview label. Email
  senders and record exhibits can't be aliases.
- **Windows.** A window is a declared scope. Correlation hits report it, but do not filter the
  alias's messages by it.
- **Sources.** A proposal cites up to 50 rows, and a case holds up to 500 links. Links are
  read from one file, with no cache.
- **Confidence.** It is the examiner's stated level. No measure of reviewed-link false merges
  exists yet; that needs examiner review data.
- **Exports.** Invalidation is shown in the case. A file already downloaded can't be recalled;
  its `export_id` and SHA-256 identify it as invalidated.
