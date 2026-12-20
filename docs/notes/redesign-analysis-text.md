# Redesign: Analysis lane (analysis-text)

Branch `redesign-analysis-text`, into `redesign`. Owns Analysis > Authorship (Compare, Cross-compare,
the comparison map, comparisons and people), Writing characteristics, Style change, Content reuse
and the Analysis index.

## What moved where

| Before | Now |
| --- | --- |
| Hosted `ComparisonBench` with its "Back to the case" bar and 30px question heading | Analysis > Authorship > Compare on the design system: 16px view header (the question), an optional **Draft from Evidence** panel, **Samples** (questioned / known sides), **Run** (specification or evidence checks, run facts, Compare), **Result**, **Evidence pool** table. An account or a pool file opens in the inspector (reference, accounts, Read). The bar is gone: the shell keeps the case. The stand-alone `/compare` uses the same component without the inspector. |
| Hosted `CrossCompare` with its own case picker and a `SiteNav` | Analysis > Authorship > Cross-compare: Setup (files, account, kind of writing) with run facts and model gating, the outlined EXPERIMENTAL notice, results as one table per reference population (one account) or the matrix (all accounts), a pair in the inspector with "Open as Compare draft". The case comes from the shell; switching case is the shell's switcher. |
| Authorship results (map, questions, people extracted from Overview) | Setup (the two modes with status and an Open action, run facts with model availability), **Comparisons** table (questioned, known, answer, strength, runs, latest) with the inspector (answer, samples, Open report, Compare again), the **Comparison map** restyled (answers as status text, no filled chips), **People** table. "Questions" became the Comparisons table (grouped by questioned account, repeat runs collapsed). |
| `WritingFeaturesPanel`, `StyleChangePanel`, `ReusePanel` (hosted) | `components/case/writing/WritingView`, `style/StyleView`, `reuse/ReuseView`; old panels deleted. Each: **Setup** (controls + run facts) above, results below, drilldown in the inspector (feature + contributing records; window + source rows; pair + audited side-by-side text). |
| Analysis index | Adds a **Model** column (None needed / Comparison model: available, unavailable, checking) from the registry's new `model` field and GET /v1/models. |

## Shared pieces (this lane)

- `components/case/analysis/kit.tsx`: `RunFacts` (Scope, Inputs, Status, Model, Validation with the
  gate), `useComparisonModel` + `modelGate`, `LoadState` (same `data-state` hooks as before),
  `PartialSources`, `Counts`, `Segmented`, `Control`, `analysisModule`. Container queries on the
  `.view` wrapper, no viewport breakpoints.
- Every run states its scope (applied case-scope fields, and "Not applied" ones), inputs, status,
  model availability (or "None needed: no model is used", so descriptive methods stay usable in a
  model-free deployment) and validation status with its gate.
- Model gating: Compare and Cross-compare are disabled with the reason when GET /v1/models fails
  or lists no model (failure offers Try again; none links Settings > Models). A mock model runs
  (no decisions) and says so. A pinned specification names its own model.

## Compare draft contract (with the Evidence lane)

`apps/web/lib/modules/compareDraft.ts` is the single contract; the registry's `compare-selected`
action points at it.

```
/case/<id>/compare?src=evidence&qm=<message ref>&qa=<account ref>&km=<message ref>&ka=<account ref>
```

- `qm`/`km`: message refs `E<n>.<parse_revision>.<row>` (the Evidence `m` key); `qa`/`ka`: opaque
  account refs (32 hex, the scope `a` key). Ids only; no label or text in the URL.
- Build with `compareDraftHref(caseId, { source: "evidence", questioned, known })`; check
  `draftProblem(a, b)` to disable "Compare selected" with its reason (same account today).
- Compare resolves each account ref through the shell's account list, checks it belongs to the
  message's exhibit and appears in the exhibit's parsed accounts, fills both sides and shows the
  draft panel (both refs with Copy reference / Open in Evidence, Swap roles, and a role
  confirmation). Compare stays disabled until the roles are confirmed. An unresolvable or
  same-account draft shows "This selection cannot be compared as drafted" with the reason.
- Cross-compare hands a pair over as `?pair=<run>.<i>.<j>` (unchanged, T02): the service pins a
  specification with the screening provenance, which the examiner confirms.

## Decisions

- Score semantics unchanged: raw cosine is "Uncalibrated similarity" (column and inspector, "not
  a probability"); likelihood ratios are always read against their reference population; the
  Compare answer keeps Supports / Inconsistent / Inconclusive; INCONCLUSIVE reasons kept.
- Answers use the status hue as text only (no filled verdict chips); the result charts use token
  colours (accent = same writer, warn = different writer).
- The bench's account-file filter was a chip cloud; it is now a select. Glyph arrows ("Full report
  →") replaced by an icon button.
- Bench and pool dates go through the one formatter (`instantText`, UTC).
- Shared component change (additive): `DataTable` gained `rowAttrs` (data-* per row) for test and
  status hooks. `ModuleDef` gained an optional `model` field.

## Known gaps

- Cross-compare results are not stored by the service, so a reload loses them (no run id to
  restore); the pair hand-off is by `pair_ref`.
- The Authorship comparison selection is local state, not in the URL (no registered key yet).
- The Evidence lane still has to add the "Compare selected" action using `compareDraftHref`.
- The bench's evidence-checks block (`PairOptions`, styled by the shared `workspace.module.css` that
  the `/workspace` pages also use) keeps its older look (dashed box, larger type, a glyph marker);
  restyling it means splitting that stylesheet, left for the workspace/report migration.
- Other lanes' specs that failed in the full run on the merged tree (case-file-checks label
  width, case-lead-send-to-review, case-redaction image regions) touch no file of this lane.
- `/report/<jobId>` (WorkspaceReport) keeps its pre-redesign internals; it is linked from the
  comparisons inspector and the bench result.
