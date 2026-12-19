# 09 Writing features, handoff 1 (and the back-end of handoff 2)

Roadmap: [docs/roadmap/09-fingerprint.md](../roadmap/09-fingerprint.md). No UI in this change.
The comparison explanation (`explain.py`) and the scoring path are untouched.

## What was built

- **Contracts** (`packages/core/textstyle_core/schemas/writing_features.py`):
  `WritingFeaturesPayload` inside an `AnalysisResult` (`writing_features`,
  `derived_measurement`, payload `writing-features-v1`); `WritingFeaturesResult` narrows the payload.
  - Rows carry the registry definition, per-feature version, units, the denominator unit,
    numerator, denominator, rate, eligible / applicable / not-applicable counts and a `thin` flag.
  - A row is `unavailable` (numbers null, never zero) when no message has a positive denominator
    or the language gate fails.
  - `volume`: messages in scope, eligible, excluded (by reason), word tokens, distinct accounts.
  - `stability`: the predeclared halves, both sides per feature (numerator, denominator, rate),
    the difference, and an uncertainty that is either an interval or `cannot_estimate` with a reason.
  - `reference` is always `no_comparable_reference`. `scope_of_claim` is `descriptive_only` and the
    fixed statement and `not_claimed` list (uniqueness, identification, authorship, likelihood ratio)
    are validated.
  - `WritingFeatureRecord`: ref, account ref, timestamp, numerator, denominator, applicable. No text.
- **Computation** (`packages/core/textstyle_core/writing_features.py`): calls the registry
  extractors unchanged. Enabled, in registry order: `char_count`, `token_count`, the five
  `terminal_*` classes, `uppercase_ratio`, `lowercase_only_message`, `all_caps_message`,
  `initial_capital_message`, `emoji_count`, `emoji_message`, and the seven English `fw_*` rows.
- **Routes** (`apps/api/textstyle_api/writing_features.py`, on `cases_router`):
  - `GET /v1/cases/{id}/writing-features`: `file_id`*, `account_ref`*, `start`/`end`,
    `eligibility` (`scoring_eligible` default, or `all_messages`), `include_assumed`, `language`,
    optional `snapshot_id`. Returns `CaseWritingFeaturesResponse`. `no-store`.
  - `GET /v1/cases/{id}/writing-features/records`: requires `snapshot_id` and `feature`; takes
    `applicability` (`applicable` default, `not_applicable`, `all`), the same scope, `limit`, `cursor`.
    Evidence order (time, exhibit, row); the cursor is bound to snapshot, scope, feature, policy,
    language. Errors: 422 `unknown_feature`, 400 `feature_language_gate`, plus the Phase 01 codes.
  - Status `insufficient` with reason `no_eligible_messages` when nothing is measurable;
    `partial` with `source_unavailable` when an exhibit can't be read.
- `openapi.json` and `schema.d.ts` regenerated.

## Decisions

1. **Pooling.** Row statistic is sum of numerators over sum of denominators across applicable
   messages (the registry's "pooled" form), including count features (so `char_count` is a mean per
   message). Medians and quartiles are not shown.
2. **Language.** Nothing is detected. A word-list feature needs a declared `language` equal to the
   registry's (`en`); otherwise it is unavailable (`language_not_declared` / `language_not_supported`)
   and still listed. The records route refuses a gated feature.
3. **Eligibility.** `scoring_eligible` uses the Phase 01 event flag and drops quoted lines inside a
   partly quoted message (core `classify`) before measuring. `all_messages` measures the imported text.
4. **Halves.** Messages with an explicit time (assumed only if `include_assumed`) ordered by time,
   exhibit, row; the first and last floor(n/2) form the halves (middle message dropped if odd).
   At least 10 messages per half, else `insufficient_dated_messages` (spans still shown).
5. **Uncertainty.** Block bootstrap (5 contiguous blocks per half, at least 10 messages per block,
   1000 replicates, fixed seed, 95% percentile) of the second-minus-first difference. Otherwise
   `cannot_estimate` (`too_few_blocks`, `feature_unavailable`, `undefined_in_resamples`). Constants are echoed
   in `stability.method` and in the config digest. Conversation blocks are not used.
6. **No cache.** The timeline's projection cache holds metadata only; this route needs text, so it
   re-reads hash-checked bytes and keeps nothing. No text is returned, so no view is recorded; text
   for a record is read through the existing audited message view.
