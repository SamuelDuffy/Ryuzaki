# Redesign inventory (main at 06a28ae)

Every route, page, case tab, panel, drawer and capability of the web app on `main` before the
case-first redesign. Each row: what it does, its URL state keys, the API routes it calls, the
e2e specs that cover it, and its status:

- **validated**: a scientific output inside a validated gate (the comparison verdict, within the
  deployed model's validation population and its abstention rules);
- **descriptive**: counts, metadata, examiner declarations or audited views; no inference;
- **experimental**: a method without a calibrated population, labelled EXPERIMENTAL in the UI
  with its unmet-gate sentence. It never feeds a verdict or report.

The new home of each item is in [route-map.md](route-map.md). API paths are relative to
`/v1/cases/{case}` unless they start with `/v1/`.

Counts: 14 routes (11 page routes plus 3 legacy redirects in `next.config.ts`/pages), 7 case
tabs, 12 Overview panels, 26 Evidence features (views, sidebar facets, detail sections,
toolbar drawers), 9 Timeline features, 13 legacy case-workspace panels, 6 bench/report parts,
6 research pages, 3 lab parts, 3 global parts. 72 e2e spec files (69 specs plus helpers).

## 1. Routes (app/)

| Route | Page / component | What it does | URL state | APIs | e2e | Status |
| --- | --- | --- | --- | --- | --- | --- |
| `/` | `(workspace)/page.tsx` → `ComparisonBench` | Home: the comparison bench. Questioned account left, known writer right, evidence pool below; runs a comparison and shows the result. With `?case=` it works inside a saved case. | `case` (32 hex), `q`/`k` (`E1:account` presets, case mode), `spec` (32 hex), `pair` (`<run>.<i>.<j>`) | `/v1/models`, `/v1/cases`, `/v1/cases/{id}`, `/files`, `/specs`, `/specs/{id}`, `/specs/{id}/comparisons`, `/v1/comparisons`, `/v1/comparisons/{id}`, `/v1/comparisons/{id}/report`, `/v1/evidence-checks`, `/v1/parse-preview`, `/v1/account-sample` | bench, workflow, reader, full-site-review, harbour-review-demo, cross-compare (pair hand-off) | validated (verdict), descriptive (pool) |
| `/search` | `(workspace)/search/page.tsx` → `CrossCompare` | Cross-compare: every account of one case file against every account of another, as a ranked list or matrix. Any pair opens the bench. | `case` | `/v1/cases`, `/v1/cases/{id}`, `/cross-compare` | cross-compare, full-site-review | experimental (exploratory screening, "not a finding") |
| `/case` | `(workspace)/case/page.tsx` → `CasesGrid` | Saved cases as cards; New case; Create demo case when empty. | none | `GET/POST /v1/cases`, `/files` (demo) | workspace-cases, full-site-review, harbour-review-demo | descriptive |
| `/case/[id]` | `(workspace)/case/[id]/page.tsx` → `CaseView` | One case: header, Review session, Compare in this case, case search, tabs (section 2). | hash `#<tab>?<scope>&<module keys>` (lib/caseScope.ts) | `/v1/cases/{id}`, `/manifest`, review sessions | ~40 case-* specs, full-site-review, harbour-review-demo | mixed |
| `/workspace` | `(workspace)/workspace/page.tsx` → `CaseWorkspace` | The older detailed case workspace (F9): files, accounts, aliases, notes, history, agent panel, pair review. Synthetic demo case without the service. | `case` | `/v1/cases/{id}`, `/files`, `/history`, `/plan-approvals`, `/v1/plan`, `/v1/plan-review`, `/v1/describe`, `/v1/alternatives-phrasing`, `/v1/removed-sample`, `/v1/account-messages`, `/v1/explain/*`, `/v1/mapping-proposal`, `/v1/file-structure`, `/v1/comparisons` | workspace-* (14 specs), aliases, review-f10-f3-f6b | descriptive; agent panel proposes only |
| `/report/[jobId]` | `(workspace)/report/[jobId]/page.tsx` → `WorkspaceReport` | One comparison's report (verdict, strength, calibration population, checks, export). | `known`, `questioned` (`E\d+`), `case` | `/v1/comparisons/{id}`, `/v1/comparisons/{id}/report`, `/exports` | workspace-report, workflow, full-site-review | validated |
| `/lab` | `(workspace)/lab/page.tsx` → `LabQueue` | Examination requests across every case in queue order, throughput, New request. | none | `/v1/lab/queue`, `/v1/cases`, `/lab/requests` | lab-requests | descriptive |
| `/lab/[caseId]/[requestId]` | `LabRequest` (+`LabRuns`, `LabRetention`) | One request: state transitions, runs (retry/cancel), retention and export acknowledgement, request trail. | path only | `/lab/requests/{id}`, `/transitions`, `/runs`, `/runs/{id}/retry`, `/runs/{id}/cancel`, `/retention` | lab-requests | descriptive |
| `/about` | `(workspace)/about/page.tsx` | What Ryuzaki does, reliability figures from the locked tests, cautions, glossary. | none | none (static, figures sourced in the file) | full-site-review | validated figures (sourced) |
| `/research` | `(classic)/research/page.tsx` → `Workbench` | Run registry and paired comparisons, read-only. | none | `/v1/research/*` | research-workbench | descriptive |
| `/research/run` | `RunDashboard` | One run's metrics with CIs and sample sizes. | `id` | `/v1/research/analyses/{id}/{file}` | research-workbench | validated/descriptive (per run) |
| `/research/compare` | `Compare` | Two runs side by side. | `cmp` or `a`+`b` | `/v1/research/*` | research-workbench | descriptive |
| `/research/errors` | `ErrorExplorer` | Where the model went wrong on validation pairs. | `run` | `/v1/research/*` | research-errors | descriptive |
| `/research/failures` | `MethodFailures` | Documented method failures and null results, with independence labels. | none | `/v1/research/failures/search`, `/records/{id}`, `/corpus` | research-failures | descriptive |
| `/research/precedents` | `Precedents` | Published decisions held locally. | `q`, `jurisdiction`, `from`, `to`, `decision`, `para` | `/v1/research/precedents/collection`, `/decisions/{id}` | research-precedents | descriptive |
| `/mock/workspace` → `/workspace`, `/mock/workspace/report/:jobId` → `/report/:jobId` | `next.config.ts` redirects | F9 legacy redirects. | as source | none | workspace-mock | n/a |

## 2. Case tabs (`/case/[id]#<tab>`)

The Case View holds one shared scope for every tab (lib/caseScope.ts): `f` exhibits, `a`
account refs, `from`/`to` days in the display zone, `tz`, `tp=all` (assumed times), `k`
evidence types, `cov` declared export coverage. Moving between tabs keeps it; filter edits
replace history, tab changes and drilldowns push. Selection: `m` (message ref) or `x` (artifact
ref).

| Tab | Component | What it does | Module keys | APIs | e2e | Status |
| --- | --- | --- | --- | --- | --- | --- |
| Overview (`#overview`, default) | `CaseView` + panels in section 3 | Case header and edit, work counts, comparison map, questions, people, message files, ER/AI panels, retention line, link to the detailed workspace. | `ld` (lead under review) | see section 3 | case-map, case-integration, full-site-review | mixed |
| Evidence (`#evidence`) | `EvidencePanel` | Universal artifact table (messages, records, images, video, audio, documents, unsupported), detail pane, review toolbar, export, exhibit builder, redaction. | `vw` (`gallery`/`map`), `x`, `m`, `s`, `sq`, `rv`, `bm`, `tg`, `op`, `mn`, `fc` | `/artifacts`, `/artifacts/view`, `/artifacts/content`, `/evidence/events`, `/evidence/message-view`, `/review/*`, `/search/*`, `/entities/*`, `/file-checks`, `/hash-sets` | case-evidence, case-artifacts, case-artifacts-manifest, case-review, case-search, case-export, case-entities, case-file-checks, case-context, case-gallery, case-locations, case-redaction, case-exhibit-builder, harbour-review-demo | descriptive |
| Timeline (`#timeline`) | `TimelinePanel` | Histogram with brush, time-status counts, heatmap, records behind a bucket/cell/window, undated list, event comparison, turn latency, mixed lanes, Clocks, Reconstruction. | `g`, `b`, `cell`, `ud`, `ev`, `dur`, `x`, `m` | `/timeline`, `/timeline/records`, `/timeline/mixed`, `/heatmap`, `/event-windows`, `/turn-latency`, `/clocks/*`, `/device-logs`, `/device-records`, `/reconstruction` | case-timeline, case-timeline-mixed, case-clocks, case-clocks-followups, case-reconstruction, case-coverage | descriptive; clocks and BT01 lane experimental |
| Communications (`#communications`) | `CommunicationsPanel` (+`EgoView`, `ContactsSection`) | Observed edges of one focus account: one-hop view, paged edge table, evidence drawer for an edge. | `focus`, `et`, `sort`, `edge` | `/communications`, `/communications/edges`, `/communications/edges/{id}/records`, `/communications/accounts` | case-communications | descriptive |
| Reuse (`#reuse`) | `ReusePanel` | Exact, normalized and near-copy passages shared between messages; anchor on one message. | `rr`, `rc`, `rt`, `ra`, `rp` | `/reuse`, `/evidence/message-view` | case-reuse, case-reuse-anchor | experimental ("algorithmic candidate", bounded recall) |
| Writing features (`#writing`) | `WritingFeaturesPanel` | Pooled descriptive ratios with numerator/denominator, stability across halves, contributing records. | `we`, `wl`, `wf`, `wa`, `ws` | `/writing-features`, `/writing-features/records` | case-writing-features | descriptive |
| Style change (`#style`) | `StyleChangePanel` | One account's ordered windows vs an earlier reference; candidate change region or abstention. | `sa`, `ss`, `sr`, `se`, `sw` | `/style-change` | case-style-change | experimental ("no calibrated population") |

Shared chrome of the non-Overview tabs: `ScopeSidebar` (dates, zone, time policy, exhibits,
accounts, evidence types, `CoverageDeclarations`, plus the `sections` slot), `AddExhibit`
(`IntakeQueue`, `FieldMappingPanel`), the live note region and `MessagesExcluded`.

## 3. Overview panels

| Panel | Component | What it does | Keys | APIs | e2e | Status |
| --- | --- | --- | --- | --- | --- | --- |
| Case header and edit | `CaseView` | Name, description, Edit (hidden during a review session). | none | `PATCH /v1/cases/{id}` | full-site-review | descriptive |
| Review session (ER07) | `ReviewSessionPlan`, `ReviewSessionBar` | Plan release stages; the persistent bar records decisions and releases the next stage. Blinding is enforced by the API. | none | `/review-sessions/*` | case-review-session, full-site-review | descriptive (blinding control) |
| Compare in this case | link | Opens the bench in case mode. | `?case=` | none | full-site-review | n/a |
| Work counts | `CaseView` | Exhibits, linked accounts, questions, comparisons. | none | case, manifest | case-integration | descriptive |
| Case search (RP04) | `CaseSearchBar` | Header search over the scope; opens Evidence filtered to hits. | `s`, `sq` | `/search`, `/search/runs/{id}`, `/search/saved` | case-search | descriptive |
| Comparison map | `CaseMap` (in CaseView) | One grid per pair of files; latest verdict per account pair; never chained. | none | case | case-map, full-site-review | validated (shows verdicts) |
| Hypotheses (ER04) | `HypothesesView` (was `HypothesesPanel`) | Competing hypothesis matrices, examiner assertions only. | none | `/hypotheses` | case-hypotheses | descriptive |
| Acquisitions (ER06) | `AcquisitionsView` (was `AcquisitionsPanel`) | Ranks authorized acquisitions by expected information gain from declared probabilities, with sensitivity sweep. | none | `/acquisitions` | case-acquisitions | experimental-labelled ("from declared probabilities") |
| Objections (ER02) | `ObjectionsView` (was `ObjectionsPanel`) | Fixed-rule opposing review over what the case records; examiner decides each objection. | reads `sa`/`ss`/`sr`/`se` | `/objections`, `/objections/review` | case-objections | experimental (fixed rules, not validated on casework) |
| Fragility (ER03) | `FragilityPanel` | Re-runs a supported analysis under declared perturbations; change vs tolerance. | none | `/fragility` | case-fragility | experimental (BT04 plane) / descriptive (timeline counts) |
| Investigation (AI-1) | `InvestigationPanel` | Jobs pinned to a snapshot; deterministic agent writes lead drafts ("Draft, not verified"). | none | `/investigations` | case-investigation | experimental |
| Lead review (AI-3) | `LeadReviewPanel` | Original-first verification of drafted leads; reveal after originals viewed; decide; promote. | `ld` | `/lead-reviews/*` | case-lead-review | descriptive (review workflow) |
| Questions | `CaseView` | Per questioned account, its comparisons (collapsed repeats) with verdict and strength. | none | case | full-site-review | validated |
| People | `CaseView` | Accounts joined by examiner links or pooled as known writing. | none | case | full-site-review | descriptive |
| Message files | `CaseView` | Each message exhibit: id, filename, accounts, messages; count of other exhibits. | none | case, manifest | case-integration, full-site-review | descriptive |
| Sources and derivatives (ER09) | `DependenciesPanel` (+`DependencyGraph`, `DependencyTables`) | Exhibit dependency graph and tables; declare/withdraw derived-from. | none | `/dependencies`, `/dependencies/declarations` | case-dependencies, full-site-review | descriptive |
| Correlation pool (XCASE) | `CorrelationPoolPanel` | Join, switch or leave a named cross-case pool. | none | `/correlation-pool` | case-correlation | descriptive |
| Retention line, detailed workspace link | `CaseView` | Kept-until date; link to `/workspace?case=`. | none | case | none | descriptive |

## 4. Evidence features (inside `#evidence`)

| Feature | Component | What it does | Keys | APIs | e2e | Status |
| --- | --- | --- | --- | --- | --- | --- |
| Table view | `EvidencePanel`, `ArtifactTable`, `searchColumns`, `reviewColumns` | Dated rows in time order, undated apart; one row per artifact. | `x`, `m` | `/artifacts` | case-artifacts, case-evidence | descriptive |
| Gallery view (RP07) | `MediaGallery` | Image thumbnails from audited previews. | `vw=gallery`, `x` | `/artifacts/previews`, `/artifacts/preview` | case-gallery | descriptive |
| Map view (RP08) | `LocationView` | Location points on a local plane plus table; unplottable listed with reason. | `vw=map`, `x` | `/locations` | case-locations | descriptive |
| Search facets (RP04) | `SearchFacets` | Hit counts by type, source, exhibit, field. | `s` | `/search/runs/{id}/rerun` | case-search | descriptive |
| Review facets (RP05) | `ReviewFacets` | Review state, bookmarked, tag counts. | `rv`, `bm`, `tg` | `/review` | case-review | descriptive |
| Mention facets (opt. 11) | `MentionFacets` | Mention type, entity, string-group filters. | `mn` | `/entities` | case-entities | descriptive |
| File checks facets | `FileCheckFacets` (`FileChecks`) | Type mismatch, flag-set match, hide known-good; hash-set import. | `fc` | `/file-checks`, `/hash-sets` | case-file-checks | descriptive |
| Review toolbar (RP05) | `ReviewToolbar` | Bulk review state, tags, bookmarks on selected rows; reopen an operation. | `op` | `/review/bulk`, `/review/ops/{id}` | case-review | descriptive |
| Export selected | `ExportSelected` | Ticked rows or current item to canonical JSON (no message text). | none | `/exports` | case-export | descriptive |
| Exhibit builder (RP09) | `ExhibitBuilder` | Offline review package: originals, previews, opt-in examiner text, ZIP saved byte for byte. | none | `/exhibit-packages` | case-exhibit-builder | descriptive |
| Detail pane | `ArtifactDetail` | One renderer per kind plus the source pivot (Show in source, Timeline, Communications). | `x`, `m` | `/artifacts/view` | case-artifacts | descriptive |
| Message detail | `EvidenceDetail`, `MarkedText` | "Open message" through the audited message view. | `m` | `/evidence/message-view` | case-evidence | descriptive |
| Record detail | `RecordView` | Locator facts; audited cells on request. | `x` | `/artifacts/view` | case-artifacts-manifest | descriptive |
| Image detail | `ImageView`, `PreviewFacts` | Size, hash, audited pixels with region overlays. | `x` | `/artifacts/content` | case-gallery | descriptive |
| Measure tool (BT04) | `MeasureTool`, `MeasureTables`, `MeasureResults` | Plane measurement in an image. | `x` | `/measure/plane` | case-measure | experimental |
| Thread context (RP06) | `ThreadSection` | Thread around a message, Go to. | `m` | `/context/thread` | case-context | descriptive |
| Contacts (RP06) | `ContactsSection` | Contacts of the account. | `m` | `/context/contacts` | case-context | descriptive |
| Mentions | `MentionsSection` | Mentions in the message, link to entities. | `m` | `/entities/mentions`, `/entities/mentions/review` | case-entities | descriptive |
| Seen in other cases (XCASE) | `SeenInOtherCases` | Same hash/value in pooled cases. | `x`, `m` | `/correlations` | case-correlation | descriptive |
| SQLite inspect (LOWLEVEL) | `SqliteInspect`, `SqlitePageBytes` | Pages, freelist, page bytes of a SQLite exhibit. | `x` | `/exhibits/{id}/sqlite-inspect`, `/exhibits/{id}/sqlite-page` | case-sqlite-inspect | experimental |
| Exported artifact parsing (gap 6) | `ExportedArtifactInspect`, `ArtifactBytes` | Plist, registry hive and $MFT export entries, offsets, time basis, parse errors, audited bytes. | `x` | `/exhibits/{id}/artifact-parse`, `/exhibits/{id}/artifact-bytes` | case-exported-artifacts | experimental |
| Sector check (BT05) | `SectorCheck` | Sector-level checks on a record. | `x` | `/sectors/check` | case-sectors | experimental |
| Parser comparison (BT07) | `ParserCompare` | Two parsers over an SMS-backup XML. | `x` | `/exhibits/{id}/parser-compare` | case-parser-compare | experimental |
| Video timing (BT02) | `VideoTiming`, `VideoCorrespondence` | Timing map of a video exhibit. | `x` | `/exhibits/{id}/video-timing`, `/artifacts/resolve` | case-video-timing | experimental |
| Link to hypothesis (ER04) | `LinkToHypothesis` | Adds the selected artifact as a hypothesis source. | `x` | `/hypotheses` | case-hypotheses | descriptive |
| Redaction (RP10) | `RedactPanel`, `RedactEditor` | Redacted copies with leakage checks; approve, export, revoke. | `x` | `/redactions/*`, `/artifacts/derivatives/*` | case-redaction | descriptive |
| Review detail (RP05) | `ReviewDetail` | Item review state, notes, history. | `x`, `m` | `/review/items/{id}`, `/review/notes`, `/review/history` | case-review | descriptive |

## 5. Timeline features (inside `#timeline`)

| Feature | Component | Keys | APIs | e2e | Status |
| --- | --- | --- | --- | --- | --- |
| Histogram with brush | `Histogram` | `g`, `b` | `/timeline` | case-timeline | descriptive |
| Heatmap | `Heatmap` | `cell` | `/heatmap` | case-timeline | descriptive |
| Records behind a selection, undated list | `TimelinePanel` | `b`, `cell`, `ud` | `/timeline/records` | case-timeline | descriptive |
| Event comparison | `EventCompare` | `ev`, `dur` | `/event-windows` | case-timeline | descriptive |
| Turn latency | `LatencyTable` | none | `/turn-latency` | case-timeline | descriptive |
| Mixed lanes and by-type table (RP11) | `TimelineMixed` | `k`, `x`, `m` | `/timeline/mixed` | case-timeline-mixed | descriptive; BT01 lane experimental |
| Clocks (BT01) | `ClocksPanel`, `ClockDeclarations`, `DeviceLogs` | none | `/clocks/*`, `/device-logs`, `/device-records`, `/clock-declarations` | case-clocks, case-clocks-followups | experimental |
| Reconstruction (Phase 08) | `ReconstructionPanel`, `ReconstructionTables` | none | `/reconstruction` | case-reconstruction | experimental-labelled (inferred order kept apart from observations) |
| Coverage declarations | `CoverageDeclarations` (scope sidebar) | `cov` | activity routes | case-coverage | descriptive |

## 6. Legacy case workspace (`/workspace`)

| Part | Component | What it does | e2e | Status |
| --- | --- | --- | --- | --- |
| Case bar | `CaseBar`, `CaseHistory` | Saved case pick, save, history, export setup. | workspace-history, workspace-cases | descriptive |
| File grid | `FileGrid`, `FileTags` | One card per file: facts and "usable as". | workspace-mock, workspace-tags | descriptive |
| File detail | `FileDetail`, `FileDescription`, `AccountPreview` | File facts, description, account preview. | workspace-describe, workspace-aliases | descriptive |
| Field mapping | `FieldMappingPanel` | Map CSV/JSON fields; A4 proposals. | workspace-mapping | descriptive |
| Removed text | `RemovedText` | Review text removed by cleaning. | workspace-removed | descriptive |
| Aliases | `AliasPanel` | Account links with basis; A6 suggestions. | workspace-aliases, aliases | descriptive |
| Pooling | `PairOptions` | Pool linked accounts into one side. | workspace-pooling | descriptive |
| Pair review | `CaseWorkspace`, `CheckItem`, `ReviewWarnings`, `Alternatives` | Evidence-quality checks before Compare. | workspace-evidence, workspace-describe, workspace-review | descriptive |
| Technical email | `CaseWorkspace` | Register declared per comparison. | workspace-technical | descriptive |
| Agent panel | `AgentPanel` | Local assistant proposes; examiner approves. | workspace-agent | experimental (assistant) |
| Notes | `CaseNotes` | Case notes with revisions. | workspace-notes | descriptive |
| Grammar view | `GrammarView` | Unused on main (no importer). | none | n/a |

## 7. Bench and report parts

| Part | Component | e2e | Status |
| --- | --- | --- | --- |
| Bench | `ComparisonBench`, `BenchParts` | bench | validated |
| Spec panel (T02) | `SpecPanel`, `useSpec` | bench, cross-compare | descriptive |
| Bench result | `BenchResult`, `Fact` | bench, workflow | validated |
| Message reader | `Reader` (root layout) | reader | descriptive |
| Cross-compare results | `CrossResults` | cross-compare | experimental |
| Comparison report | `WorkspaceReport`, `lib/reportFormat.ts` | workspace-report | validated |

## 8. Global parts

| Part | Component | Status |
| --- | --- | --- |
| Site bar | `SiteNav` (Compare, Cross-compare, Cases, Lab, Research, About) | n/a |
| Skip link, focus styles | `app/layout.tsx`, `globals.css` | n/a |
| Reader dock | `ReaderProvider` | descriptive |

## 9. Capabilities with no page of their own

Measure, SQLite inspect, Sector check, Parser comparison, Video timing, Seen in other cases,
Redaction, Exhibit builder, Export selected, Link to hypothesis, review toolbar and facets live
inside Evidence (detail pane or toolbar). Clocks, Reconstruction, Event comparison and Turn
latency live inside Timeline. Their new homes keep them there and also list them in the module
registry as context tools (see route-map.md).
