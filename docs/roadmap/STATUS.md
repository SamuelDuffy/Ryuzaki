# Roadmap status

Coordination file for agents working on docs/roadmap/. Keep it short and update it when a PR
opens or merges. Sprint scope (owner, 2026-12-18): Phases 01–05, Phase 09 and an integrated
Harbour Dispatch demonstration. Phases 06–08, 10 and 11 are left for later. Research and
scientific validation belong to Codex; this lane builds interfaces and documents what remains to
evaluate. Do not deploy.

## Done
| Phase | Work | PR | Tests at merge |
| --- | --- | --- | --- |
| 01 | Steps 1–3: evidence contracts, import projection, evidence events API | #10 | CI green |
| 01 | Step 4 Evidence tab, step 5 export boundary (`POST /exports`) | #17 via #20 | 1,649 fast, 148 e2e |
| 02 | Handoff 1: timeline buckets, drilldown API | #12 | CI green |
| 02 | Handoff 3 API: heatmap, event windows, turn latency | #15 | 1,342 fast |
| 04 | Style-change contracts, scan, route; synthetic smoke; claim OFF | #18 via #20 | 1,649 fast, 148 e2e |
| 05 | Communications edges, ego query, drilldown, capabilities | #19 via #20 | 1,649 fast, 148 e2e |
| — | Forum same-conversation SUPPORTS withhold | #13 | 142 e2e |
| — | Round-3 web fixes | #14 | 32 e2e |
| 03 | Reuse retrieval, benchmark (held-out gate passed), `GET /reuse` | #22 via #23 | CI green |
| 09 | Writing-features profile and records (descriptive only) | #21 via #23 | CI green |
| Demo | Harbour Dispatch demo case (6 exhibits), seed script, API walkthrough | #24 | 1,659 fast |
| UI | Case workspace: shared scope sidebar, Evidence table, Timeline, Communications, Reuse, Writing features, Style change (owner approved layout 2026-12-18) | #25 | 157 e2e |

## In progress
| Work | PR / lane |
| --- | --- |
| Integration and UX review (Playwright), final screenshot gallery | lane `integration-review` |

## Outstanding (this sprint)
1. Integration/UX review fixes and the screenshot gallery for the owner.
2. Known gaps: no UI to declare export coverage (API accepts it); Reuse re-runs on every
   visit (~11 s at 100k); no "find matches for this message" entry point.

## Research dependencies (for Codex)
- Phase 03 near-copy operating point: held-out gate results decide whether near-copy is on.
- Phase 04 style change: evaluation protocol and gate before any case-facing claim
  (see docs/notes/04-style-change.md, "For Codex evaluation").
- Phase 09: any claim beyond descriptive display (docs/notes/09-writing-features.md, "For Codex evaluation").
- Phase 03: results are synthetic-generator only; real-export validation pending. 100k search is 11 s (no cache by design).
- Phase 05: Discord chat-type mapping unverified on a real export; email To/Cc not imported.
- Forum route: same-conversation evidence for other routes (email, IRC, SMS) not measured.

## Rules for agents
CLAUDE.md non-negotiables apply. No Astra/Codex calls from Claude lanes. Stage explicit paths.
Regenerate apps/api/openapi.json and apps/web/lib/api/schema.d.ts after API changes.
