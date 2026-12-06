# F7b + A4: field mapping for unknown record formats, with assistant proposals

## What was built
- `apps/api/textstyle_api/field_mapping.py` (deterministic, no model):
  - `load_records` reads a CSV (with header), JSON array or JSON Lines file exactly as core
    `import_mapped` does.
  - `inspect` returns the file's structure: field paths (dotted for nested JSON, up to 4 levels),
    an inferred kind per field (text, timestamp, other_date, number, email, url, boolean, list,
    object, mixed), fill rate, distinct rate, median characters/words for text, and the first 3
    records with every value replaced by its shape (see "Redaction").
  - `check_mapping` validates a mapping against the structure. Codes: `missing_role`,
    `unknown_role`, `unknown_field`, `same_field`, `empty_field`, `<role>_wrong_kind` (text must be
    text; account text/e-mail/number; time ISO or epoch number; conversation short scalar), and
    `speaker_is_long_text` (account field with a median above 4 words).
  - `heuristic_mapping` proposes a mapping from fixed rules, with a reason per field built from
    the statistics: text = most words among text fields filled ≥ 50% (name hints first);
    account = name hint or repeated short values (distinct ≤ 50%, ≤ 3 words); time = an ISO
    field, or a number field named like a time; conversation = only by name hint.
- `apps/api/textstyle_api/agent_mapping.py`:
  - `POST /v1/file-structure` (multipart `file`): the structure. 422 `not_mappable` for a
    headerless CSV, a lone JSON object, a non-record array, or a non-CSV/JSON file.
  - `POST /v1/mapping-proposal` (multipart `file`): sends ONLY the structure to the local model
    (`TEXTSTYLE_AGENT_URL` with its last path part changed to `/map`, same plumbing as A3) and
    returns `{source, assistant, mapping, reasons, rejected_because}`. A proposal that fails
    `check_mapping` is replaced by the heuristic (`source: "heuristic"`, `assistant:
    "rejected"`, codes listed). A reason that is empty, longer than 160 characters, multi-line
    or uses the A3 claim-word list is replaced by the deterministic reason
    (`reason_replaced`). Assistant off → heuristic with `assistant: "off"`; error/timeout →
    `"unavailable"`. Nothing is applied by this route. `create_app(mapper=...)` injects a
    stand-in model in tests.
- `agent/server.py`: `POST /map {"structure": {...}}` → `{"proposal", "model"}` with
  `MAP_PROMPT` (structure only, JSON answer), ≤ 24,000 characters of structure, no request
  logging. Tested with a fake Extractor only: **the real 7B was not run**.
- Applying (`routes.py`, `parsing.py`): `.csv`, `.jsonl`, `.ndjson` uploads are accepted (format
  `mapped`). `parse-preview`, `comparisons` (`mapping_a`, `mapping_b`), `account-sample` and
  `cases/{id}/files` take an optional `mapping` form field (JSON object). The mapping is checked
  against the file's structure first (422 `invalid_mapping` with codes and fixed sentences; the
  field paths are not echoed), then core `import_mapped` reads the file. Without a mapping, a
  CSV/JSON Lines file, or a `.json` file that isn't a known chat shape but has a text field,
  answers 422 `needs_mapping`. `ParsePreviewResponse.mapping` and `EvidenceFile.mapping` say
  which mapping was used; the `comparison_created` audit entry carries `mapping_a/b` (field paths)
  for mapped files.
- Saved cases (`cases.py`): `POST /v1/cases/{id}/files` takes `mapping` and `mapping_source`
  (assistant | heuristic | examiner). The mapping is stored with the file entry and re-used when
  the stored preview is re-read; `CaseFileOut.mapping_source` and `preview.mapping` come back on
  reopening. Audit `case_file_added` records `mapping` (role → field path) and `mapping_source`;
  `CaseEvent` gained those two optional fields so the history shows them.