7. `thin_below = 20` applicable messages is a display flag, not a statistical threshold.

## Tests

- `tests/w1_c_features/test_writing_features.py` (16): the 2/4 question fixture with one missing
  observation and exact refs, registry order, zero denominators, language gates, emoji and URL
  behaviour, small samples, halves, odd middle, assumed times, deterministic interval, contracts.
- `tests/w1_g_api/test_writing_features.py` (7): the same fixture through the saved-case path and
  drilldown (paging, applicability), language gate, eligibility and account scope, stale snapshot,
  no eligible messages, halves with known rates (0.2 vs 0.6), and Harbour Dispatch (both halves
  present, no reference, canonical order, no fixture text in any payload or log).

## Known limits

- URLs are not masked: their pieces count as word tokens (pinned by a test).
- Only English function words exist in the registry. No reference cohort, no reuse sensitivity view
  (handoffs 2 and 3), no conversation-based stability, no UI.
- Harbour Dispatch is too small for stability rows to carry intervals; it has no seeded
  differing-rate slices, so the known-difference check uses a small CSV fixture.
- Pooled rates are dominated by long messages for token-denominated rows.

## For Codex evaluation (before any claim beyond description)

- Do the halves difference and its block interval have honest coverage? Simulate stationary authors
  and measure how often a difference outside the interval appears; check 5 blocks per half is enough.
- Is the within-author stability of each feature, across time and register, small relative to
  between-author differences? Needs author-disjoint data. Nothing here supports uniqueness.
- Choose and validate URL, quote and code masking before function-word and length rows are trusted.
- Language declaration versus detection, and non-English function-word lists.
- Reference cohort design (register, platform, account-grouped) and whether thin rows should be suppressed.
- Whether pooled versus per-message medians change conclusions.

---

# Handoff 3: reuse sensitivity view (cohorts remain unsupported)

## What was built

- `GET /v1/cases/{id}/writing-features?sensitivity=exclude_verified_reuse` (optional, absent by default).
  Without it the response is the unchanged `CaseWritingFeaturesResponse`; with it, a subclass adds
  `sensitivity` (`WritingSensitivity`). A test pins that the baseline bytes are the same before and
  after a sensitivity request, and that the sensitivity response minus `sensitivity` equals the plain one.
- Policy `reuse-sensitivity-v1` (`SensitivityPolicy`, versioned apart from the profile and the reuse
  engine). Unit: the complete message. A message is excluded when the Phase 03 engine (frozen operating
  point, same snapshot and scope, text read in-request and dropped) finds at least one verified exact,
  normalized or near-copy span in it, or when it sits in a recurring template group (declared
  `templates: excluded`, class `template`). Each message is counted once, in the order exact, normalized,
  near_copy, template.
- Output: the sensitivity `profile` has the baseline's shape (rows, volume, stability) over the retained
  messages, and its volume lists the removed ones as `verified_reuse`. `slices` carry baseline eligible,
  excluded, retained and exclusions by class for the whole scope and per account. The policy records
  whether the reuse search was bounded (`reuse_partial`), because then some reused messages may remain.
- Cohorts are unchanged: `reference` stays `no_comparable_reference` and nothing is matched or suppressed
  differently. The comparison explanation and scoring path are untouched (a test compares a comparison
  report byte for byte before and after a sensitivity request).
- UI: a "Sensitivity: exclude verified reuse" toggle (`ws=1` in the URL) in the Writing features panel adds a
  "Without verified reuse" column (value, numerator / denominator, applies to) and a note with the exclusion
  counts, the policy version and the descriptive-only wording.

## Fixture

20 messages, two accounts: per account 4 copies of one question plus 6 distinct messages (2 questions).
Baseline question rate 12/20 = 0.6; without the 8 recurring messages 4/12, a shift of exactly -4/15.

## Known limits

- Whole-message exclusion drops a message for any verified reused span, however short; the share of reused
  text is not used. A bounded reuse search (posting cap) can leave some reused messages in.
- Reuse is searched over all messages in scope (before the eligibility filter), so ineligible reused
  messages do not count as exclusions from the measured set.
- Stability in the sensitivity profile is recomputed on the retained messages with the same halving rules.
- A sensitivity request re-runs the reuse search (nothing is cached), which costs the reuse route's time.
