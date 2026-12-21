# Redesign coverage: every inventory item, its new home, and the spec that exercises it

Source list: [inventory.md](inventory.md) (main at 06a28ae). Each row names the item as the
inventory does, where it lives in the case-first UI on `redesign`, and the Playwright spec (in
`apps/web/e2e/`) that reaches and exercises it there. Since #98 no case panel is hosted; the
legacy `/workspace` and `/report` pages keep older internals under an entry bar.

Reachability proof, besides the per-item specs:

- `redesign-shell.spec.ts` "every listed module opens a working destination" clicks every link of
  the case section navigation (generated from the module registry) and fails on any page error
  or case error.
- `redesign-acceptance.spec.ts` is the acceptance walkthrough of `docs/roadmap/case-first-ui.md`
  (Cases > sample case > search > inspect > Timeline > Back > bookmark > Compare draft > finding
  > report > citation back), then absent models, an expired link, an unsupported exhibit, and the
  main screens at 1280, 1440 and 1920 px.

## 1. Routes

| Item | New location | Spec |
| --- | --- | --- |
| `/` comparison bench (no case) | `/compare` (Cases > "Compare outside a case"); `/` is now Cases | redesign-shell, bench |
| `/?case=` bench in a case | redirect to Case > Analysis > Authorship > Compare, `/case/<id>/compare` (spec, pair, q, k kept) | redesign-shell, bench, workflow |
| `/search` Cross-compare | `/search?case=` redirects to `/case/<id>/cross-compare`; without a case, Cases with a prompt | redesign-shell, cross-compare |
| `/case` saved cases | redirect to `/` (Cases) | redesign-shell, workspace-cases |
| `/case/[id]` and every `#<tab>` | same URL; the section comes from the registry | redesign-shell ("old case hashes"), case-* specs |
| `/workspace?case=` | unchanged route with the legacy entry bar; Overview > Resume > "Case record" | redesign-global, workspace-* (14 specs) |
| `/report/[jobId]` | unchanged route with the legacy entry bar; Reports > Comparison reports and the Authorship inspector link it | redesign-global, workspace-report, workflow |
| `/lab` | Processing > Requests | lab-requests, redesign-global |
| `/lab/[case]/[request]` | Processing > a request (Request, Retention policy, Processing runs, Request trail) | lab-requests, redesign-global |
| `/about` | Settings > About | full-site-review |
| `/research`, `/research/run`, `/research/compare` | Settings > Methods and validation | research-workbench |
| `/research/errors` | Settings > Methods and validation > Error explorer | research-errors |
| `/research/failures` | Settings > Methods and validation > Method failures | research-failures |
| `/research/precedents` | Settings > Methods and validation > Precedents | research-precedents |
| `/mock/workspace…` redirects | unchanged (`next.config.ts`) | workspace-mock |

## 2. Case tabs

| Item | New location | Spec |
| --- | --- | --- |
| Overview tab | Overview (`#overview`): Case brief, Progress, Resume, Exhibits, Recent activity | redesign-shell, case-integration, redesign-acceptance |
| Evidence tab | Evidence > All artifacts (`#evidence`) | case-evidence, case-artifacts, redesign-evidence |
| Timeline tab | Timeline (`#timeline`) | case-timeline, redesign-timeline-connections |
| Communications tab | Connections > Communications (`#communications`) | case-communications, redesign-timeline-connections |
| Reuse tab | Analysis > Content reuse (`#reuse`) | case-reuse, case-reuse-anchor |
| Writing features tab | Analysis > Writing characteristics (`#writing`) | case-writing-features, analysis-text |
| Style change tab | Analysis > Style change (`#style`) | case-style-change, analysis-text |
| Scope sidebar, Add exhibit, intake queue | the case scope bar and the module's filter column; + Add exhibit | case-integration, case-intake, case-coverage |

## 3. Overview panels

