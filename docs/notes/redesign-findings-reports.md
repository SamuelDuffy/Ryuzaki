# Redesign: Findings and Reports lane

Branch `redesign-findings`, into `redesign`. Includes main's #88 (lead draft v2, Send to review)
through `origin/redesign`.

## What moved where

| Before | Now |
| --- | --- |
| (none: no durable finding record) | Findings > **Findings** (`#findings`, section landing, `fd` = open finding). List beside the draft or the finding. |
| Overview/hosted `InvestigationPanel` + `LeadReviewPanel` | Findings > **Leads** (`components/case/findings/LeadsView.tsx`, `lj` = job, `ld` = review). The old panels are deleted. |
| Reports: comparison reports + export record | Reports: **Findings report** (choose findings, preview, print/PDF, structured download) above the comparison reports and the export record. |
| Evidence Export selected / Exhibit builder: acknowledgement as a secondary link | The retention acknowledgement replaces Download / Create package as the **primary** action, shown with the warning. |

Hypotheses (ER04), Objections (ER02) and Acquisition planning (ER06) are still hosted unchanged
(`components/case/hosted.tsx`); see Known gaps.

## Findings record (backend, additive)

- Contract: `packages/core/ryuzaki_core/schemas/findings.py` `CaseFinding` (`case-finding-v1`):
  statement, rationale, uncertainty, open questions, 1 to 50 `ArtifactRef`s of the case (none
  repeated), optional `from_lead_review` (accepted only for a review promoted now).
  `observation_class = "examiner_assertion"`; nothing computed. Named `CaseFinding` because
  `Finding` is taken by parser comparison in the OpenAPI schema set.
- Routes (`apps/api/ryuzaki_api/findings.py`, the ER04 hypotheses pattern): `GET/POST
  /v1/cases/{id}/findings`, `PUT/DELETE .../findings/{finding_id}` with `base_revision` (409
  `finding_conflict`), `POST .../findings/report` (canonical JSON `findings-report-v1` with each
  reference's status now, explicit `includes` of false for message text, notes, originals and
  redacted copies; retention policy enforced first, `?retention_ack=true`).
- Audit: `finding_saved`, `finding_deleted` (id, revision, reference count, SHA-256 of the
  finding in the trail), `findings_report_exported` (snapshot, document SHA-256, item count).
  Never text. `CaseEvent` gained `finding_id`, `finding_revision` (additive). History lines in
  `lib/caseHistory.ts`.
- ER07: the routes are not on the session allow lists, so the guard refuses them during a
  review session; Findings and the report show "withheld during the review session". The
  events are not in the session history (deny by default).
- OpenAPI change is additive only (9 new schemas; `CaseEvent` gained fields and event names).
- Tests: `tests/w1_g_api/test_findings.py` (8).

## Originals first (brief item 12) and the API gap

- Outside the review pane a lead is its id, status and cited-original count. The lead inspector
  renders it through `WithheldInterpretation`; its prose is the review's revealed
  interpretation, never the draft's. The jobs and leads tables have no prose column.
- **API gap (not changed):** `GET /v1/cases/{id}/investigations/{job}/leads` returns every
  draft's prose (`scoped_claim`, `uncertainty`, `alternative_explanation`, `discriminator`)
  to the browser before any review, and "Send to review" posts the whole draft back
  (`POST .../lead-reviews {draft}`). The UI keeps it in memory only and never renders it. A
  server-side fix would be a queue-by-id route (`POST .../lead-reviews {job_id, lead_id}`) and
  a leads list without prose; that changes the AI-1/AI-3 contracts, so it is listed here for the
  owner, not done.

## Brief items

- 4: lead details are an inspector with `Facts` and the withheld lead; no 30-link ref list (the
  review pane's cited originals are one labelled table, max 320 px with a sticky header).
- 5: the new-job form uses the design-system inputs in the body font, labels above fields,
  hints beside the label.
- 6: every Leads list is a `DataTable` (full-width dividers).
- 7: review history and all lead times use `Timestamp` (zone always shown).
- 9: Export selected and the exhibit builder show the retention warning with the acknowledgement
  as the primary button; the plain Download/Create is hidden while it is pending. The lab
  request's policy panel (`LabRetention`) has no acknowledgement action and was not changed.

## Shared files touched (additive)

- `components/ui/DataTable.tsx`: none in the end (the `rowAttrs` prop this lane needed arrived from another lane in `redesign`; Leads uses it for `tr[data-lead]`, `tr[data-job]`).
- `lib/caseScope.ts`: tab `findings`; keys `fd`, `lj` (digests).
- `lib/modules/registry.ts`: Findings entry and landing; Leads and Reports views.
- `lib/caseHistory.ts`, `components/case/reports/ReportsList.tsx` (export record lists the
  findings report).
- `components/cases/ExportSelected.tsx`, `ExhibitBuilder.tsx`: action row only.

## Decisions

- References for a finding come from Evidence bookmarks (the walkthrough's "bookmark the
  verified records") or from a promoted lead (Leads > Write the finding prefills the resolving
  cited originals and the link). An "Add to finding" action in the Evidence inspector belongs to
  the Evidence lane; it can open `#findings` the same way.
- The report never copies evidence: it cites references (ids and status). Note text can be
  shown in the on-screen preview and print by an explicit tick; it is never in the download.
  Originals go out only through the audited exhibit builder.
- Print: only the preview article prints (print CSS in `findings.module.css`).

## Known gaps

- Hypotheses, Objections and Acquisition planning are still the hosted pre-redesign panels.
- The structured report is not signed (its SHA-256 is in the hash-chained trail).
- Lead review rows link a cited original by its label only (no Copy reference in that table:
  the specs open the single button per row).