- Web (F7b):
  - `lib/fieldMapping.ts`: a per-tab registry (`WeakMap<File, mapping>`). The API client sends
    a registered file's mapping with parse-preview, compare, account preview and saving, so the
    existing upload paths needed no changes. `getCaseFileContent` re-registers the saved mapping
    when a case is opened.
  - `components/workspace/FieldMappingPanel.tsx`: shown in the file detail of a "Needs a field
    mapping" card. Selects for Account / Message text / Time (optional) / Conversation
    (optional) over the field list, each option showing kind, fill rate, median words and
    distinct rate. "Suggest" shows the proposal in the dashed proposal box with a reason per field
    and who made it ("Suggested by the local assistant: check it before using" / "Suggested by
    fixed rules: the local assistant is off / didn't answer / its suggestion didn't pass the
    checks"); it fills nothing until "Copy to the choices". "Preview" shows messages, accounts
    (top 5 with counts), skipped records and warnings. "Use this mapping" is enabled only after a
    preview of exactly the current choices with at least one message. Sample rows (shapes
    only) are behind a "Show … sample rows (values hidden)" toggle.
  - Styling reuses `workspace.module.css`, `AgentPanel.module.css` (`edit`, `select`, `label`,
    `result`, `proposal`, `plain`, `hint`) and `AccountPreview.module.css` (`box`, `sample`,
    `error`). No new CSS.
  - Approved files become normal cards (format "CSV or JSON with a field mapping"; a "Fields" row
    lists the mapping). The case history line for a mapped file says where the mapping came from.

## Redaction (decision)
"Redacted" means **no value from the file leaves the API's structure code**, not even short
ones:
- every sample value becomes `{kind, chars?, words?, items?}`: text gets its length in characters
  and words, a list its item count, everything else only its kind. Numbers, dates, e-mail
  addresses, URLs, booleans and account names are never shown;
- per-field statistics are aggregates (fill rate, distinct rate, medians);
- field names are shown and sent to the model, because they are the structure; but a JSON key or
  CSV column must look like a column name (letter or `_` first, then letters, digits, space,
  `_ - ( ) / #`; ≤ 48 characters, ≤ 4 words, not shaped like an e-mail/URL/number/date), and a
  JSON path must appear in ≥ 5% of records. Other keys are counted in `n_fields_hidden` and can't
  be mapped. A CSV whose header row fails the rule is refused (it is probably a message);
- account names are not shown in the structure even though the plan assistant sees them: the
  mapping doesn't need them, so the conservative option was taken. The examiner sees them only in
  the Preview (the normal parse-preview answer).

## Other decisions
- Suggestions are never auto-applied, and the API never applies a mapping it proposed: the
  examiner copies, previews and approves. `mapping_source` records whether the approved
  mapping equals the assistant's, the heuristic's, or the examiner's own.
- The same `check_mapping` gates the assistant, the heuristic and the examiner's own mapping, so
  an invalid mapping can never be applied by any route.
- Mapped files get no register guess from the format (`other`): the register gate reads the
  writing, or the kind of writing stays unknown.
- No `mapping_proposed` audit event: proposals are made before the file belongs to a case. The
  approval is what is recorded (with its source).

## Shared files touched (additive)
`app.py` (router + `mapper` injection), `transport.py` (`FieldMapping`, `mapped` format, optional
`mapping` on `ParsePreviewResponse`/`EvidenceFile`, `mapping_source` on `CaseFileOut`, two
`CaseEvent` fields), `routes.py`, `parsing.py`, `account_sample.py`, `cases.py`,
`CaseWorkspace.tsx` (imports, an `unmapped` ref, the needs-mapping branch in `addFiles`,
`applyMapping`, the panel, a "Fields" fact, the tile status line, `.csv,.jsonl` in `accept`),
`lib/api/client.ts`, `lib/api/types.ts`, `lib/demo/client.ts` (501 stubs),
`lib/demo/caseWorkspace.ts`, `lib/caseHistory.ts`, `openapi.json`, `schema.d.ts`. No change to
`packages/core/textstyle_core/schemas`.

## Tests
- `tests/w1_g_api/test_field_mapping.py` (23, synthetic records with a marker in every message):
  structure of nested JSON, JSON Lines and CSV without values; headerless CSV refused and not
  echoed; content-like and rare keys hidden; not-mappable inputs; value shapes; check codes;
  heuristic mapping and reasons; assistant proposal (stand-in model) gets the structure only;
  5 invalid proposals fall back with their codes; bad reasons replaced; assistant off/failing
  labelled; needs_mapping then preview counts (JSON, CSV, JSONL); invalid mappings refused
  without echo; known json_chat unaffected; compare and account preview with mappings
  (evidence records the mapping); case storage + audit + history + stale-preview re-read with
  the stored mapping; no text in logs (caplog); agent server `/map` with a fake Extractor.
- `apps/web/e2e/workspace-mapping.spec.ts` (4, mocked API): suggestion shown but not applied,
  copy → preview → use makes a normal card and the account preview sends the mapping; assistant
  off label, a changed choice needs a new preview, repeated field refused, sample rows show shapes;
  no suggestion; reopening a saved case re-applies the mapping and a newly mapped file is saved
  with `mapping` and `mapping_source`.

## Known limits
- **Real-model trial not done** (☐ in TASKS A4): `MAP_PROMPT` has only run against a fake model.
  Its acceptance rate on real structures is unknown; the heuristic is the fallback.
- `import_mapped` reads only ISO-8601 or epoch-second times. A field of other dates (e.g.
  `4/12/2024 10:00`) is shown as "dates (not ISO)" and can't be used as Time.
- Only top-level arrays, JSON Lines and CSV with a header. A JSON object wrapping the records
  (e.g. `{"posts": [...]}`), Excel files and nested arrays of messages are not mappable.
- Field names are shown to the model. A file whose column names are themselves sensitive (and
  still look like column names) would expose them to the local model; it runs on this machine.
- The mapping registry is per tab: a file mapped but not saved in a case must be mapped again
  after a reload (same as other unsaved uploads).

## Blind review fixes
1. **Wrong field could silently win (blocker).** `field_mapping.NOT_AUTHOR_OR_TEXT` lists path
   words that mark someone else's account or text (to, recipient(s), receiver, cc, bcc, reply,
   replied, parent, quoted, quote(s), context, mention(s/ed), edited, original, forwarded,
   forward, fwd, target). Any part of a dotted path counts (`in_reply_to.author`,
   `recipient.name`, `quoted_text`). The heuristic never picks such a field for Author or Message
   text. An assistant proposal that does is rejected by code (`speaker_named_like_someone_else`,
   `text_named_like_someone_else`) and replaced by the heuristic. The examiner can still choose
   such a field by hand: `check_mapping` is unchanged.
   `alternatives(structure, mapping)` names the other fields that could also hold the author
   (author-kind, ≤ 3 median words, and named like an author or recipient, or repeated ≤ 50%
   distinct; numbers only when named) or the text (text filled ≥ 50%, median > 3 words), up to 5
   per role. `MappingProposalResponse.alternatives` carries them for assistant and rules
   proposals alike, and the panel shows "Other fields could also be the author / the text: x, y —
   check which is right." The "Account" select is now "Author (who wrote each message)", and the
   check sentences say "author".