| Item | New location | Spec |
| --- | --- | --- |
| Case header and edit | Case header (identity, switcher, search, scope) + Overview > Case brief | redesign-shell, full-site-review |
| Review session (ER07) | Case header action + the persistent session bar under the header | case-review-session, full-site-review |
| Compare in this case | Analysis > Authorship > Compare; Overview > Resume | redesign-shell, analysis-text |
| Work counts | Overview > Progress | case-integration |
| Case search (RP04) | Case header search, every section | case-search, redesign-evidence, redesign-acceptance |
| Comparison map | Analysis > Authorship > Comparison map | case-map, analysis-text |
| Hypotheses (ER04) | Findings > Hypotheses (`#hypotheses`, `hq`, `he`) | case-hypotheses, redesign-findings-2 |
| Acquisitions (ER06) | Findings > Acquisition planning (`#acquisitions`, `ac`) | case-acquisitions, redesign-findings-2 |
| Objections (ER02) | Findings > Objections (`#objections`, `ob`) | case-objections, redesign-findings-2 |
| Fragility (ER03) | Analysis > Fragility (`#fragility`) | case-fragility, redesign-analysis-media |
| Investigation (AI-1) | Findings > Leads (`#leads`, jobs and lead summaries: id, status, cited count; queue by id) | case-investigation, case-findings, case-lead-send-to-review |
| Lead review (AI-3) | Findings > Leads, review pane (`ld`) | case-lead-review, case-lead-send-to-review |
| Questions | Analysis > Authorship > Comparisons table | analysis-text, full-site-review |
| People | Analysis > Authorship > People | analysis-text, full-site-review |
| Message files | Overview > Exhibits (every exhibit, inspector on select) | redesign-shell, redesign-global, case-integration |
| Sources and derivatives (ER09) | Connections > Sources and derivatives (`#dependencies`) | case-dependencies |
| Correlation pool (XCASE) | Connections > Other cases (`#pool`) | case-correlation |
| Retention line, detailed workspace link | Overview > Case brief (Kept until) and Resume > Case record | redesign-global |

## 4. Evidence features

| Item | New location | Spec |
| --- | --- | --- |
| Table view | Evidence > All artifacts (`ArtifactTable` in the design-system table) | case-artifacts, redesign-evidence |
| (new) Conversations | Evidence > Conversations (`vw=conv`, `cv`) | redesign-evidence, redesign-acceptance |
| (new) Files | Evidence > Files (`vw=files`) | redesign-evidence, redesign-acceptance |
| Gallery view (RP07) | Evidence > Media (`vw=gallery`) | case-gallery |
| Map view (RP08) | Evidence > Locations (`vw=map`) | case-locations |
| Search facets | Evidence facet bar > Search | case-search |
| Review facets | Evidence facet bar > Review | case-review, redesign-evidence |
| Mention facets | Evidence facet bar > Mentions | case-entities |
| File checks facets, hash-set import | Evidence facet bar > File checks | case-file-checks |
| Review toolbar | Evidence selection row beside the count (review states, Tag, Bookmark, Export, Build exhibit, Compare selected, pivots) | case-review, redesign-evidence, redesign-acceptance |
| Export selected | Evidence selection row > Export selected | case-export, lab-requests |
| Exhibit builder (RP09) | Evidence selection row > Build exhibit; recorded in Reports > Packages and exports | case-exhibit-builder |
| Detail pane | the shell Inspector, `ItemInspector` (every section) | redesign-inspector, redesign-acceptance |
| Message detail | Inspector > Message text ("Open message", audited) | case-evidence, redesign-acceptance |
| Record detail | Inspector > Record | case-artifacts-manifest |
| Image detail | Inspector > Image | case-gallery |
| Measure tool (BT04) | Analysis > Multimedia examination > Image measurement (`mt`), and the image inspector | case-measure, redesign-analysis-media |
| Thread context (RP06) | Inspector > Thread | case-context, redesign-acceptance |
| Contacts (RP06) | Connections > Communications > Contacts | case-context, case-communications |
| Mentions | Inspector > Mentions | case-entities |
| Seen in other cases | Inspector > Seen in other cases (full length, no inner scroll) | case-correlation |
| SQLite inspect | Inspector > Examination tools (wide mode) | case-sqlite-inspect, redesign-inspector |
| Exported artifact parsing (gap 6) | Inspector > Examination tools (wide mode) | case-exported-artifacts |
| Sector check (BT05) | Analysis > Multimedia examination > Sector check, and the record inspector | case-sectors, redesign-analysis-media |
| Parser comparison (BT07) | Inspector > Examination tools | case-parser-compare |
| Video timing (BT02) | Analysis > Multimedia examination > Video timing, and the video inspector | case-video-timing, redesign-analysis-media |
| Link to hypothesis | Inspector > Hypotheses | case-hypotheses |
| Redaction (RP10) | Inspector > Redaction | case-redaction |
| Review detail | Inspector > Review | case-review, redesign-acceptance |

