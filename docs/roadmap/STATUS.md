# Roadmap status

Coordination file for agents working on docs/roadmap/. Keep it short and update it when a PR
opens or merges. Ownership: Claude lanes own application engineering, integration, UX and
testing. Codex owns independent research and experiments (`experiments/forensic_research/`,
preserved as is). Experimental findings never become validated conclusions without supporting
research. Do not deploy.

Architecture rule (owner, 2026-12-18): shared infrastructure must allow video, audio, images,
device records and physical evidence alongside text. Do not couple case-level contracts to
messages or authorship comparisons. New evidence kinds extend the Phase 01 ref pattern:
- video: stream plus frame PTS in its time base;
- audio: stream plus a half-open sample range;
- image: a polygon in pixel coordinates;
- tables: a native record id or source row.

## Done
| Phase | Work | PR | Tests at merge |
| --- | --- | --- | --- |
| 01 | Steps 1–3: evidence contracts, import projection, evidence events API | #10 | CI green |
| 01 | Step 4: Evidence tab. Step 5: export boundary (`POST /exports`) | #17 via #20 | 1,649 fast, 148 e2e |
| 02 | Handoff 1: timeline buckets and drilldown API | #12 | CI green |
| 02 | Handoff 3 API: heatmap, event windows, turn latency | #15 | 1,342 fast |
| 03 | Reuse retrieval and benchmark (held-out gate passed), `GET /reuse` | #22 via #23 | CI green |
| 04 | Style-change contracts, scan and route; synthetic smoke only; claim OFF | #18 via #20 | 1,649 fast, 148 e2e |
| 05 | Communications edges, ego query, drilldown, importer capabilities | #19 via #20 | 1,649 fast, 148 e2e |
| 09 | Writing-features profile and records (descriptive only) | #21 via #23 | CI green |
| Demo | Harbour Dispatch demo case (6 exhibits), seed script, API walkthrough | #24 | 1,659 fast |
| UI | Case workspace: scope sidebar, Evidence table, Timeline, Communications, Reuse, Writing features, Style change (owner approved layout) | #25 | 157 e2e |
| — | Forum: withhold SUPPORTS for same-conversation pairs or unknown separation (guard `1978de4`) | #13 | 142 e2e |
| — | Round-3 web fixes | #14 | 32 e2e |

## In progress
| Work | Lane |
| --- | --- |
| Integration/UX review with Playwright, and the final screenshot gallery | `integration-review` |

## Next (owner priority, 2026-12-18)
1. Finish active lanes: integration review and gallery, BT01 first slice, coverage-declaration UI,
   reuse anchored search, writing-features sensitivity, worktree cache investigation.
2. **Review platform RP01–RP05** (review-platform.md), as complete vertical slices. Reuse the
   existing modules: no duplicate Evidence, Timeline, Communications or Reuse views; shared
   components, one navigation and synchronized evidence selection.

   | Task | Depends on | Lane |
   | --- | --- | --- |
   | RP01 Mixed-source manifest and typed artifact references | Phase 01; absorbs BT01's device-record ref | first |
   | RP02 Durable intake queue | RP01 | parallel with RP03 |
   | RP03 Universal artifact table and native detail | RP01 | parallel with RP02 |
   | RP04 Indexed case search with discovery breadcrumbs | RP01, RP03 | parallel with RP05 |
   | RP05 Record tags, bookmarks, notes and review states | RP03 | parallel with RP04 |

   Then demonstrate the integrated workflow before RP06+.
3. BT01 experimental clock lane in the Timeline (first slice in progress).

