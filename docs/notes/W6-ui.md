# W6-ui: declaring technical email in the case workspace

Built 2026-12-04, after `profile-luar-1668bbdc` was adopted (`docs/notes/W6.md`).

- The register gate never detects "technical email", so the examiner declares it. The declaration
  is **per comparison**: a tick box under the question ("Both sides are technical email
  (software-project mailing lists), stated by you"). It appears only when both chosen accounts are in
  email files and `GET /v1/models/{profile}/rules` serves `email_technical`. It is off by default and
  is cleared whenever either side changes.
- When ticked: the pre-compare checks use that route's rules (≥ 10 questioned, 10–25 known), the
  check line says "technical email (declared by you)", and Compare sends
  `writing_register=email_technical`. Unticked comparisons send no register (auto-detect, as before).
- Why per comparison and not per file: the saved case rebuilds file cards from the API preview, so
  a per-file declaration would need a change to the case-record contract. Not changed.
- The classic compare form lists "Technical email ... (needs 10+ questioned messages)".
- The workspace report prints the register with spaces ("email technical validation pairs").
- Tests: `apps/web/e2e/workspace-technical.spec.ts` (3). Full e2e 88/88, lint + tsc clean.

Known limits: the declaration is not stored with a saved case (it is in the comparison's report);
the plan-review request (`lib/review.ts`) still sends each file's detected register; the demo
fallback rules (`DEMO_RULES`, used when the service is down) have no technical-email route, so the
box never shows in demo mode.
