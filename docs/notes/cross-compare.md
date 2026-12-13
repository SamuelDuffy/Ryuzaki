# Cross-compare (find closest matches inside a case)

## Built
- `POST /v1/cases/{case_id}/cross-compare` (`apps/api/textstyle_api/cross.py`): one questioned
  account (or every account) of a case file against every account of another (or the same) file.
  Each pair runs the unchanged single-comparison pipeline (`scoring.compare`: quality, register
  and AI-text gates, calibrated LR, decision policy). Accounts below the quality gate are listed
  with a reason and never paired; self-pairs are skipped in one file. `plan_only` counts accounts,
  pairs and messages without running. Capped at 2,500 pairs (422 `too_many_pairs`). Results come
  best first (LR, then uncalibrated similarity). One `cross_compare_run` audit event with ids,
  account hash, counts and decision tallies only.
- `CachingEncoder` (`embed_cache.py`), wired into the LUAR profile: window embeddings keyed by a
  SHA-256 of the window's texts, vectors only, in memory, bounded. Each account is encoded once
  per process however many pairs it is in.
- `/search` page (nav: Cross-compare): case, questioned file, account or "every account",
  file to compare against, kind of writing. A live plan line (accounts, pairs, time estimate).
  One account: a list with LR wording and a diverging LR bar. Every account: matrix (same-file
  diagonal hatched), colour by likelihood ratio or similarity, and a detail panel. (Superseded by
  T01: everything is labelled exploratory, no verdict chips, rankings or "top match"; pairs are
  grouped by reference population; see docs/notes/T01.md.) "Bench" opens the comparison
  bench with both accounts preselected (`/?case=…&q=E1:acct&k=E2:acct`).
- Transport models `CrossCompare*` in `transport.py`; OpenAPI and web types regenerated.

## Real-data check (artifacts/runs/cross_compare_irc-b4edaf64/results.json)
- Population: 40 Ubuntu IRC validation nicks from the EVALUATION half of the split that
  calibrated the deployed IRC band (never fitted the calibrator); test nicks never read. Each nick:
  earliest 150 messages as known, latest 50 as questioned; 40 x 40 all against all, register
  declared as IRC, via the real API in-process.
- True writer ranked first for 80% of nicks (95% CI 68-93%, bootstrap over nicks; chance 2.5%),
  top 5 for 95% (88-100%).
- Decisions: true pairs 33 SUPPORTS / 6 INCONCLUSIVE / 1 INCONSISTENT. Different-writer pairs:
  35 SUPPORTS of 1,560 (0.875 false SUPPORTS per questioned account on average among 39 strangers).
  That is why the page says it is a lead list, not a finding.
- Timing (Apple M5, CPU LUAR): one account vs 40 cold 35 s (includes model start-up), 40 x 40
  = 1,600 pairs in 80 s, a further one-vs-40 2.1 s with everything cached.
- `apps/web/lib/crossCost.json` derives the page's estimate from these timings (derivation in the
  file).

## Decisions
- Candidate = KNOWN side, questioned account = QUESTIONED side, so every pair uses the same
  calibration as a bench comparison.
- Synchronous with a pair cap rather than a job queue (no speculative infrastructure); the plan
  line warns before anything runs.
- The kind of writing can be declared; auto-detection put the synthetic demo on the forum
  calibration until it was declared.

## Known limits
- Rank accuracy is one population (IRC chat, 40 nicks, time-split); other registers unmeasured.
- The time estimate is end-to-end on this machine; another host differs.
- The cache lives per API process and is lost on restart.
- Pre-existing, unrelated: `tests/w1_a_fixtures/test_generator.py::test_committed_fixtures_match_generator`
  fails on the clean tree too.
