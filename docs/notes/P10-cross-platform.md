# P10: cross-platform eligibility (EXPERIMENTAL, no score)

Roadmap: [10-cross-platform.md](../roadmap/10-cross-platform.md). Research handoff, Phase 10 row:
build ordered known/questioned specifications and eligibility diagnostics, with unsupported
direction and provenance failures explicit; withhold cross-platform LRs and categorical outputs.

## What was built

- **Contracts.** New module `packages/core/ryuzaki_core/schemas/cross_platform.py`. No existing
  schema module or hashed Phase 01 contract was edited.
  - `CrossPlatformSpec`: an ordered known side then questioned side. Each side is a whole message
    exhibit (an `ArtifactRef` pinned to its bytes and parse revision), an account ref, a declared
    platform and a declared writing register. `direction` (known platform, questioned platform) is
    stored and validated against the sides, and the spec id is the digest of the content, so
    A->B and B->A are different specifications. Any change is a new spec. The parser version is
    pinned.
  - `EligibilityDiagnostic`: category, reason code, passed, side (known, questioned, both,
    method), the material it was read from (exhibit labels or the direction entry), a count where
    there is one, and a sentence.
  - `CrossPlatformEligibilityPayload` inside an `AnalysisResult` (`cross_platform_eligibility`,
    `derived_measurement`). It has no score, LR or answer field (extra fields are refused), and
    `score_available` is the literal `false`.
  - The enrollment record: `EnrollmentSpecimen`, `EnrollmentUnit`, `EnrollmentCell`.
- **Pure logic.** `packages/core/ryuzaki_core/cross_platform.py`.
  - `DIRECTIONS` is empty: no direction has passed the Phase 10 gates. Each entry, when one
    exists, carries its own register pairs and its own calibration id.
  - `direction_checks`, `eligibility_of`, `specimen_problems`, `unit_problems` and
    `enrollment_record`.
  - The enrollment checks are a port of Codex's `validate` in
    `experiments/forensic_research/cross_platform/enrollment.py`. Codex's `evaluate` (the
    synthetic LR) and its planning bounds were not ported.
- **API.** `apps/api/ryuzaki_api/cross_platform.py`. Storage is `<case>/cross_platform.json`,
  which is deleted with the case. Every write is audited with ids, codes and directions only.
  - `GET /v1/cases/{id}/cross-platform` returns the specs, the enrollment record and the
    supported directions (none).
  - `POST .../cross-platform/specs` declares a spec. Each exhibit goes through RP01
    `resolve_ref`, so a changed revision gives 409 and a ref from another case gives 422.
    Repeating an active spec gives 409.
  - `DELETE .../cross-platform/specs/{spec_id}` withdraws a spec.
  - `GET .../specs/{spec_id}/eligibility` returns the diagnostics on the current snapshot
    (`no-store`).
  - `POST .../enrollment/specimens` and `POST .../enrollment/units` add enrollment entries.
    `DELETE .../enrollment/{entry_id}` withdraws one.
- **Web.** Analysis > Authorship > **Cross-platform eligibility**. This is a registry module
  (`cross-platform`, hash tab), a sibling of Compare and Cross-compare. Its status is
  experimental, with the gate sentence. The URL key `xs` holds the selected spec.
  - Setup has two fieldsets, Known and Questioned, each with exhibit, account, platform and
    register. The platform is prefilled from the exhibit format where the format names one.
    There is a **Swap roles** button, and the direction is stated in words.
  - The Specifications table lists one spec per row. Selecting a row opens the spec in the
    inspector, with Withdraw.
  - The Eligibility panel shows the result in words ("Unsupported: no score", or "Eligible:
    still no score"), the withheld sentence, and the diagnostics table (check, result, reason,
    side, read from, count, detail).
  - The enrollment record panel has a specimen form, a unit form, the cells table (usable
    units, planning floor, still needed), the specimens table and the units table.

## Diagnostics and their sources

