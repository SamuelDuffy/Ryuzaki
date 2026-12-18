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
| 02 | Handoff 1: timeline buckets, drilldown API | #12 | CI green |
| — | Round-3 web fixes (stale pool, URL case, huge LR) | #14 | CI green; 32 bench/cross e2e |
| 02 | Handoff 3 API: heatmap, event windows, turn latency | #15 | CI green; 1,342 fast tests |
| — | Forum same-conversation SUPPORTS withhold (no-ids case withheld too) | #13 | CI green; 142 e2e |

## In progress
| Phase | Work | PR / lane |
| --- | --- | --- |
| 01 | Step 4 Evidence tab (landing on main) + step 5 export boundary | agent lane `phase-01-evidence-export` |
| 03 | Handoffs 1–2: reuse retrieval, benchmark, API | agent lane `phase-03-reuse` |
| 04 | Contracts, computation, route; synthetic smoke only | agent lane `phase-04-style-change` |
| 05 | Handoff 1 + scale: edges, ego query, API | agent lane `phase-05-relationships` |

## Outstanding (this sprint)
1. Case workspace UI: Timeline (02 h2 + h3 views), Reuse (03 h3), Communications (05 h2–3),
   Style change lane (04). One shared filter/selection model; every number drills to refs.
2. Phase 09 writing fingerprint explorer (descriptive, reuse feature extraction).
3. Integrated Harbour Dispatch demonstration case exercising every module.
4. Full Playwright integration/UX review and a screenshot gallery for the owner.

## Research dependencies (for Codex)
- Phase 03 near-copy operating point: held-out gate results decide whether near-copy is on.
- Phase 04 style change: evaluation protocol and gate before any case-facing claim
  (see docs/notes/04-style-change.md, "For Codex evaluation").
- Phase 09: any claim beyond descriptive feature display.
- Forum route: same-conversation evidence for other routes (email, IRC, SMS) not measured.

## Rules for agents
CLAUDE.md non-negotiables apply. No Astra/Codex calls from Claude lanes. Stage explicit paths.
Regenerate apps/api/openapi.json and apps/web/lib/api/schema.d.ts after API changes.
