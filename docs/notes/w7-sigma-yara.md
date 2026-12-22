# w7-sigma-yara: local Sigma and YARA rule matching (gap 13, experimental)

Competitor-gaps row 13 (LE07/08, LE04): read-only, versioned rule profiles for one exported log
schema (Sigma) and a bounded file set (YARA). Rule IDs, statuses, hashes and cited offsets are
kept. A match is an examiner-review candidate, never a finding.

## What was built

- **Contracts** (`packages/core/ryuzaki_core/schemas/rule_match.py`, a new module):
  - `RuleProfileInfo`: name, version, format, engine, log schema, file SHA-256, limits and every
    rule.
  - `RuleInfo`: ordinal, rule id, title, declared status, rule SHA-256, and either `loaded` or
    `refused` with a code.
  - `RuleRunResult`: an `AnalysisResult` with `observation_class="algorithmic_candidate"`. It
    holds:
    - `RuleTarget`, the status of each exhibit;
    - `RuleOutcome`, one per loaded rule and exhibit;
    - `RuleCandidate`, marked `review="examiner_review_candidate"`;
    - `MatchCitation`, a byte offset and length. A Sigma citation also has the line, the record
      index, and the selections and field names that held. A YARA citation has the string id.

  No record value, matched byte or message text is held. No existing contract was edited.
- **Sigma** (`ryuzaki_core/rule_match/sigma.py`, engine `ryuzaki-sigma-subset` v1):
  - **Log schema.** There is one: `ryuzaki-process-jsonl-v1`, process-creation events as JSON
    Lines. It has fixed fields, `EventID` and `UtcTime` are required, and values are scalars.
    Any other input makes the exhibit `unsupported_format`, with the code and the first failing
    line.
  - **Subset.** It supports:
    - selections as a mapping or a list of mappings;
    - the modifiers `contains`, `startswith`, `endswith`, `all` and `cased`;
    - `*` and `?` wildcards, checked by a linear-time matcher (no regex, so no backtracking);
    - null values;
    - conditions with `and`, `or`, `not`, parentheses, and `1 of` or `all of` a name, a
      `prefix*` or `them`.
  - **Refused, with a code.** Everything else: `re`, `base64` and the other modifiers, keyword
    lists, aggregations, `timeframe`, correlation, an unknown field, a different log source,
    declared `unsupported`, and a duplicate or non-UUID id.
- **YARA** (`ryuzaki_core/rule_match/yara_scan.py`):
  - **Pinned engine.** `yara-python==4.5.4` is a core dependency, hashed in `uv.lock`. At
    runtime the code refuses any other installed version.
  - **One rule per entry.** Each profile entry must hold exactly one rule and is compiled on its
    own. `import` and `include` are refused, and includes are also disabled in the compiler.
  - **Scanning.** The loaded rules are compiled into one set, with one namespace per rule. A
    scan returns string ids, offsets and lengths only, capped at `max_citations` per candidate,
    with the true hit count kept.
- **Profiles** (`ryuzaki_core/rule_match/profile.py`). The format is one YAML document,
  `ryuzaki-rule-profile-v1`:
  - **Parsing.** A safe loader that also refuses aliases (no expansion bombs), capped at
    512 KiB.
  - **Limits.** The profile may set `limits` no looser than the engine ceilings: 20 exhibits,
    8 MiB per exhibit, 32 MiB per run, 64 KiB per line, 100,000 records, 2,000,000 evaluations,
    500 candidates, 20 citations and a 10 s YARA timeout.
  - **Refusals.** A structural problem refuses the whole profile. A rule outside the subset is
    kept as `refused`, with its code.
- **Run** (`ryuzaki_core/rule_match/run.py`):
  - **Deterministic.** Byte gates are checked before an exhibit is read (`target_bytes`,
    `total_bytes`). Record and line limits and the evaluation budget (`records × rules`) give
    `resource_limit`. The YARA timeout is only a backstop.
  - **Complete outcomes.** Every outcome is listed. The candidate list stops at the cap and says
    so (`candidates_truncated`).