## Backlog (not started)
| Item | Brief | Depends on |
| --- | --- | --- |
| 06 Multiple authors | research-gated | Phase 04 controls, independent ground truth |
| 07 Multimodal | research-gated | frozen text-only baseline |
| 08 Reconstruction, 10 Cross-platform, 11 Entities | optional briefs | Phase 01 |
| BT02 Original video timing | beyond-text.md | Phase 01 video locators; feeds BT01 |
| BT03 Audio discontinuity candidates | beyond-text.md | audio locators; detection/false-alert gate |
| BT04 Single-plane photogrammetry | beyond-text.md | image locators; held-out check lengths |
| BT05 Historical cell-sector consistency | beyond-text.md | dated row provenance |
| BT06 Partial footwear retrieval | beyond-text.md | image provenance; ShoeCase rights; shoe-disjoint eval |
| BT07 Dual mobile-export parsers | beyond-text.md | row provenance |
| ER01 Precedent explorer (P2) | examination-review.md | authorized corpus manifest |
| ER02 Virtual opposing expert (P1) | examination-review.md | ER04 |
| ER03 Evidence fragility (P1) | examination-review.md | reproducible analysis adapter |
| ER04 Competing hypothesis matrix (P1) | examination-review.md | Phase 01 |
| ER05 Failure retrieval (P2) | examination-review.md | rights-verified reference corpus |
| ER06 Acquisition recommendations (P2) | examination-review.md | ER04, ER09 |
| ER07 Sequential disclosure / blinding (P1) | examination-review.md | Phase 01 access contracts |
| ER08 Linguistic accommodation (P2, research) | examination-review.md | Phases 02, 04, 05 |
| ER09 Evidence dependency graph (P1) | examination-review.md | Phase 03 reuse annotations |
| ER10 Ground-truth simulator (P1) | examination-review.md | Phase 01 import contracts |
| RP06–RP12 (context views, media gallery, locations, exhibit builder, redaction, combined timeline, workflow CI) | review-platform.md | RP01–RP05 |
| Lab operations and advanced examination | lab-and-examination.md | lab access model |

## Known product gaps
- Full-site review (#68):
  - Location points follow one time rule in every view: explicit with an offset, assumed (read
    as UTC) without one, undated when absent. This bumped `ARTIFACT_TIME_REVISION` to 3 and
    `LOCATIONS_REVISION` to 2.
  - "Export selected" exports the ticked rows (`selection` export item).
  - Non-message exhibits still have no file name in the manifest.
- There is no UI to declare export coverage; the API accepts declarations.
- Reuse re-runs on every visit (about 11 s at 100k messages), and there is no "find matches for
  this message" entry point.

## Research dependencies (Codex; see experiments/forensic_research/README.md)
| Area | Status from research | Product consequence |
| --- | --- | --- |
| Forum same-conversation | The 2016 recheck failed the same-conversation false-SUPPORTS gate; a fresh cohort eligibility audit is next (`forum_next/`) | Guard stays on (#13). Scores and thresholds are unchanged |
| Style change (04) | Synthetic benchmark, scanner smoke, PAN 2025 pilot and falsification controls (`style/`, `style_controls/`). Writer-disjoint case validation is pending | Case claim stays OFF. Result stays labelled exploratory |
| Multiple writers (06) | Synthetic only. A labeled cohort is pending | Not started in product |
| Fusion (07) | Synthetic Cllr recovered the planted signal; IRC lineage is missing | Not started in product |
| Evidence fragility / robustness | Synthetic and Wiki Talk pilots (`robustness/`, `scorer_fragility/`) | Informs ER03 later |
| Reuse (03) | Gate passed on synthetic generators only | Labelled algorithmic candidate. Real-export validation pending |
| Writing features (09) | Descriptive only | No claim beyond description |
| Communications (05) | Discord chat-type mapping unverified on a real export | Direct edges carry the importer's basis |
| BT01 clocks | Synthetic proof; bounds depend on the supplied error ranges and the affine model | Experimental lane only; no real-evidence use before timing checks |
| PAN successor (`pan_next/`) | Benchmark design | Not used by the product |

## Rules for agents
- CLAUDE.md non-negotiables apply.
- No Astra or Codex calls from Claude lanes.
- Do not edit `experiments/forensic_research/`.
- Stage explicit paths.
- Regenerate `apps/api/openapi.json` and `apps/web/lib/api/schema.d.ts` after API changes.
