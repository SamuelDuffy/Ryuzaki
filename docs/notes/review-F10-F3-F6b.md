# Blind review: file tags (F10), case notes (F3), pooling linked accounts (F6b)

Three passes on commit 5dd404c, each by a reviewer who hadn't seen the others: examiner, accessibility,
code and security. Playwright drove the production build on port 3120 against mocked /v1 routes
with synthetic data. Fixed items have a test. Visual-only suggestions are listed outside git, with
before and after screenshots, for the owner.

## 1. Examiner (forensic linguist / lawyer)

| Sev | Finding | Action |
|---|---|---|
| High | **Pooling can make the result look stronger than it is.** A pooled side can push the case into a larger calibration band. The report then shows "Calibrated score 0.912 (calibrated on X)", the likelihood ratio and "How the method did on similar validation cases (this case: 70 known)" with no warning there. The only "outside calibrated conditions" text was in the Limits list near the end (rule 5). | **Fixed.** The pooled box gives the reason: "Outside calibrated conditions. The calibration was fitted on single accounts, so the calibrated score, the likelihood ratio and the validation results below were not established for a pooled side. More messages from pooling do not make this result stronger." The calibrated score has a note: "Outside calibrated conditions: the known side was pooled …". The validation results say "Not the same conditions: these validation pairs used one account per side …". |
| High | **The pooling checkbox didn't mention calibration at the point of choice.** | **Fixed.** The note under the checkbox now says: "Pooled samples are not validated: the score was calibrated on single accounts, so a pooled side is outside its calibrated conditions, however many messages it adds." |
| Medium | **Pooling a link based only on similar names, or a legacy link with no basis, gave no caution.** The checkbox just listed "(basis: similar account names)". | **Fixed.** When any pooled link is names-only or has no basis, the note adds: "A link based only on similar names, or with no recorded basis, is a lead, not a reason to treat accounts as one person." |
| Owner decision | **Rule 6 ("out-of-domain input returns INCONCLUSIVE").** A pooled side is outside the calibrated conditions, but the decision (SUPPORTS / INCONSISTENT) is still shown. The F6b note made that choice deliberately. I didn't change scoring. The owner should decide whether pooled comparisons should abstain, or show the decision only with the warnings above. | Not changed |
| Low | **Tags on file cards could be read as Ryuzaki's status.** For example, "disputed" sits above "1 account, usable". | **Fixed for screen readers** ("Your tags: …"). The visible label is listed as a visual suggestion. |
| OK | Notes are in no report and no export. Tags never reach a comparison, the checks or the assistant. The history wording ("You added a tag to E2", "You saved the case notes (save 2)") doesn't present them as evidence. The pooled report box names the examiner's assumption and says the result doesn't hold if the accounts are not one person. | n/a |

## 2. Accessibility

Keyboard only, focus order, names and roles, live regions, contrast, 390 px, reduced motion.