| Category | Codes | Read from |
| --- | --- | --- |
| Platform and direction | `direction_supported` / `direction_unsupported`, `same_platform`, `platform_matches_format` / `platform_declared_only` | the ordered direction entry; the exhibit's importer format |
| Register | `register_supported`, `register_unsupported`, `register_shift` | the direction entry's register pairs |
| Calibration | `calibration_available` / `calibration_missing` | the direction's own calibration (never the reverse's) |
| Provenance | `exhibit_missing`, `exhibit_changed`, `exhibit_unreadable`, `account_not_found`, `same_exhibit`, `same_account`, `platform_conflicts_format`, `shared_source`, `copy_family_overlap`, `copy_check_incomplete`, `provenance_clear` | the snapshot; ER09 `exhibit_sources` (duplicates, stored derivatives, declared links); Phase 03 `find_reuse` between the two sides' messages |
| Material | `material_sufficient` / `insufficient_messages` | messages of the account in the exhibit whose text would enter style scoring (minimum 10, Codex's `minimum_messages`) |

The overall result is `unsupported` if any direction, register or calibration check fails, then
`ineligible` if a provenance check fails, then `insufficient` if a material check fails, and
otherwise `eligible`. Every result carries no score.

## Decisions

- **Split overlap inside a case is upstream-source overlap.** A case has no dev, cal or final
  split. The analog of the research lane's split and copy-family rejection is a shared upstream
  source in the ER09 graph, plus copied passages between the two sides. Splits are checked in the
  enrollment record, where they exist.
- **Copy family = an exact or normalized passage on both sides**, templates included (shared
  signatures and templates are to be removed, per the roadmap). Near-copy candidates are counted
  and shown, but they do not fail the check. On Harbour, near-copy finds dozens of short pairs
  between most accounts, and exact or normalized passages already flag the real cross-posts.
  Example: quay-watch on E1 and E4 (fixture passage P2).
- **A declared platform that the exhibit format contradicts is a provenance failure**, not a
  direction one.
- **Truth in the enrollment record** is derived, not entered. The same pseudonymous key on both
  specimens means same writer, per the declared independent linkage.
- **Independence.** A unit that reuses a specimen already counted in its cell is listed as
  `not_independent` and is not counted. Overlap across cells is not deducted; Codex's
  note asks for that in the power calculation.
- **Planning floor.** The 150 comes from HANDOFF.md (Phase 10 row) and Codex's
  `results.json` (`proposed_floor_per_direction_and_truth_cell`). The parity test checks it
  against Codex's `planning()`. Only counts are shown. The exact-bound numbers in HANDOFF are not
  displayed.
- **No route reaches production scoring.** A test asserts that neither module imports the
  scoring, calibration, decision, fusion or encoder code, and that `DIRECTIONS` is empty.
  Production scores and thresholds are unchanged.

## Unmet gate (HANDOFF, Phase 10)

The available material has no independently verified, consented, fresh two-platform linkage.
Cross-platform LRs and categorical outputs are withheld. A direction can be added to
`DIRECTIONS` only after all of the following:

- fresh consented writers enrolled on both platforms, with independent linkage checks;
- both directions frozen separately, with matched same-platform controls and independent
  calibration;
- at least 150 usable independent units per truth and direction cell (revised by a paired power
  calculation);
- both upper error bounds at or below 5%;
- at least 75% coverage;
- the shortcut tests passed.

Even then, this lane adds eligibility only. A score would be a separate, reviewed change.

## Supported inputs

- Message exhibits in any importer format. WhatsApp, Telegram, Discord, Slack and email exports
  name their platform. A mapped CSV does not, so its platform is the examiner's declaration only.
- Platforms: WhatsApp, Telegram, Discord, Slack, Signal, SMS, iMessage, email, forum, social
  media, other.
- Registers: chat, email, forum post, social post, SMS, other.
- Enrollment keys and group labels: 1 to 40 characters from `[A-Za-z0-9_.-]`, starting with a
  letter or digit. They are pseudonymous keys, never names.

## Tests

```sh
uv run pytest -q tests/w1_g_api/test_cross_platform.py tests/test_cross_platform_parity.py
uv run pytest -q tests/w1_g_api/test_review_sessions.py   # ER07: every new route classified
RYUZAKI_RESEARCH_DIR=<main checkout>/experiments/forensic_research uv run pytest -q tests/test_cross_platform_parity.py
cd apps/web && E2E_PORT=8870 E2E_API_PORT=8880 npx playwright test e2e/case-cross-platform.spec.ts --workers=2
```

- `test_cross_platform.py` covers:
  - direction stored explicitly (A->B is not B->A, and a repeat gives 409);
  - production directions are all unsupported;
  - direction asymmetry, with a synthetic table where discord->telegram is calibrated and the
    reverse is not;
  - every failure reason;
  - a changed exhibit;
  - input checks;
  - the no-score guarantee (response keys, the contract and the OpenAPI schemas);
  - no import of production scoring;
  - enrollment cells, independence and split crossing;
  - no names, keys or file names in the trail or logs.
- `test_cross_platform_parity.py`: the port's rules always run. The parity cases against
  Codex's `validate` and `planning()` run only when the research code is present (it is not on
  main), either in `experiments/forensic_research` or at `$RYUZAKI_RESEARCH_DIR`. On this branch
  they were run against the main checkout's copy and passed.
- `test_review_sessions.py` (ER07): all seven new routes are refused during a review session.
  This is the default; none are on the session allowlists.
- The e2e spec covers: declare, unsupported with no score, swap roles, the reverse as a second
  spec, reload keeping the selection, and an enrollment unit counted against 150.

## Limits

- The diagnostics re-read both exhibits and run the copy search on every request (no cache).
- Accounts come from the shell's account list, which can be capped on very large cases.
- The enrollment record is per case. There is no import from an enrollment file, and no
  cross-case pool.
- Codex's research results are not shown in Settings > Methods and validation. Its numbers are
  synthetic controls only, and the handoff withholds them from product use.

## Needs Codex evaluation

Two choices need research review before any direction is added:

- the copy-family rule (exact or normalized only, near-copy reported but not failing);
- the within-cell independence rule.