- **API** (`apps/api/ryuzaki_api/rule_match.py`):
  - **Routes.** `GET`, `POST` and `DELETE /v1/cases/{id}/rule-profiles[/{profile_id}]`, and
    `GET .../rule-profiles/{profile_id}/matches?file_id=E1&file_id=E2[&snapshot_id=]`.
  - **Read-only, versioned profiles.** There is no update route. The same bytes give 409
    `rule_profile_exists`. The same name and version with other bytes give 409
    `rule_profile_version_exists`.
  - **Storage.** `<case>/rule_profiles.json` keeps the profile file as imported (0600, atomic,
    deleted with the case). Each run recompiles it and checks the file hash, the engine and the
    rule hashes, and returns 409 `engine_changed` or `engine_unavailable` on a difference.
  - **Results.** The run is computed per request, `no-store`, and pinned to the snapshot. The
    same inputs give the same `result_id`.
  - **Audit.** `rule_profile_imported` and `rule_profile_removed` record the profile id, engine,
    rule counts and the file's SHA-256, never the profile's name.
  - **Review sessions.** All four routes are classified in `test_review_sessions.py` and refused
    during a session.
- **Web.** Analysis > Rule matching (registry `rules`, tab `rules`, URL keys `rmp` and `rmc`):
  - the outlined EXPERIMENTAL notice with its gate;
  - the pinned engines line;
  - profile import and the profile table;
  - the rules table, with refusals in plain words;
  - exhibit checkboxes, bounded by `max_targets`;
  - the exhibit status, outcome-per-rule and review-candidate tables;
  - the inspector, with the rule hash, profile, engine, hits and cited offsets, and Open in
    Evidence.

  Nothing on the page offers to make a finding.

## Decisions

- **Own Sigma evaluator.** pySigma converts rules to backend queries but does not evaluate
  events, so a small, explicit subset is safer and pinnable than a converter plus a backend. The
  version (`SIGMA_ENGINE_VERSION`) is recorded with each profile.
- **The fixture rules.** Only the rules in `tests/fixtures/synthetic_only/rule_match/` are
  committed, and they were written for this fixture. No third-party pack is committed or
  fetched.
- **One candidate per rule and exhibit.** For Sigma, the matching records are its citations
  (the first 20, with the true count).
- **Run statuses.** A run that is not all scanned is `partial`, with each target reason, so an
  unsupported or over-limit exhibit is always visible.

## Fixture and acceptance (`tests/fixtures/synthetic_only/rule_match/`, `expected.json`)

| Clause | Sigma | YARA |
| --- | --- | --- |
| Known benign match | rule 0 on E1, line 1 | `synthetic_benign_marker` on E1 and E2 (2 hits, nocase) |
| Near miss | rule 1 `no_match` (`-EncodedSynt` lacks the `h`) | `synthetic_near_miss` `no_match` (`RYZ-NEAP`) |
| Unsupported format | E2 `unsupported_format` `malformed_record` line 1; refused rules; profiles for another engine or schema (422) | `import`, syntax error and two-rule entries refused |
| Resource limit | E3 `resource_limit` `target_bytes`; records, evaluations, total bytes and candidate cap in tests | E3 `resource_limit` `target_bytes`; citation cap in tests |

Reproducibility: the API test runs each profile twice and asserts an identical `result_id`.

## Tests

- `uv run pytest tests/test_rule_match_core.py tests/w1_g_api/test_rule_match.py tests/w1_g_api/test_review_sessions.py`
- `cd apps/web && E2E_PORT=2807 E2E_API_PORT=2817 npx playwright test e2e/case-rule-match.spec.ts --workers=1`
  (live API; `RP_GALLERY=<dir>` writes `rule-match-*.png`).

## Known limits

- **One log schema.** Only `ryuzaki-process-jsonl-v1` is read. EVTX, CSV and other exports are
  not, and adding one means a new schema id.
- **Sigma subset.** No regex, `base64`, `cidr`, numeric comparisons, keyword search,
  aggregation or correlation. The Sigma field-mapping (pipeline) layer is absent: rule fields
  must already be the schema's field names.
- **YARA.** No modules (`pe`, `math` and so on) and no external variables. Scans run in-process,
  so the timeout is YARA's own. There is no separate memory cap beyond the byte limits.
- **Not stored.** Runs are recomputed on each request. Review decisions on candidates use the
  normal Evidence review of the exhibit, and there is no per-candidate review state yet.
- **Unmet gate.** No profile or engine has been validated on casework. A match is a prompt to
  read the original, not evidence of anything.
