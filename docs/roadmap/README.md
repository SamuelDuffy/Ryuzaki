# Ryuzaki implementation roadmap

Build a local case workspace where an examiner can organize evidence, reconstruct activity, investigate changes, and trace each observation back to a source. Keep authorship verification as a separate, pre-specified known-versus-questioned comparison. The phases describe proposed work. Read each phase against the current checkout before implementing it.

## Case platform and examiner roadmap

- [Competitive landscape](competitive-landscape.md) covers vendor workflows and a hands-on comparison rubric.
- [Review platform](review-platform.md) defines the recommended next work, RP01–RP05, for the case and reviewer workflows.
- [Lab and examination](lab-and-examination.md) covers lab operations, deeper artifact examination, and forensic handoff.

## Evidence and analysis phases

| Phase | First deliverable | Dependency |
| --- | --- | --- |
| [01 Foundation](01-foundation.md) | Case-scoped evidence references, import coverage, versioned result envelope, shared workspace navigation | Existing saved cases and importers |
| [02 Timeline](02-timeline.md) | Filtered activity timeline with missing-time coverage and evidence drill-down | Phase 01 evidence contract |
| [03 Content reuse](03-content-reuse.md) | Exact reuse with source pointers and transparent exclusions | Phase 01 evidence contract |
| [04 Style change](04-style-change.md) | Within-account, time-ordered comparisons with support counts, confounds, and insufficient-data states | Phases 01–02. Use Phase 03 exclusions when available |
| [05 Relationships](05-relationships.md) | Case-bound graph of observed interactions with evidence drill-down | Phase 01 refs and provenance. Integrate Phase 02 navigation when available |
| [06 Multiple authors](06-multiple-authors.md) | Research-only evaluation of whether shared-account writing can be separated reliably | Phase 04 controls and independent ground truth |
| [07 Multimodal](07-multimodal.md) | Offline paired evaluation of text and structured communication metadata with a frozen text-only baseline | Phase 01 provenance for the optional case prototype. Reuse Phase 02/05 metadata semantics |

Optional backlog after the seven core phases. These briefs have independent evidence gates.

- [08 Conversation reconstruction](08-reconstruction.md)
- [09 Writing fingerprint exploration](09-fingerprint.md)
- [10 Cross-platform comparison](10-cross-platform.md)
- [11 Entity extraction](11-entities.md)
- [Examination review tasks](examination-review.md)
- [Beyond text tasks](beyond-text.md)

## Sequence

1. Land the minimum Phase 01 slice with one synthetic case from import through source drill-down. Prototype the timeline immediately on that fixture. The ten tasks in [the coding handoff](../tasks.md) do not form a prerequisite chain for descriptive prototypes.
2. Build timeline first. Start style-change fixtures and controls once the timeline scope and binning rules are stable. Implement observed relationship data in parallel after evidence refs stabilize, then add a separate Communications view inside `CaseView`. Prioritize timeline, style change, and graph in that order for examiner feedback.
3. Build exact reuse in parallel once the evidence contract lands. Supply safe duplicate, quoted, or boilerplate annotations to downstream consumers when verified. Keep reuse evidence distinct from independent authorship evidence.
4. Keep mixture inference, new author populations, and probabilistic detector claims in the research lane. Advance only after a predeclared evaluation on separate authors and relevant conditions. Start the multimodal work with existing text and communication metadata and compare it against a frozen text-only baseline.

## Coverage of the original ideas

| Idea | Location |
| --- | --- |
| Authorship verification | Existing Bench and report. Phase 01 maps integrity work to T01–T10 in the coding handoff |
| Style change and possible account compromise | Phase 04 surfaces measured differences and confounds. Compromise remains an examiner hypothesis |
| Multiple contributors to one account | Phase 06 research |
| Timelines, behavior shifts, and anomalies | Phases 02 and 04. Descriptive counts first, anomaly claims subject to evaluation |
| Conversation reconstruction | Phase 05 exposes observed replies and group co-posting. [Brief 08](08-reconstruction.md) covers richer reconstruction |
| Relationship mapping | Phase 05, scoped to authorized case evidence |
| Cross-platform comparison | Phase 01 preserves platform provenance. [Brief 10](10-cross-platform.md) specifies calibration gates |
| Writing fingerprint exploration | [Brief 09](09-fingerprint.md) specifies descriptive feature inspection |
| Content reuse | Phase 03, independent of authorship scoring |
| Entity extraction | [Brief 11](11-entities.md) specifies local extraction and examiner review |

## Prompt for Opus

Start with Phase 01. A concrete first patch adds the synthetic Harbour Dispatch exhibits plus a foundation test that parses them through the saved-case path, checks stable evidence refs and missing-date coverage after reopening, and rejects a ref from another case.

> Work in the Ryuzaki repo on Phase **[number and title]**, starting with the smallest vertical slice named in that phase. Read `AGENTS.md`, `CLAUDE.md`, `docs/roadmap/README.md`, `docs/roadmap/01-foundation.md`, and the assigned phase. Inspect its listed entry points, tests, and current git status before editing. Reuse implemented functionality and other agents' existing changes. Implement the MVP slice end to end and run the phase's acceptance checks. Keep the case local, use synthetic fixtures, and preserve existing comparison semantics. If a shared contract needs to change, report the proposed change and coordinate it with the foundation owner. Continue tests or work that does not depend on that decision. Record implementation decisions and known limits under `docs/notes/`, then report changed paths, test results, and remaining prerequisites. Keep unvalidated results descriptive or research-only. Assign any follow-on phase separately.