2. **The suggestion shown is recorded.** `POST /v1/cases/{id}/files` takes `mapping_proposal`
   (`MappingProposalShown`: `source`, `mapping`, `rejected_because`; field paths and codes only).
   The suggested paths must be among the file's listed fields (otherwise 400
   `invalid_mapping_proposal`, not echoed). The file entry and the `case_file_added` audit entry
   keep it next to `mapping` and `mapping_source`, and `CaseEvent.mapping_proposal` returns it in
   the history. The history line says "A suggestion from the assistant / fixed rules was shown"
   and, when the approved mapping differs, what it suggested.
3. **Report document.** `POST /v1/comparisons` takes `mapping_source_a/b` (the web client sends
   them from the registry), `EvidenceFile.mapping_source` keeps them, and the printable document's
   evidence table gets "Fields used" (role → field path) and "Field mapping source" rows when either
   file was mapped ("not recorded" when the client didn't say). `comparison_created` also
   records `mapping_source_a/b`.
4. **Cleaning row** of a mapped file says "N records with no author or no text" (same wording
   as the mapping preview, which now also says "author").
5. **Time hint** under the Time select: "Without a time, the date-gap and AI-era checks can't
   run." Intro copy: "No message text is read or shown until you preview."
6. **Selects** list bare field paths. The selected field's kind, fill rate, median words (and
   distinct share when low) is in a hint line under each select, linked with
   `aria-describedby`. The hint takes the second column of the existing label/select grid (an
   empty first cell), so no CSS was added for it.
7. **Accessibility.** The duplicate-field error has an id, `role="alert"` and the `.error`
   class, and names the clashing roles ("Message text and Conversation both use the same
   field."). The clashing selects get `aria-invalid` and `aria-describedby` to it. Author and
   Message text have `aria-required="true"`. Suggest and Preview are no longer `disabled` while
   busy: `aria-disabled` + `aria-busy`, clicks ignored, and a polite status ("Suggesting…",
   "Reading…") sits at the end of the button row. On an error the focus goes back to the button
   that started the request. `workspace.module.css`: `.facts dt, .facts dd { overflow-wrap:
   anywhere; }` and, under 720px, `.facts { grid-template-columns: minmax(0, 1fr); }`. On desktop
   the first only lets an unbreakable string wrap instead of overflowing. The `max-content`
   label column is sized the same, and the report's `.card dd` already wrapped this way.
   Below 720px, detail and report facts stack (term above value).

Tests: pytest `test_field_mapping.py` 23 → 29 (recipient vs sender, quoted vs body,
alternatives for rules and assistant + assistant rejection codes, proposal recorded in audit and
history with bad proposals refused unechoed, report document "Fields used" rows and their
absence for unmapped files). Playwright `workspace-mapping.spec.ts` 4 → 6 (alternatives shown;
hints, aria-required, busy Suggest keeps focus with aria-disabled and status text, focus returns
on error), and the existing ones check the new wording, the Cleaning row, the clash error's
role/id/aria-invalid/aria-describedby, and that `mapping_proposal` is sent on saving.

Still open: the workspace's on-screen report ("Model and record") doesn't list the fields used
(the printable document and report JSON do). Alternatives are by field statistics and names
only: two equally plausible author fields with neutral names are both listed, but a wrong field
with a neutral name and no plausible rival still isn't flagged (the preview's account list is the
examiner's check).

## Follow-ups (blind examiner review)
- **"Fields used" on the on-screen report.** `WorkspaceReport.tsx` "Model and record" shows, for
  each mapped side, "Known/Questioned file fields used" (role → field path, same labels as the
  printable document) and "… field mapping source" ("not recorded" when the client didn't say),
  from `evidence.file_a/b.mapping` and `mapping_source`. Unmapped sides add no rows. The wording
  is duplicated from `document.py` (`MAPPING_ROLES`, `MAPPING_SOURCE_TEXT`); keep the two in step.
- Playwright `workspace-report.spec.ts` (+2: mapped sides with and without a recorded source;
  no rows for files read directly).
