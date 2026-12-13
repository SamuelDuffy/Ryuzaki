# Five-minute demo (outline 10A.13), as built

Runs on a fresh clone without private data for steps 0–4, 6 and 7a. Steps 5 and 7b need the
local datasets and a built profile. The research workbench (W3-C/D) and error explorer (W3-E)
were not built: those steps use files and scripts instead, as noted.

## 0. One command, offline, from a fresh clone (T06)
Needs git, make and [uv](https://docs.astral.sh/uv/) (uv installs Python 3.11 if it is
missing). The bootstrap needs the network once; the demo does not.
```bash
git clone <repo> && cd <repo>
make bootstrap     # uv sync --frozen: the locked Python packages (no LUAR weights, no torch)
make demo          # uv run --frozen --offline python scripts/demo_offline.py (40-120 s)
```
It runs the API in memory on the synthetic bench-demo exports
(`tests/fixtures/synthetic_only/bench_demo/`, ground truth in `ground_truth.json`) for three
known cases: Bob vs bobby_tides (same writer, expected SUPPORTS), Bob vs nightjar (different
writer, expected INCONSISTENT), Bob vs an 8-message excerpt of bobby_tides (too little text,
expected INCONCLUSIVE). It writes `artifacts/runs/demo_offline-<UTC time>/`: `report.md` and
`report.json`, per-case API reports, printable documents and replay manifests in `cases/`,
`smoke_profile.json`, `audit.jsonl` and `checksums.sha256`. Exit code 1 when a fixture hash, a
check, a manifest replay, the tamper check or a case outcome does not match.

Manifest verification and replay (T05): each case's manifest is exported from the API
(`GET /v1/comparisons/{job}/manifest`, saved as `cases/<case>.manifest.json`) and checked
offline by `verify_paths` (`apps/api/textstyle_api/replay.py`) against the committed inputs,
the exported report and `audit.jsonl`. It is then replayed through the service's scoring path
with a smoke profile rebuilt from scratch; the replay must give the same report hash. The demo
passes only if all three cases are `verified`. A tamper self-check then flips one bit of one
byte in a scratch copy of one questioned input (deleted afterwards; the committed fixtures are
only read and re-hashed at the end) and requires `failed` with `input_changed`. The report
lists each case's status, scope, replayed decision and check codes. The same check by hand:
```bash
R=$(ls -d artifacts/runs/demo_offline-* | tail -1); B=tests/fixtures/synthetic_only/bench_demo
uv run --frozen --offline python scripts/verify_manifest.py $R/cases/same_writer.manifest.json \
  --input known=$B/harbour-crew-discord.json --input questioned=$B/harbour-tips-telegram.json \
  --report $R/cases/same_writer.report.json --audit $R/audit.jsonl --hashes-only
```
By hand this ends `INCOMPLETE (hashes)`: manifest, inputs, report and audit pass, and the
profile check is `profile_missing`. The smoke profile is built in memory and has no artifact
file to hash or load, so only the demo itself (which rebuilds it) can do the full replay.

**Everything it scores is FIXTURE / SMOKE-PROFILE output, and labelled so.** The deployed `luar`
profile needs a private bundle and model weights, so the cases are scored by a smoke profile
built at demo time from generated synthetic personas (StyleDiffLR, Platt calibration and
thresholds on an author-disjoint validation half; the bench-demo writers are never used to fit
it). Its likelihood ratios describe a synthetic population, not real-world accuracy. The demo
also re-verifies the synthetic benchmark smoke run (`DEMO_FIXTURE`, metrics recomputed from
predictions) and lists the committed sealed-test results with their source files (checksum
check only: PARTIAL, as in step 1). No TEXTSTYLE_* variable, API key, model download or network
connection is used; outgoing connections raise while it runs.

## 1. A published run, its authors and exact source (1 min)
```bash
R=$(ls -d artifacts/runs/w4a_sealed_forum-*)
cat $R/eval_population.json          # split, pairs, distinct authors
python3 -m json.tool $R/manifest.json | grep -E 'run_category|dataset_version|source_rights|encoder_revision|test_author_count|git_sha'
uv run python scripts/verify_artifacts.py $R   # recomputes every metric from predictions
```
Shows: SEALED_TEST, the dataset version, the rights decision id, the pinned LUAR revision,
and the author count. On the machine that ran it, the verifier recomputes every metric and
checks the checksums. On a fresh clone it reports PARTIAL, because prediction files stay
local: it checks every other file and prints the predictions' recorded hash.

## 2. The strict low-FPR regime (1 min)
- `docs/figures/w3a_false_supports_by_size.png`: false SUPPORTS by text size (validation).
- `artifacts/analyses/w4a_apply-forum-test-*/report.json` → `primary`: TPR at FPR ≤ 5% and
  ≤ 1% on the test, with author-grouped CIs.

## 3. Same-topic negatives (30 s)
The forum primary metric uses **same-topic** different-author pairs (the hardest negatives):
0.857 [0.763, 0.929]. Compare with the all-negatives AUC in the same report. Topic leakage
on Reddit was examined in `experiments/notes/X1.md`–`X3.md`.

## 4. LUAR vs fusion, paired (30 s)
`docs/decisions/ADR-fusion.md` and the paired comparisons in
`artifacts/comparisons/w3a-cllr-*` / `w3a-tpr5-*`: fusion did not beat LUAR alone beyond the
CI (rule 8), so the deployed profile is LUAR only. Latency: `timings.json` in each run.

## 5. One case in detail (1 min; needs local data and a built profile)
Not the planned error explorer. Instead, run a held-out validation pair through the API and
open the printable report:
```bash
TEXTSTYLE_PROFILE_BUNDLE=data/models/profile-luar-bac18e3a.pkl \
  uv run python scripts/acceptance_api.py --register sms --n 6
```
Then, in the web app's Compare page (`/`), add two files, compare, open the full report and
then "Open the printable report for signature".
It shows the LR, the validation table for the case's conditions, the readable habits
(shared unusual habits, unusually different habits) and the evidence hashes.

## 6. Reproduce a number (30 s)
```bash
cat $R/config.json                    # the exact run config
cat experiments/configs/w4a_sealed_forum.yaml
uv run python scripts/w4a_sealed_apply.py --register forum --run $R \
    --profile data/models/profile-luar-4ca64b1d.pkl   # needs the profile bundle
```
Every number in README / MODEL_CARD / VALIDATION_REPORT names the artifact it came from.

## 7a. Synthetic case, no model needed (1 min)
```bash
cd apps/web && npm install && npm run dev        # http://localhost:3000/workspace
```
Without the service, the case workspace shows a labelled synthetic demo case (fictional files
and accounts) with the pre-comparison checks. Nothing is scored. (The older in-browser
`/demo/compare` flow was retired on 2026-12-07.)

## 7b. Real service (needs local data)
```bash
TEXTSTYLE_PROFILE_BUNDLE=data/models/profile-luar-bac18e3a.pkl \
TEXTSTYLE_AUDIT_LOG=/tmp/textstyle-audit.jsonl \
  uv run uvicorn textstyle_api.main:app &
cd apps/web && NEXT_PUBLIC_API_BASE_URL=http://localhost:8000 npm run dev   # / (Compare)
uv run python scripts/verify_audit_log.py /tmp/textstyle-audit.jsonl
```
