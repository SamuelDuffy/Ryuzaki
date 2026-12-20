# Redesign: Findings lane, part 2

Branch `redesign-findings-2`, into `redesign`. Three pieces: the last hosted Findings panels
moved into the design system, the originals-first API gap (brief item 12) closed, and hash-link
navigation fixed once in the shell.

## 1. Hypotheses, Objections, Acquisition planning

| Before (hosted) | Now |
| --- | --- |
| `components/cases/HypothesesPanel.tsx` | `components/case/findings/HypothesesView.tsx`: a Questions table (`hq`), the open question's Hypotheses, Observations, Tests and Uncertainties as `DataTable`s, an entry in the inspector (`he`) with its sources (Copy reference, Open original, Link from Evidence). Shortcuts: `n` new question, `e` edit the open question. |
| `components/cases/ObjectionsPanel.tsx` | `components/case/findings/ObjectionsView.tsx`: one objection per row (statement, grounds and cited count, proposed test, decision), a filter bar (text, decision state), the open objection in the inspector (`ob`): grounds, limitation, cited originals as `EvidenceRef`s, the test, and Accept / Edit / Dismiss with a reason. Shortcuts: `r` review again, `a` / `e` / `d` on the open objection. |
| `components/cases/AcquisitionsPanel.tsx` | `components/case/findings/AcquisitionsView.tsx`: the same Questions table (`hq`, so the question stays open between Hypotheses and Acquisition planning), the declared inputs, the ranking (`DataTable`) and the formula and assumptions; a ranked candidate in the inspector (`ac`). Shortcut: `e` declare or edit inputs. |
| `components/case/hosted.tsx` | deleted, with the three panels and `acquisitions.module.css`. `refLabel` moved to `components/case/findings/refs.ts` (`LinkToHypothesis` imports it from there). |

- APIs, audit events and conflict handling unchanged: saves carry `base_revision` (409 on another
  tab's save), decisions carry the objection revision, the trail keeps ids and counts, never
  statements or reasons (the specs still assert it).
- ER07: the routes are refused during a review session; each view now says "withheld during the
  review session" (as Findings does) instead of an error.
- Status: Acquisition planning keeps EXPERIMENTAL with its gate and the API's basis and decision
  notes. Objections is now registered EXPERIMENTAL with the gate "Fixed rules over what the case
  records, not validated on casework: prompts for your review, never findings." (rule-based).
  Hypotheses stays descriptive (examiner assertions, nothing computed).
- Times: every saved time goes through `Timestamp` (zone shown).
- URL keys added in `lib/caseScope.ts`: `hq`, `he`, `ob`, `ac` (ids only).
- Specs: `case-hypotheses` unchanged; `case-objections` now opens each objection and decides in the
  inspector (cited originals as one labelled list there); `case-acquisitions` selects the second
  question in the Questions table and checks the candidate inspector. New
  `e2e/redesign-findings-2.spec.ts`: keyboard rows, inspector, reload, Back, shortcuts.

## 2. Originals first: the API gap (brief item 12)

Additive, in `apps/api/ryuzaki_api/lead_reviews.py` (wire types in `transport_lead_reviews.py`):

- `GET /v1/cases/{id}/investigations/{job}/lead-summaries` → `LeadSummariesResponse`: per lead
  `lead_id`, `job_id`, `schema_version`, `status`, `verification`, `claim_kind` (v2; null for
  v1), `n_cited` (distinct cited originals), `review_id`, `review_state`, `review_round`; plus
  `current` (the job's snapshot is the case's). No claim, uncertainty, alternative,
  discriminator, claim subject or observed detail. The review state is the current round's, after
  the same invalidation sync as the review reads.
- `POST /v1/cases/{id}/investigations/{job}/leads/{lead}/review` → `LeadReviewOut`: the server
  copies the job's stored draft into the queue. Same checks, event (`lead_review_queued`) and
  answers as queueing the draft (201 new, 200 already queued, 409 `lead_snapshot_stale`, 404).
- Deprecated for one release (OpenAPI `deprecated: true`, still working, still tested):
  `GET .../investigations/{job}/leads` and `POST .../lead-reviews {draft}`. Remove them in the
  release after this one; nothing in the web app calls them now (the send-to-review spec fails if
  the browser does).
- The UI (`LeadsView`) reads the summaries and queues by id; a draft's prose never reaches the
  browser outside the review pane. `claim_kind` is in the response as specified but is not shown
  for a lead outside the review (the brief: id, status, cited count only).
- ER07: both routes are refused in a review session (added to the session route table test).
- OpenAPI: 2 new schemas, 2 new paths, 2 paths marked deprecated; no other change.
- Test: `tests/w1_g_api/test_lead_summaries.py`: no leads-list response, queue answer, review read
  before the reveal, jobs read or audit entry contains the claim prose or the observed detail;
  after the reveal the review carries it and the list and trail still do not; unknown, malformed
  and stale ids are refused; the deprecated route finds the same review.

## 3. Hash-link navigation

Links that only change the hash of `/case/<id>` did not move the active module or the section
highlight: the App Router updates the URL for a hash-only navigation without any event the shell
listened to. Fixed once in `components/shell/CaseShell.tsx`:

- a capture-phase click handler on the document: a plain left click on an `<a>` to this case's own
  page with a case-module hash is prevented (Next's Link then does nothing) and becomes `go()`
  with a pushed history entry, after the click's own handlers, unless one of them already
  navigated (SectionNav, the Analysis index, DependencyGraph keep their handlers). Modified
  clicks, other targets, downloads, other paths and non-module hashes (the `#main` skip link) are
  left to the browser;
- a `hashchange` listener: a hash edited by hand or set by script is read like Back/Forward.

Links found and verified (each clicked in `redesign-findings-2.spec.ts`): Overview exhibit
inspector (ButtonLink Timeline, EvidenceRef Open original), Overview Resume (plain `<a>`),
Timeline (Clock reconciliation, Event reconstruction), Connections (Account in Timeline), Analysis
index (own handler, one history entry), Findings (Acquisition planning's "Open Hypotheses";
Hypotheses' "Link from Evidence" is a ButtonLink too), Reports ("Select evidence to package"),
Evidence (no hash link in its views; a hand-edited hash is tested). Not clicked by the spec but
handled the same way: Overview "N leads awaiting review", Media exam EvidenceRefs, the findings
report's reference links, Processing's links into a case (another path: a normal navigation).

## Shared files touched

- `components/shell/CaseShell.tsx` (the hash handler), `lib/caseScope.ts` (keys),
  `lib/modules/registry.ts` (views, keys, Objections status; the hosted loader removed),
  `lib/api/investigations.ts`, `lib/api/leadReviews.ts` (new calls, old ones `@deprecated`),
  `components/cases/LinkToHypothesis.tsx` (import only), docs/redesign README, inventory,
  route-map.

## Known gaps

- `ExportSelected` (Hypotheses' Export selected) still has its pre-redesign button style; it is a
  shared component of the Evidence lane.
- The matrix tables are wide with many hypotheses (one column per hypothesis); the statement
  column narrows rather than the page scrolling sideways.
- Deleting a question or inputs uses the inline Delete / Keep confirmation, not a dialog.