| Sev | Finding | Action |
|---|---|---|
| High | **Case notes: focus was lost after Save and after Discard.** Save disables the pressed button and Discard removes it, so focus fell to `<body>`, measured with `document.activeElement`. | **Fixed.** Focus returns to the notes box after Save (success or failure) and after Discard. |
| Medium | **The tag field border was 1.61:1 against white** (`--control`), below WCAG 1.4.11 (3:1 for a field's edge). | **Fixed.** It is now `#7a8798` (3.65:1), as the agent panel input and the notes box. This is a visible change made for accessibility; screenshots are kept. |
| Low | **A refused tag didn't mark the field.** The alert was announced, but the field had no `aria-invalid` and wasn't tied to the message. | **Fixed.** `aria-invalid` is set, and `aria-describedby` points to the error and then the hint. |
| OK | Tab order is checkbox, then Swap, Clear, Compare, assistant, Linked accounts toggle, Case notes toggle, notes box, then the file filters. Tag remove keeps focus on the next tag, else the previous one, else the field. The filter is a group with `aria-pressed` and a status line ("Showing 1 file tagged disputed."). The pool problem is `role="alert"`. No horizontal scroll at 390 px on the workspace or the report. The new CSS has no transitions or animations. Text contrast measured 5.76 to 16:1. Tag and filter chip borders (1.6:1) match the existing filter buttons, and their text identifies them (listed as a visual suggestion). | n/a |

## 3. Code and security

| Sev | Finding | Action |
|---|---|---|
| High | **Lost update in the case store.** Routes read `case.json`, then write the whole dict back. `POST /v1/cases/{id}/files` awaits parsing between its read and its write, so a tag change, notes save or link saved meanwhile was silently undone. The audit trail then said `note_saved` revision N while the case no longer held it. | **Fixed.** Every store write (`add_file`, `replace_preview`, `delete_file`, `set_tags`, `update`) first re-reads the case under the lock (`CaseStore._fresh`). An exhibit label taken meanwhile is a 409 `conflict`, not a duplicate. |
| High | **Two tabs could overwrite case notes without warning.** Separately, every case response carries the notes. After a choice or link save in tab A brought back notes saved in tab B, tab A showed B's save as "Unsaved changes", and pressing Save reverted them. | **Fixed.** `PATCH` takes an optional `notes_base_revision`. If the notes were saved since that revision, the service answers 409 `notes_conflict`, saves nothing, records nothing and never echoes the notes. The web client compares the draft with the version it was opened from. It takes newer notes when nothing was typed, and otherwise keeps the draft, whose save is then refused with a clear sentence. Omitting the field keeps last-write-wins for other callers. |
| Low | **Tags could hold text-direction controls** (U+202E and others) and C1 controls, so a tag could display differently from what is stored. | **Fixed.** The service refuses them (422 `invalid_tag`, never echoed) and the client checks them first. |
| Low | **Rapid tag toggling, and responses that arrive out of order,** were checked in the browser (one PUT delayed 600 ms). The tags effect converges on the examiner's last list, because a stale response triggers one more PUT. The cost is extra `file_tagged` / `file_untagged` events for tags that existed briefly, which really did happen. | Not changed |
| Low | **Two tabs tagging the same file:** last write wins (whole-list PUT). Tags are labels only, so the harm is small. | Known limit |
| OK | No tag, note or account name appears in logs (`SafeStr` ids only), audit entries (SHA-256, lengths, revisions, codes) or error messages. Validation errors return field locations and types only. Input limits: tags at most 40 characters and 12 per file, request lists at most 50 items of 200 characters; notes at most 20,000; pool at most 8 accounts per side and 16 files, with the request-body limit middleware. A failed tag save shows the case bar's error and is retried on the next case change. | n/a |

## Changed files

- `apps/api/textstyle_api/cases.py`: `_fresh`; a 409 on a label taken meanwhile; the `notes_conflict` check; the tag control set.
- `apps/api/textstyle_api/transport.py`: `CaseUpdateRequest.notes_base_revision`. This is API-local; no packages/core contract changed. `openapi.json` and `schema.d.ts` are regenerated.
- `apps/web/components/workspace/CaseBar.tsx`: `notesBase`, `loadNotes`, `discardNotes`, the base revision sent on save.
- `apps/web/components/workspace/CaseNotes.tsx`: focus return.
- `FileTags.tsx` / `.module.css`, `lib/tags.ts`: "Your tags", `aria-invalid`, the field border, unsafe characters.
- `CaseWorkspace.tsx` (pool note) and `WorkspaceReport.tsx`: the outside-calibrated-conditions wording.

## Tests

- `tests/w1_g_api/test_case_review_f10_f3.py` (7 tests): a stale copy never undoes newer tags or notes, and stale tag and update writes keep newer files and tags; a label taken meanwhile raises; a stale-tab notes save gets 409 with nothing saved, recorded or echoed, and a current revision saves; bidi and C1 tags are refused without echo. All 7 failed on the old `cases.py`.
- `apps/web/e2e/review-f10-f3-f6b.spec.ts` (6 tests): focus after Save and Discard; a stale-tab save is refused and the draft is kept, with the PATCH body checked; another tab's notes are taken and never shown as unsaved; "Your tags", `aria-invalid` and describedby, the field border at least 3:1; the pool note wording; the report warnings at the score, in the pooled box and at validation, and their absence when nothing is pooled.
- Updated: `workspace-notes.spec.ts` (the PATCH body now includes `notes_base_revision`) and `workspace-tags.spec.ts` ("Your tags:").
- Full checks: `pytest -m "not slow"` 905 passed; ruff check and format clean; mypy clean; `eslint . && tsc --noEmit` clean; full Playwright suite 81 passed (`E2E_PORT=3120`).

## Known limits

- Tags are still last-write-wins across tabs.
- The `notes_conflict` reply asks the examiner to copy their text and reopen the case. There is no merge view.
- The store fix is per process (one `RLock`). Two API processes on one cases directory are still unsupported, as in F3.
