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
| — | Email To/Cc/Bcc as explicit recipient edges | #35 | CI green |
| 02 | Declared coverage UI | #36 | 167 e2e |
| 03 | Anchored "find matches for this message", client-side result memo | #34 | CI green |
| 09 | Writing-features reuse sensitivity (handoff 3) | #31 | CI green |
| BT01 | Clock reconciliation first slice (offset only, experimental) | #33 | CI green |
| RP01 | Mixed-source manifest, typed artifact refs, single case snapshot | #37 | CI green |
| RP02 | Durable intake queue (kill/resume verified) | #39 | CI green |
| RP03 | Universal artifact table (Evidence tab generalized) | #38 | CI green |
| RP04 | Indexed case search (FTS5 per case), breadcrumbs, OCR derivatives | #40 | CI green |
| RP05 | Record tags, bookmarks, notes, review states | #41 | CI green |
| RP06 | Threads, contacts, calls, attachments | #45 | CI green |
| RP07 | Media gallery, safe previews | #47 | CI green |
| RP08 | Location map with precision (local, no tiles) | #52 | CI green |
| RP09 | Exhibit builder, offline verifiable review package | #61 | CI green |
| RP10 | Redacted derivatives with leakage checks | #62 | CI green |
| RP11 | Combined timeline across evidence kinds, linked views | #53 via #67 | CI green |
| RP12 | Mixed-evidence benchmark, workflow CI, flake fixes | #44 | CI green |
| Demo | Integrated RP01–RP05 review workflow (Playwright) | #56 | CI green |
| BT02 | Video timing map from MP4 boxes (experimental) | #63 via #67 | CI green |
| BT04 | Single-plane photogrammetry (experimental) | #55 | CI green |
| BT05 | Cell-sector record consistency (experimental) | #50 | CI green |
| BT07 | Dual mobile-export parsers (experimental) | #46 | CI green |
| ER01 | Precedent explorer (Research) | #49 | CI green |
| ER02 | Opposing-expert objections (rule-based) | #59 via #67 | CI green |
| ER03 | Evidence fragility | #60 via #67 | CI green |
| ER04 | Competing hypothesis matrix | #48 | CI green |
| ER05 | Method-failure retrieval (Research) | #43 | CI green |
| ER06 | Acquisition ranking by information gain | #58 via #67 | CI green |
| ER07 | Sequential disclosure / blinded review sessions | #51 via #67 | 2,298 fast |
| ER09 | Evidence dependency graph | #54 via #67 | CI green |
| ER10 | Ground-truth simulator | #42 | CI green |
| — | Native account keys (same-name users no longer pooled) | #57 | CI green |
| — | Performance at 100k artifacts (warm page 19 ms, search 0.49 s) | #64 | byte-identical |
| — | One image-metadata reader | #65 via #67 | CI green |
| — | Redacted copies in exhibit packages | #66 via #67 | CI green |
| — | Full-site Playwright review: 16 fixes, owner-delegated visual decisions, Export selected, one location-time rule | #68 | 229 e2e |
| — | Internal identifiers renamed to ryuzaki_* (re-runnable script, compatibility shims; artifacts and version strings keep the old name) | #70 | CI green |
| BT01 | Follow-ups: linear drift with a feasible rate range, saved versioned clock declarations, device-log upload (experimental) | #72 | CI green |
| — | Review leftovers: exhibit file names in the manifest, declared transcodes, unrelated exhibits listed, Communications honours the time policy | #73 | 230 e2e |
| — | Flakes fixed at the root: redaction region race, reuse search duplicate, lab retry history race | #71, #74, #89 | CI green |
| AI-1 | Investigation jobs: read-only scoped tools, deterministic baseline, local-model slot off by default (experimental) | #75 via #85 | CI green |
| AI-2 | Investigator evaluation harness and predeclared release gate; five test families including exculpatory and contradiction cases | #79 via #85, #87 | CI green |
| AI-3 | Originals-first lead verification; lead summaries without interpretation; queue by id | #76 via #85, #98 | CI green |
| — | Lead drafts v2 (typed claim, observed detail, creation offset) and Send to review | #88 | CI green |
| LAB | Examination requests, lab queue, processing runs, retention policies | #83 via #85 | CI green |
| 11 | Entities, first slice: email addresses and handles with exact spans, no silent merging | #81 via #85 | CI green |
| 08 | Reconstruction, first slice: Discord exports joined on native ids, conflicts shown (experimental) | #82 via #85 | CI green |
| — | File triage: type mismatch detection and known-file hash sets | #84 via #85, #86 | CI green |
| — | Cross-case correlation in opt-in pools (identifiers only, audited in both cases) | #77 via #85 | CI green |
| — | SQLite and WAL inspection with byte offsets and hex view (experimental) | #80 via #85 | CI green |
| UI | Case-first redesign: shell, design system, module registry, all sections migrated, findings and reports, QA pass (docs/redesign/coverage.md) | #90–#99 via #100 | 293 e2e |

## In progress
Codex's research handoff (experiments/forensic_research/HANDOFF.md), built as examiner tooling only. There is no automated research output in cases; diagnostics sit under Settings > Methods and validation with their unmet gates.

| Work | Branch |
| --- | --- |
| BT03 audio: original-sample playback, waveform, examiner discontinuity marking, recording conditions | bt03-audio-review |
| BT06 footwear: quality record, examiner-aligned side-by-side comparison, gallery completeness | bt06-footwear-review |
| 06 author boundaries: examiner boundary review and grouping; research view of the PAN results | p06-boundary-review |
| 10 cross-platform: ordered known/questioned specification, eligibility diagnostics, enrollment counts | p10-cross-platform-eligibility |
| 07 evidence channels: per-channel availability and facts; fusion benchmark research view | p07-multimodal-inspection |
| ER08 accommodation: matched windows, exclusion reasons, coverage; research view | er08-accommodation |
| LAB next slices: custody log, legal holds, unified jobs view | lab-custody |
| 08 reconstruction for Telegram, email and WhatsApp | reconstruction-platforms |
| Phone and device identifiers parsed and used in cross-case correlation | xcase-phone-device |

## Remaining roadmap
- The investigator release gate needs a stronger agent than the baseline, per-run safety counts and runs in both access modes.
- Entities beyond emails and handles wait on an independent annotation set for span accuracy.
- Multi-user authentication and role-specific navigation stay out of scope (CLAUDE.md).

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
