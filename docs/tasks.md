# Ryuzaki coding handoff

Make one authorized known-versus-questioned comparison reproducible from file import through a signature-ready report. Work locally with synthetic or explicitly redistributable consented text. Preserve calibrated model versions and thresholds. Keep population-wide search and release of private evidence out of scope. Follow `AGENTS.md` and `CLAUDE.md`. See [the original project plan](../TASKS.md) for earlier work.

## Assignment order

Start T01, T02, T06 baseline, T07 specification, T08 research plan, and T09 in separate worktrees. Merge T01 and T09 before rebasing T02 where edits overlap. T03 builds on T02, T04 on T03, and T05 on T02–T04. Land the T07 runtime checks after T03. Complete T06 with the T05 replay path, then finish T10. T08 is independent of the product release. Coordinate generated API schema updates through the contract owner and regenerate after merging each contract change.

## Priority 1 — Comparison integrity

- [x] **T01 — Correct LR language and label exploratory results.** In `apps/web/components/search/CrossResults.tsx` and `CrossCompare.tsx`, describe how strongly the writing evidence favors each proposition and name the reference population. Remove “same writer more likely,” “top match,” and equivalent identity language. Label the whole list and every pair as exploratory, suppress categorical verdict chips and cross-population leaderboards, and give raw similarity its own label. Preserve the pair detail and Bench navigation. **Accept:** positive, negative, neutral, and unavailable LR states read correctly, including mixed reference populations. Extend `apps/web/e2e/cross-compare.spec.ts`.

- [x] **T02 — Carry an immutable comparison specification into the Bench.** Start in `apps/api/textstyle_api/transport.py`, `routes.py`, `cross.py`, and `apps/web/components/workspace/ComparisonBench.tsx`. Pin ordered known/questioned sources, evidence hashes, selected accounts and mappings, declared genre, resolved profile/version, and selection rules. Pass an opaque reference from Cross-compare to the Bench. Confirm the spec before scoring, retain the screening origin, and require a new spec after an edit. Keep legacy direct comparisons working. **Accept:** the saved pair scores with the same evidence, options, and model in both workflows, including a declared non-default genre and mapped file. Missing, changed, or inaccessible evidence blocks rerun with a reason. Extend `tests/w1_g_api/test_cross_compare.py` and `apps/web/e2e/{cross-compare,bench}.spec.ts`.

- [x] **T03 — Make validation eligibility explicit.** Use `apps/api/textstyle_api/scoring_wiring.py`, `packages/eval/textstyle_eval/case_validation.py`, `packages/core/textstyle_core/schemas/reports.py`, and `apps/web/components/workspace/WorkspaceReport.tsx`. Expose four states per applicable condition: validated, outside validated scope, insufficient validation data, and unknown case conditions. Handle missing dates, long gaps, contradictory genre declarations, absent population fit, and older profiles without coverage metadata. Show the reason, study source, counts, and uncertainty for both false SUPPORTS and false INCONSISTENT where measured. Require traceable confirmation of a challenged genre and withhold unsupported categorical decisions. Keep an LR only where its calibration population applies. **Accept:** fixtures cover each state, partial dates, reliable genre disagreement, and legacy profiles. Extend `tests/w1_g_api/{test_i1_conditions,test_case_validation}.py` and `apps/web/e2e/workspace-report.spec.ts`.

- [x] **T04 — Make web and printable reports agree.** Use `packages/core/textstyle_core/schemas/reports.py` as the shared structured contract for `apps/api/textstyle_api/document.py`, `apps/web/components/workspace/BenchResult.tsx`, and `WorkspaceReport.tsx`. Render propositions, population, LR and empirical bounds, coverage reasons, error-rate intervals and sample counts, evidence hashes, and method versions in every applicable view. Use the same formatting rules and an explicit unavailable state for old reports. **Accept:** a fixture with an out-of-range LR, a mismatch warning, and asymmetric error rates gives the same material information in web and printable HTML. Extend `tests/w1_g_api/test_audit_report.py` and `apps/web/e2e/workspace-report.spec.ts`.

