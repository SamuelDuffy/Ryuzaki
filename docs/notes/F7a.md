# F7a: Review removed text

## What was built
- **API.** `POST /v1/removed-sample` (new `apps/api/textstyle_api/removed_sample.py`, mounted in
  `app.py`; models in `transport.py`). Multipart `file`, optional `speaker` (exact name) and
  optional `n` (1..5, default 3). Returns `RemovedSampleResponse {groups}`. There is one group per
  reason that occurred, in a fixed order. Each group has `reason`, a plain-words `label`, `scope`,
  `count`, `has_examples` and up to `n` `examples`. Each example has its position, speaker, UTC
  time and the removed text, cut to 500 characters (`truncated`).
  - `scope: "message"`: whole messages core `classify` leaves out (`system`, `bot`, `quote`,
    `forward`, `empty`, `media`). The example is the message text. `empty` has no examples.
  - `scope: "part"`: text cut from messages that were kept. Here `count` is the number of
    messages affected.
    - `quoted_lines`: the `>` lines removed from partly quoted messages (`classify`'s
      `partial_quote`) and from email bodies.
    - Email uploads only: `quoted_reply` (earlier emails below "On … wrote:", "Original
      Message", header blocks), `forwarded_part`, and `signature`. `signature` covers both the
      `-- ` delimiter and the repeated per-sender block that `clean_sender_bodies` removes.
  - `scope: "item"`: `not_read` is the parser's `n_unparsed_lines`. That covers chat system
    lines, bot or empty items the importer skipped, unreadable lines and emails with no
    plain-text body. It is a count only and appears only when no `speaker` is given, because it
    can't be tied to an account.
  - The same upload checks and codes as account-sample apply (415/413/422/400). An unknown
    `speaker` gives 422 `speaker_not_found`, and the name is not echoed back.
    `Cache-Control: no-store`. The file is read from the request and dropped. Nothing is logged,
    audited or written to a case.
- **Web.** `components/workspace/RemovedText.tsx` (new). It reuses `workspace.module.css`,
  `AgentPanel.module.css` and `AccountPreview.module.css` classes and adds no new CSS. Clicking
  "Review removed text" in the file detail's Cleaning row opens a "Removed text" section under the
  facts list.
  - The toggle has `aria-expanded`, and `aria-controls` while the section is open. Its text
    changes to "Hide removed text".
  - Focus goes to the section heading on open. A "Hide removed text" button at the end closes
    the section and puts focus back on the toggle.
  - A caution line: "Reading removed text can sway your view of the writing. Look only to check
    that the cleaning was right."
  - Reasons are listed with their counts. Each reason with examples has its own Show examples /
    Hide examples toggle (`aria-expanded`/`aria-controls`).
  - Text is fetched only when the section opens and is held in component state only. It is
    dropped on hide (the inner component unmounts), and the section shows closed for any other
    file (`removedFor` holds the file id).
  - Demo files say "Demo files have no removed text to show." and make no request. The demo
    client's `removedSample` refuses with `unsupported_in_demo`.
- **Client.** `ApiClient.removedSample(file, n = 3)` and the types `RemovedSample`, `RemovedGroup`
  and `RemovedExample`. `openapi.json` and `schema.d.ts` were regenerated.

## CaseWorkspace.tsx edits (4 spots)
1. Import `REMOVED_TEXT_ID, RemovedText`.
2. `removedFor` state and a `removedToggle` ref next to `showSmall`.
3. The Cleaning row button now has an onClick, ARIA and a ref. It shows for every readable file
   (`register !== "none" && !problem`). It used to show for demo files only, so uploaded files
   get it now too.
4. `<RemovedText key={file.id} …/>` right after the facts `</dl>`.

AccountPreview.tsx: `when` (the date formatter) is exported so it can be reused. There is no
other change.

## Decisions
- **Email cuts without a core change.** The email importer cuts quotes, forwards and signatures
  before `RawMessage` exists, so the parse result doesn't have them. The route re-reads the raw
  email bodies and applies the importer's own rule to recover the cut text. It uses
  `strip_email_body`, `clean_sender_bodies`, `split_mbox`, `style_view` and the importer's
  `_QUOTE_START` pattern, imported by its private name so that both use the same rule. Choosing
  the plain-text body (`_plain_body`, 8 lines) is copied from the importer. Nothing in
  `packages/core` was edited.
- **Kind of email cut.** It is decided by the first marker matched: `--` means signature, a
  marker containing "forward" means forwarded text, and anything else is a quoted reply. When
  one cut has several markers (a signature, then a quoted reply), the whole tail is reported
  under the first one.
- **Links are not listed.** The comparison reads the style view, which keeps links. Links are
  masked only in the masked view, which the API does not use. So no link is "removed" for
  uploads. The demo file's "Removed 1,204 links" is demo copy.
- **`n` default 3, cap 5.** A few examples are enough to check a rule. Fewer pieces of text mean
  less exposure.
- **The response labels.** The UI shows the API's `label` as-is, so the wording lives in one
  place.

## Tests
- `tests/w1_g_api/test_removed_sample.py` (8):
  - counts and examples per reason, with file order and the `n` cap;
  - one account only;
  - nothing removed gives `{"groups": []}`;
  - the default of 3, the 500-character cut and `n` bounds;
  - email cuts (a quoted reply, a forward, a delimited signature and three repeated signatures),
    with and without `speaker`;
  - skipped WhatsApp system lines counted for the whole file only;
  - an unknown account (no echo) and 415;
  - nothing in logs (caplog at DEBUG), the audit trail or the case dir.
- `apps/web/e2e/workspace-removed.spec.ts` (2, mocked routes):
  - a demo file: the section opens with focus on its heading, shows the caution and "nothing to
    show", makes no request, and closing returns focus;
  - an uploaded file: no request until opened, then reasons and counts; examples stay hidden
    until asked for and their toggle keeps focus; the request sends `n=3` and no speaker;
    closing drops the text; reopening asks again; another file shows it closed.
- Results: `uv run pytest -m "not slow"` gave 686 passed. ruff, ruff format and mypy are clean.
  `tsc`, `eslint` and Playwright gave 39 passed.

## Known limits / follow-ups
- Items the importer skips (WhatsApp system lines, Discord bots and empty items, Telegram service
  messages, emails with no plain body or nothing left after cleaning) are a count only. Showing
  them would mean the importers keeping what they skip, which is a core change.
- An email that is entirely quote or signature is counted in `not_read`, and its cut text also
  shows under the part reasons. The two overlap by design.
- The email cut is recovered by re-running the importer's rule. If the importer's rule changes
  and this route isn't updated, the two could drift. Both use the same pattern object, and only
  the body choice is copied.
- The section asks for the whole file (no speaker). The API accepts `speaker`, but the UI doesn't
  offer it yet.
- Viewing removed text isn't in the audit trail (the F8 lane), the same as the account preview.
- The F6 comment in `transport.py` still says account-sample is "the only route that returns
  uploaded message text". This route is a second one. The comment was left alone to keep shared
  edits additive.
- The shared generated files (`apps/api/openapi.json`, `apps/web/lib/api/schema.d.ts`) will
  conflict with other lanes on merge. Regenerate them after merging:
  `uv run python -m textstyle_api.openapi_export`, then `npm run gen:api`.

## Blind review fixes
- **Viewing removed text is audited when a case is open.** `POST /v1/removed-sample` takes
  optional `case_id` + `file_id` (same rules as account-sample: both or neither, 404 for an
  unknown case or file, 500 and no text if the trail can't be written). `content_viewed` records
  `kind: "removed_text"`, `file_id`, `file_sha256`, `account_sha256` only when `speaker` was
  given, `reasons` (the reasons whose examples were sent, in display order) and `n_shown` (the
  examples sent). The examples of every reason are sent in one response and revealed per reason
  in the page, so the record counts everything sent, not only what was expanded. Splitting the
  fetch per reason would make the record exact; it isn't done here. History wording: "Viewed 3
  removed examples (bot messages) in E7". `RemovedText` gets a `record` prop; without one (an
  upload not stored in a saved case) it shows "Not recorded: this file isn't in a saved case."
  under the caution. Demo files make no request and show neither line.
- **A11y.** The results wrapper no longer has `aria-live`. One `role="status"` line says
  "Reading…" then "Loaded: N kinds of removed text". `.h3:focus-visible` now uses the workspace
  focus outline (added to the existing `.root button:focus-visible, .detailName:focus-visible`
  rule), so the programmatically focused heading shows focus.
- **Demo copy.** "Removed 1,204 links" (E1) and "and 11 links" (E4) were removed from
  `lib/demo/caseWorkspace.ts`: links are never removed (see Decisions).
- Tests: `test_case_audit_review.py` (removed text recorded with reasons and count, the account
  hashed when given, nothing in logs or the trail). Playwright `workspace-removed.spec.ts`
  (not-recorded line, no `case_id` sent, status line, no `aria-live` in the section) and
  `workspace-history.spec.ts` (a stored file's request carries `case_id` and `file_id`).

## Follow-ups (blind examiner review)
- **Scoped to the chosen accounts.** When the file holds the current questioned and/or known
  account, the section asks only for those, one `/v1/removed-sample` call per account (`speaker`),
  rather than extending the API to several speakers: the existing per-request `content_viewed`
  record then names each account (hashed) exactly as sent. A line says "Showing: Ana Vale
  (questioned writing)." with a "Whole file" button to widen (one call without `speaker`), and
  "Chosen account(s) only" to narrow again; focus stays on the button. With two accounts each
  gets its name above its list. A change of scope or of the chosen accounts refetches and drops
  the old text.
- **Spread sampling.** `spread=true` picks the `n` examples of each reason evenly from the first
  to the last occurrence (`spread_pick`), instead of the first `n`. The UI always sends it; the
  example line says "2 of 4, spread across the file."
- `ApiClient.removedSample(file, {n, speaker, spread}, record)` (was `(file, n, record)`).
- Tests: `test_removed_sample.py` (+2, spread positions and `spread_pick`). Playwright
  `workspace-removed.spec.ts` (+2: one chosen account, widen/narrow and the requests; both
  accounts in one file → two requests and two lists) and the existing test checks `spread`.
