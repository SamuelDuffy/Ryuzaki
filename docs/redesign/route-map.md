# Route map: every item's new home

Source list: [inventory.md](inventory.md). New structure:

- **Global**: Cases (`/`, default landing), Processing (`/lab`), Settings (`/settings`).
- **Case sections** (`/case/<id>`): Overview, Evidence, Timeline, Connections, Analysis,
  Findings, Reports.

Inside a case the location stays in the URL hash, `#<module>?<scope>&<module keys>`, exactly
as before (lib/caseScope.ts). The module id is the hash tab, so every bookmarked
`/case/<id>#evidence…`, `#timeline…`, `#communications…`, `#reuse…`, `#writing…`, `#style…`
and `#overview` link still opens the same view with the same scope and selection. The section
is derived from the module through the registry (apps/web/lib/modules/registry.ts). Two
Authorship modes need a full page and live at path routes under the same case layout:
`/case/<id>/compare` and `/case/<id>/cross-compare`. The case shell (header, section nav,
inspector, scope) stays mounted across both kinds of route.

Status column: **migrated** = rebuilt on the new design system in this PR; **hosted** = the
existing implementation runs unchanged inside the new shell, waiting for its module agent.

## 1. Routes

| Old route | New home | Handling | Status |
| --- | --- | --- | --- |
| `/` (bench, no case) | `/compare` (stand-alone bench, reached from Cases > "Compare outside a case") | `/` is now Cases | hosted |
| `/?case=<id>[&spec\|pair\|q\|k]` | Case > Analysis > Authorship > Compare, `/case/<id>/compare?…` | server redirect in `app/(workspace)/page.tsx`; `spec`, `pair`, `q`, `k` kept when valid, everything else dropped; encoded ids decoded once | hosted |
| `/?case=<not a case id>` | Cases with the notice "That link named a case that is not valid. Choose a case to continue." | `?notice=invalid-case` | migrated |
| `/search?case=<id>` | Case > Analysis > Authorship > Cross-compare, `/case/<id>/cross-compare` | server redirect | hosted |
| `/search` (no or invalid case) | Cases with "Choose a case to open Cross-compare."; the case links then open its Cross-compare | `?intent=cross-compare` | migrated |
| `/case` | `/` (Cases) | `next.config.ts` redirect | migrated |
| `/case/<id>` and `#<old tab>` | same URL; section from the registry | no redirect needed | shell migrated |
| `/workspace?case=` | unchanged route inside the app shell; listed under Overview as "Case record" | kept until Overview/Findings restore notes, aliases and history | hosted |
| `/report/<jobId>?known&questioned&case` | unchanged route inside the app shell; listed in Case > Reports | kept | hosted |
| `/lab`, `/lab/<case>/<req>` | Processing (global nav item "Processing" points at `/lab`) | no redirect | hosted |
| `/about` | Settings > About | no redirect; Settings is marked active | hosted |
| `/research`, `/research/run`, `/research/compare`, `/research/errors`, `/research/failures`, `/research/precedents` | Settings > Methods and validation | no redirect; Settings is marked active | hosted |
| `/mock/workspace…` | unchanged redirects | `next.config.ts` | n/a |

Research pages: they describe how the installed method was validated (run registry,
metrics with intervals, error explorer, documented failures, precedents). They are not case
work and not jobs, so they belong in neither Cases nor Processing. Settings already lists the
installed models and tools; the validation record of those models sits beside them as
**Settings > Methods and validation**, read-only. Analysis modules link their validation gate
there, so the evidence for a gate is one click from where it applies.

## 2. Case tabs and Overview panels