- [x] **T05 — Export and verify a replayable manifest.** Build on `apps/api/textstyle_api/{routes,audit,document}.py` and the conventions in `scripts/{verify_audit_log,verify_artifacts}.py`. Version and export a canonical manifest with the immutable spec, input hashes, parser/normalizer and selection versions, profile/calibrator hashes, build ID, and report/audit hashes. Keep raw text out of the manifest. Provide offline verification and rerun from locally supplied inputs with pinned dependencies. **Accept:** a reference run verifies and replays. A changed input, profile, manifest, or report fails verification, and missing dependencies or input produce a specific incomplete status. Document what a local hash check attests to. Extend `tests/w1_g_api/test_audit_report.py` and add a manifest-verifier regression.

## Priority 2 — Usability and reliability

- [x] **T06 — Ship a one-command offline demo.** Start from `docs/DEMO.md`, `Makefile`, and `tests/fixtures/synthetic_only/bench_demo/`. Create a fresh-clone setup with an explicit dependency bootstrap, then one offline demo command for known same-writer, different-writer, and inconclusive cases. Include fixture ground truth, versions, redistributable rights, a generated report, and manifest verification/replay. Label fixture or smoke-profile outputs as such. Attribute all benchmark numbers to actual checked artifacts. **Accept:** a clean checkout with documented dependencies completes the demo offline without private corpora, API keys, or generated claims. Smoke-test the demo command in T10.

- [x] **T07 — Add evidence-quality checks before scoring.** Use `apps/api/textstyle_api/{routes,parsing,scoring_wiring}.py` and `apps/web/components/workspace/PairOptions.tsx`. Surface identical and overlapping evidence across sides, duplicate messages, sparse or unparseable input, timestamp coverage, and major differences in available writing. Explain how each issue affects eligibility and record any examiner review in the spec/report. Keep raw messages out of logs. Do not add an AI detector or treat the existing gate as a guarantee against impersonation. **Accept:** fixtures cover copied text, overlapping exports, missing dates, and legitimate same-topic writing without treating topic alone as duplication. Test the API and workspace review.

- [x] **T09 — Bound Cross-compare planning work.** In `apps/api/textstyle_api/cross.py` and `packages/core/textstyle_core/ingest/{selection,prepare}.py`, group messages by speaker with one pass per parsed file, reuse same-file preparation, and compute pair counts without enumerating the cross product. Enforce the cap before building pairs or scheduling scorers. Use early count bounds to avoid preparing accounts that will never be scored, and keep CPU-bound work off the request event loop. Preserve mapping, exclusions, ordering, and same-file self-pair suppression. **Accept:** a high-speaker fixture shows bounded planning, exact counts, and zero scorer calls on an over-cap run. Extend `tests/w1_g_api/test_cross_compare.py`.

- [x] **T10 — Gate the comparison workflow in CI.** Extend `.github/workflows/ci.yml`, `Makefile`, and Playwright coverage. Exercise import → evidence checks → one pre-specified comparison → view/export → replay, and check the exploratory Cross-to-Bench handoff. Include false-support and false-inconsistent cases, coverage abstentions, print parity, and tamper detection. Use deterministic fixtures with no network model or private data during tests. **Accept:** Linux CI runs the relevant Python tests, web production build, Chromium test, and offline demo smoke. Update instructions with the exact local commands.

## Research lane

- [x] **T08 — Measure multiple-candidate screening on held-out authors.** Own `experiments/configs/`, `experiments/notes/`, and related `packages/eval/` code. Freeze a plan before scoring: candidate counts 5, 10, 25, 50, and 100, truth present/absent, topic-matched impostors, sampling and tie rules, top-1 retrieval when present, any false SUPPORTS per query in both conditions, and author-clustered confidence intervals. Declare how you handle strata with too few authors. Use fresh held-out authors and frozen thresholds, with no reuse of sealed tests or threshold fitting on evaluation data. **Accept:** verified artifacts record denominators, provenance, and uncertainty, with a reproducible synthetic smoke test. Results stay in research and do not activate product screening or a new threshold.

## Existing checks

```sh
uv run pytest tests/w1_g_api/test_cross_compare.py tests/w1_g_api/test_i1_conditions.py tests/w1_g_api/test_case_validation.py tests/w1_g_api/test_audit_report.py
make check
make bench-smoke
(cd apps/web && npm run test:e2e -- e2e/cross-compare.spec.ts e2e/bench.spec.ts e2e/workspace-report.spec.ts)
# T10 workflow gate (CI job `workflow`, in this order):
make test-workflow
E2E_PORT=3501 make e2e
make demo
```

For handoff, report the assigned ID, changed paths, test commands and outcomes, and any open prerequisite. Leave other task boxes intact.