## 5. Timeline features

| Item | New location | Spec |
| --- | --- | --- |
| Histogram with brush | Timeline > chart; brush > "Use as date range" (`r`) | case-timeline, redesign-timeline-connections |
| Heatmap | Timeline > Weekday × hour | case-timeline, case-integration |
| Records behind a selection, undated list | Timeline > Dated records, Undated records; the selected record in the shared ItemInspector with its placement | case-timeline, case-timeline-mixed, redesign-acceptance |
| Event comparison | Timeline > Event comparison | case-timeline |
| Turn latency | Timeline > Turn latency (a conversation in the inspector) | case-timeline |
| Mixed lanes and by-type table | Timeline > type lanes, Counts by evidence type | case-timeline-mixed |
| Clocks (BT01) | Analysis > Clock reconciliation (`#clocks`); its lane shown in the Timeline | case-clocks, case-clocks-followups |
| Reconstruction | Analysis > Event reconstruction (`#reconstruction`) | case-reconstruction, redesign-analysis-media |
| Coverage declarations | the scope's coverage declarations | case-coverage |

## 6. Legacy case workspace (`/workspace`)

All of it is reachable from Overview > Resume > Case record (legacy entry bar, "Return to the
case"), unchanged inside.

| Item | Spec |
| --- | --- |
| Case bar, history | workspace-history, workspace-cases |
| File grid, tags | workspace-mock, workspace-tags |
| File detail, description, account preview | workspace-describe, workspace-aliases |
| Field mapping | workspace-mapping |
| Removed text | workspace-removed |
| Aliases | workspace-aliases, aliases |
| Pooling | workspace-pooling |
| Pair review | workspace-evidence, workspace-describe, workspace-review |
| Technical email | workspace-technical |
| Agent panel | workspace-agent |
| Notes | workspace-notes |
| Grammar view | unused on main (no importer); nothing to reach |

## 7. Bench and report parts

| Item | New location | Spec |
| --- | --- | --- |
| Bench | Analysis > Authorship > Compare (and `/compare` outside a case) | bench, analysis-text |
| Spec panel (T02) | Compare > Run (a pinned specification) | bench, cross-compare |
| Bench result | Compare > Result | bench, workflow |
| Evidence checks | Compare > Run, on the design system (outlined box, SVG icons, labelled review) | bench, workflow |
| Message reader | root layout reader dock ("Read") | reader |
| Cross-compare results | Analysis > Authorship > Cross-compare | cross-compare, analysis-text |
| Comparison report | `/report/<jobId>`, linked from Reports and Authorship | workspace-report, workflow |

## 8. Global parts

| Item | New location | Spec |
| --- | --- | --- |
| Site bar | global navigation: Cases, Processing, Settings | redesign-shell |
| Skip link, focus styles | app layout | full-site-review |
| Reader dock | root layout | reader |

## 9. Capabilities without a page of their own

Each is listed above under its new place: Measure, SQLite inspect, Sector check, Parser
comparison, Video timing, Seen in other cases, Redaction, Exhibit builder, Export selected, Link
to hypothesis, the review toolbar and facets (Evidence and the Inspector); Clocks and
Reconstruction (Analysis); Event comparison and Turn latency (Timeline).

## Not yet redesigned (reachable, older internals)

- `/workspace` and `/report/<jobId>` internals (entry bar only).
- The research pages' own components (restyled onto the tokens, not rebuilt on DataTable).