| Old place | New section > module | Hash / route | Status |
| --- | --- | --- | --- |
| Overview tab: header, edit, counts | CaseHeader (identity, switcher, search, scope) + Overview > Case brief and Progress | `#overview` | migrated |
| Overview: Review session plan and bar | CaseHeader action + persistent bar under the header (every section) | shell | migrated |
| Overview: Compare in this case | Analysis > Authorship > Compare; Overview "Resume" links | `/case/<id>/compare` | hosted |
| Overview: Message files | Overview > Exhibits table (all exhibits from the manifest, inspector on select) | `#overview` | migrated |
| Overview: retention line, detailed workspace link | Overview > Case brief (Kept until, Case record link) | `#overview` | migrated |
| Overview: Comparison map, Questions, People | Analysis > Authorship (results) | `#authorship` | hosted (extracted unchanged) |
| Overview: Hypotheses (ER04) | Findings > Hypotheses | `#hypotheses` (`hq` question, `he` entry) | migrated |
| Overview: Objections (ER02) | Findings > Objections | `#objections` (`ob` objection) | migrated |
| Overview: Investigation (AI-1) + Lead review (AI-3) | Findings > Leads | `#leads` (keeps `ld`) | hosted |
| Overview: Acquisitions (ER06) | Findings > Acquisition planning | `#acquisitions` (`hq` question, `ac` candidate) | migrated |
| Overview: Fragility (ER03) | Analysis > Fragility | `#fragility` | hosted |
| Overview: Sources and derivatives (ER09) | Connections > Sources and derivatives | `#dependencies` | hosted |
| Overview: Correlation pool (XCASE) | Connections > Other cases | `#pool` | hosted |
| Case search (RP04) | CaseHeader, every section | shell | hosted (component reused) |
| Evidence tab | Evidence > All | `#evidence` | hosted |
| Evidence Gallery (RP07) | Evidence > Media | `#evidence?vw=gallery` | hosted |
| Evidence Map (RP08) | Evidence > Locations | `#evidence?vw=map` | hosted |
| Evidence Conversations, Files views | Evidence > Conversations, Files | not listed until the Evidence agent adds a view key that does not change the shared type scope | registered, unavailable |
| Evidence detail pane and its sections (message, record, image, thread, contacts, mentions, seen in other cases, review detail, link to hypothesis, redaction, file checks) | Inspector (right) | `x`, `m` | hosted (still in Evidence's own pane) |
| Measure (BT04), Video timing (BT02) | Analysis > Multimedia examination (context tools on an image or video selection) | inspector | hosted |
| SQLite inspect, Sector check (BT05), Parser comparison (BT07) | Analysis > Low-level examination (context tools on a record or exhibit) | inspector | hosted |
| Review toolbar, facets, Export selected, Exhibit builder (RP09) | Evidence (SelectionBar actions); Exhibit builder also listed under Reports | `#evidence` | hosted |
| Timeline tab (histogram, heatmap, records, undated, event comparison, latency, mixed lanes) | Timeline | `#timeline` | hosted |
| Timeline: Clocks (BT01) | Timeline (kept), also Analysis > Clock reconciliation pointing there | `#timeline` | hosted |
| Timeline: Reconstruction (Phase 08) | Analysis > Event reconstruction | `#reconstruction` | hosted |
| Communications tab | Connections > Communications | `#communications` | hosted |
| Reuse tab | Analysis > Content reuse | `#reuse` | hosted |
| Writing features tab | Analysis > Writing characteristics | `#writing` | hosted |
| Style change tab | Analysis > Style change | `#style` | hosted |
| Scope sidebar, Add exhibit, intake queue | the module's filter column (Evidence, Timeline, Communications, Reuse, Writing, Style) | unchanged | hosted |
| (new) Analysis index | Analysis: one table of every analysis module with status, inputs, scope and availability | `#analysis` | migrated |
| (new) Reports | Reports > Comparison reports (each opens `/report/<job>`), Exhibit packages (opens Evidence builder) | `#reports` | migrated |

## 3. Bench, cross-compare, workspace, report

| Old | New | Status |
| --- | --- | --- |
| `ComparisonBench` with case | Analysis > Authorship > Compare (`/case/<id>/compare`) | hosted |
| `ComparisonBench` without case | `/compare` | hosted |
| `CrossCompare` | Analysis > Authorship > Cross-compare (`/case/<id>/cross-compare`) | hosted |
| `CaseWorkspace` parts (case bar, file grid, file detail, mapping, removed text, aliases, pooling, pair review, technical email, agent panel, notes) | `/workspace?case=` inside the app shell, linked from Overview > Case record | hosted |
| `GrammarView` (no importer on main) | not routed; registered as unavailable | n/a |
| `WorkspaceReport` | `/report/<job>`, listed under Reports | hosted |
| Message reader | root layout, unchanged | hosted |

## 4. Global

| Old | New |
| --- | --- |
| `SiteNav` (Compare, Cross-compare, Cases, Lab, Research, About) | `GlobalNav`: Cases, Processing, Settings. Compare and Cross-compare leave primary navigation. `SiteNav` renders nothing inside the shell; module agents delete their `<SiteNav />` when they migrate. |
| Lab | Processing |
| Research, About | Settings > Methods and validation, Settings > About |
| (new) Settings > Preferences | theme, density, display zone for global lists (per viewer, local storage) |
| (new) Settings > Models | `/v1/models`: installed model profiles and availability |

## 5. Legacy handling tests

`apps/web/e2e/redesign-shell.spec.ts` covers: `/?case=` with `spec`, `pair`, `q`/`k` and an
encoded id; `/?case=` invalid; `/search?case=`; `/search`; `/case`; old hashes
(`#evidence`, `#communications`, `#reuse`, `#writing`, `#style`, `#overview`) landing in
their sections with scope preserved; reload and Back.
