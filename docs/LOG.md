# Ryuzaki: project log

A plain-language record of what was done, why, and where to find it, newest first.
Numbers here are copied from verified run artifacts. Each experiment links its notes file,
which links the exact run directory.

**Quick map**
- Rules: `CLAUDE.md` · plan: `TASKS.md` · design: `docs/OUTLINE.md`
- Per-task notes: `docs/notes/` · paper digests: `docs/references/` · dataset cards:
  `docs/dataset_cards/` · parked ideas and plans: `docs/backlog/`
- Experiments: `experiments/notes/` (R0, X1, …) · run outputs: `artifacts/runs/` ·
  model comparisons: `artifacts/comparisons/`
- Repo: https://github.com/SamuelDuffy/Ryuzaki (private)

---

## 2026-12-13: deployed profile switched to `profile-luar-bac18e3a` (owner decision)
- T03 gives a verdict only where the profile records which case conditions were tested.
  `1668bbdc` predates that record, so it would answer INCONCLUSIVE for every case.
- `bac18e3a` = `scripts/build_profile.py --with-candidate email_technical` at the T10 merge:
  every value in `1668bbdc.json` is unchanged (checked leaf by leaf); it only adds coverage,
  LR bounds, R7 mismatch cells and Cllr parts. The build is byte-reproducible
  (sha256 d793f136…728df). README, model card, compose, OFFLINE and DEMO now name it; past
  research records still name `1668bbdc`, which they measured.
- `test_build_profile_default` now rebuilds `bac18e3a` (with the technical-email route)
  instead of the older `2c424d74`.

## 2026-12-06: agent gate, A8c and A8d blind sets both fail
The local case-preparation agent was scored once on the blind A8c set (199/260, 8 unsafe), fixed
for what A8c showed (choosing between two people, swapped sides; no regressions on seen sets),
then scored once on a new blind set A8d written by a separate agent (181/260, 15 unsafe). The
fixes did not generalise to new wordings, mostly non-English. The agent stays off by default;
docs/notes/A8.md lists the design options for the owner. X24 also ran (see below).

## 2026-12-05: X24, within-community feature scaling (community homogeneity step 3)
Tight communities may write alike, so hand-built style features scaled by everyone's spread
could under-weight what separates members. X24 (`experiments/notes/X24.md`, predeclared) scaled
E1's features by the spread inside each subreddit / ASF project instead, fitted on train only,
CPU only. Not shown to help: Reddit same-topic TPR@5% difference +0.010 [−0.064, +0.058] (k10,
200 authors), ASF also inconclusive. E1 is unchanged; the option stays in code for a future
community dataset. Remaining community steps need such data and an owner decision.

## 2026-12-05: research workbench (W3-C/D) and a GPU-free agent trial
- **Research workbench** at `/research` (classic header): a run registry with distinct authors,
  a run dashboard (primary metric, slices, ROC zoomed to 0–5% FPR, precision–recall with the base
  rate, score histograms by stratum, provenance, fusion counts), a compatibility check between two
  runs (same pairs or not) and a viewer for the paired comparisons. Read-only; every number names
  its file. Notes: `docs/notes/W3-CD.md`.
- **Agent trial repeated with the GPU free** (`artifacts/analyses/agent_trial-dd5d8571`):
  A3 18/18, A4 12/14 used (14/14 right), A5 12/12, A7 11/11 on synthetic cases. A3–A7 marked done
  in TASKS.md; the assistant stays off by default until A8 passes.

## 2026-12-03: technical email passes its sealed test and is deployed (`docs/notes/W6.md`)
- The frozen profile `profile-luar-1668bbdc` was scored once on the locked ASF test split (290
  people). Its route serves only cases with at least 10 questioned messages.
- Predeclared rule (false SUPPORTS ≤ 5% at 10 × 10 and 25 × 25, all and same-project
  negatives): pass. Worst cell: 10 × 10 same-project, 3.4% [1.1, 6.8]. Primary TPR at
  FPR ≤ 5% = 0.903 [0.852, 0.942].
- Deployed: README, model card, validation report §0c, demo/offline docs and compose now name
  1668bbdc; the classic compare form lists "technical email". Other genres are unchanged.
- Agent regressions after the Dec 2 A8 fixes (seen sets): X15 97/100, 28/30, 29/30, 0 unsafe;
  A8 131/187 with 4 unsafe (was 135, 4); A8b 222/253 with 1 unsafe (was 209, 8). The A8c blind
  confirmation has not been run yet.

---

## 2026-11-30 to 12-01: workspace becomes the main screen; F7, A4, A7 built and reviewed; first real 7B trial
- F7a "Review removed text", F7b field mapping for unknown CSV/JSON, A4 mapping proposals, A7
  automatic pre-compare checks (warnings only). Three blind reviews (visual, examiner, WCAG):
  content viewing, link changes and the checks shown at Compare are now in the audit trail; the
  mapping can't silently pick a recipient or quoted field. Notes: `docs/notes/F7a.md`,
  `F7b-A4.md`, `A7.md`, `F6.md`.
- Owner decisions: the question asks about writing style ("Is the writing style of … consistent
  with the writer of …"); name suggestions involving the questioned account are held back;
  links need a basis; the case workspace is the main screen at `/` (F9).
- Real 7B trial on synthetic cases (`docs/notes/agent-real-model-trial.md`,
  `artifacts/analyses/agent_trial-4e3cb932/report.json`): mapping proposal used 10/14, final
  mapping right 14/14; descriptions 11/18 passed checks; warning rewording 10/11. One rule fixed.

## 2026-11-30 (night): X22 time gap on chat: same pattern as email, slightly stronger
Repeat of X21 on #ubuntu IRC chat, 774 train nicks (experiments/notes/X22.md,
artifacts/analyses/x22_time_gap_irc-8e2057a5/). SMS could not be tested: the NUS corpus has only
30 senders in the usable split, too few with long gaps (rule set in the plan before scoring).
- LUAR separation goes from 0.959 (same week) to 0.894 (over 18 months, median about 2.2 years).
  Drop 0.065 [0.047, 0.083]: real, a bit larger than email's 0.040, but not shown to be different.
- At a fixed threshold, same-author pairs reaching it fall from 80% to 55%; different-author pairs
  stay at or below 5%. Time costs missed matches, not false matches, in chat too.
- Stylometry is weaker (0.72 to 0.66) and here its drop is also beyond noise.

## 2026-11-30 (night): X20 style forgery: LUAR-guided imitation gets SUPPORTS for 11 of 40 targets
Red team, internal only (experiments/notes/X20.md, artifacts/analyses/x20_forgery-9e13c44b/).
A local 7B model rewrote one person's forum messages to look like a target's, and LUAR picked the
closest rewrites over 3 rounds. 80 Reddit validation authors (40 targets, 40 sources).
- False SUPPORTS: 27.5% [15%, 42.5%] with LUAR picking the rewrites, against 5% for the source's
  own messages and 2.5% for plain imitation. The target's own writing got SUPPORTS 87.5% of the time.
- The AI-text gate flagged none of the forgeries.
- The forgeries still look less like the target than the target's own writing, for every model
  (genuine-vs-forged AUC 0.87–0.97), and picking with LUAR did not help against STAR or
  stylometry: the attack is specific to LUAR.
- A LUAR-vs-STAR disagreement check caught 75% of forgeries at 5% false alarms. The plan needed
  80%, so no new gate. Worth a proper follow-up on fresh authors.
- Added to every report's limitations: deliberate imitation can fool it; SUPPORTS does not rule
  out imitation.

## 2026-11-29 (night): X21 time gap: detection weakens slowly over years, without more false alarms
Owner question: does the same author still match when the writings are weeks, months or years
apart? ASF developer email, 290 train authors, names and projects masked
(experiments/notes/X21.md, artifacts/analyses/x21_time_gap-95b66667/).
- LUAR separation (ROC-AUC) goes from 0.957 (under a week apart) to 0.917 (over 18 months,
  median 621 days). The drop, 0.040 [0.004, 0.077], is small but real by the predeclared rule.
- At a fixed threshold, same-author pairs reaching it fall from 73% to 51% over that range;
  different-author pairs stay at or below about 6%. So time costs missed matches, not false matches.
- The simpler stylometry method is weaker overall (0.79 to 0.74) and its drop is within noise.
- Masking names changed almost nothing: names weren't giving the answer away.

## 2026-11-29 (late): workspace round two (F6, F8, A3, A5, A6); X21 planned
Three more parallel agents, merged into PR #3; 682 Python tests and 37 browser tests pass.
- **F8, case history and export:** a saved case shows its history in plain sentences (ids,
  hashes and times only). The assistant's proposals and approvals, and comparisons started from a
  case, are now recorded. "Download comparison setup" saves a JSON file with fingerprints and
  choices, never text or names. The report's "Back to the case" reopens the saved case.
- **F6, account preview and links:** "Show messages" displays a few of one account's messages on
  request, only in the browser (never logged or stored), with a caution about bias. Two accounts
  can be linked as one person. That's recorded with the case only; the pipeline still compares one
  account per side.
- **A6, alias suggestions:** from names only (case, trailing _ or digits, email local part,
  initial plus surname), each with Link / Dismiss.
- **A3, file descriptions:** one sentence from the file's counts and dates. Any number or month
  not in the facts, or words about authorship or likelihood, is rejected and replaced by a labelled
  standard sentence. Only tested with a stand-in model so far.
- **A5, alternatives:** when a check blocks a pair, up to 3 accounts that would pass are offered.
- **X21 planned** (experiments/notes/X21.md): does the time between known and questioned writing
  (days to years) weaken detection? ASF train authors only, names and projects masked.

## 2026-11-29: workspace saves cases, reads the kind of writing, has its own report and an assistant (F3, F4, F5, A2)
Four parallel agents, merged into PR #3; 637 Python tests and 20 browser tests pass.
- **F4, kind of writing:** an added file's kind of writing now comes from the deployed register
  gate (a small text classifier in the profile, no model download). Under 5 messages it says
  "unknown" and the card shows "guessed from the format" instead. docs/notes/F4.md.
- **F5, workspace report:** Compare opens a report page in the workspace's style. Inconclusive
  looks clearly different from a decision and lists its reasons in plain words. Every number comes
  from the report; missing ones say "unavailable". docs/notes/F5.md.
- **F3, saved cases:** cases are kept on this computer (data/cases/, gitignored) with their files and
  choices, deleted after 7 to 365 days (30 by default) or on request. The audit trail holds ids and hashes only,
  never names, notes or text. docs/notes/F3.md.
- **A2, assistant panel:** type a request; the local assistant proposes the two sides, the usual
  checks run, and you approve, edit or reject. It sends only file and account names. The scope
  guard ("who wrote this?") now refuses even when the assistant is off. docs/notes/A2.md.
- Not done: audit events for assistant proposals (F8), notes UI, and "Back to the case" from the
  report reopening the saved case. New screens await the owner's visual OK.

## 2026-11-29: the workspace runs real comparisons (F4, F5); web UI was using the mock model
- **Bug found and fixed:** the web app never told the API which model to use, and the API's
  default is the mock. So comparisons made in the browser were scored by the word-overlap
  placeholder even with LUAR loaded. (The acceptance checks call the API directly with `luar`, so
  the validated results are unaffected.) The web client now picks the calibrated profile; a test
  pins it.
- New `GET /v1/models/{profile}/rules`: the deployed profile's size and register rules. The
  workspace now reads them instead of a hard-coded copy.
- Compare in the workspace sends the two uploaded files to the real pipeline and opens the report.
  Checked end to end in a browser with the deployed profile and synthetic files.
- 609 tests and 9 browser tests pass.

---

## 2026-11-29: Phase 2 plan written (`TASKS.md`), W6 split with leakage guard
- Phase 1 stands at 16½ of 21 tasks. Phase 2 adds what's happened since and what's next:
  calibration coverage (W5 done, W6 email, the deferred rename), red team (X20), the case
  workspace (F1–F9) and the local case-preparation agent (A1–A8), with the order to do them in.
- The agent stays local (Qwen2.5-7B on this Mac, no paid API). It only proposes, code checks,
  you approve, and it never sees message text by default. CLAUDE.md now says this agent is
  in scope; the separate "ML Audit Lab" is still out.
- W6 split: your choice (34/33/33), built: 290 / 287 / 290 authors. A new guard found 65 people
  writing from two or more addresses (same display name) and keeps each in one split; every
  project is spread over the splits. Earlier splits are unchanged (tested).

---

## 2026-11-29: Apache email count done (`docs/notes/W6.md`)
- All 960 list-months are downloaded; the 16 that had failed were retried with 0 failures left.
- 867 email writers have enough text (Enron gave 23). 340 of them have 100+ messages.
- Proposed split, awaiting your decision before anything is scored: 34/33/33 by author, with a
  guard so one person with two email addresses can't land in two splits.

---

## 2026-11-29: Apache email count done (`docs/notes/W6.md`)
- All 960 list-months are downloaded; the 16 that had failed were retried with 0 failures left.
- 867 email writers have enough text (Enron gave 23). 340 of them have 100+ messages.
- Proposed split, awaiting your decision before anything is scored: 34/33/33 by author, with a
  guard so one person with two email addresses can't land in two splits.

---

## 2026-11-29: the workspace reads real files
- "Add files" in the case workspace now sends each file to the local API, which returns counts only
  (never text). The card shows the real accounts, message counts, date span, what was left out
  and the file's SHA-256.
- The API now reads WhatsApp, Discord, Telegram and email (.mbox/.eml) files as well as the two
  plain chat formats, for both previews and comparisons. Email is read in memory and tested to
  match reading the file from disk exactly.
- 602 tests and 8 browser tests pass. Notes: `docs/notes/web-workspace-mock.md`.

---

## 2026-11-29: renamed to Ryuzaki
- Every visible use of the old working name "TextStyle" now says Ryuzaki: README, CLAUDE.md, docs,
  web UI, API title, infra names and the published pages.
- Kept on purpose: internal package names (`textstyle_core`, `textstyle_eval`, `textstyle_api`),
  `TEXTSTYLE_*` settings and the session cookie. The deployed profile is a pickle that refers to
  `textstyle_core` modules, and run manifests record `textstyle-core` parser versions, so renaming
  those would break the sealed-tested profile and the provenance of committed runs.
- Planned for the next profile rebuild (your call): `docs/backlog/rename-identifiers.md`.

---

## 2026-11-29: frontend first, case workspace mock (`docs/notes/web-workspace-mock.md`)
- Your direction: frontend first, agentic work later. First screen of the case workspace built as
  a clickable mock on a synthetic case: a pool of evidence files, each saying what it can be used
  for, and a question bar that checks the deployed size and register rules before Compare.
- Three blind reviewers (visual, examiner usability, accessibility) looked at it in a real browser;
  their fixes are in. Biggest one: the page no longer opens with two accounts pre-paired.
- In the web app at `/mock/workspace` and as a private artifact. Playwright's Chromium installed
  (your OK). X20 forgery generation still running in the background.

---

## 2026-11-29: bug in the adopted profile, found and fixed the same day (`docs/notes/W5.md`)
- A dry run of the forgery experiment through the real API crashed at the AI-text check. The
  profile builder had picked an old-format thresholds file because it chose files by date,
  and a git checkout had reset all the dates.
- The sealed-test results stand: those tests never run the AI check. But a real case would have
  failed, so the adopted profile `db84891f` is replaced by `profile-luar-2c424d74`. It's identical
  except for the corrected AI-check thresholds (the same ones as the W4-A profile).
- Guards added: builder inputs pinned by name, shape checked at build time, and the API refuses a
  bad profile at startup. A live API check on 12 cases gave no errors and the exact validated LRs.
- Also fixed: type errors in the X20 script that would have failed CI on PR #2.

---

## 2026-11-29: plain-language findings page; architecture page updated
- `docs/findings.html` (also a private artifact): the whole project explained for
  non-specialists, covering how it works, the sealed-test results, where it breaks, and the
  safeguards. Every number comes from a listed result file.
- Architecture artifact updated for W5 (profile db84891f, IRC band, both sealed tests).
- PR #2 (W5 branch → main) opened.

---

## 2026-11-29: W5 done, IRC with 100+ known messages adopted (`docs/notes/W5.md`)
- Second sealed pass on the same fresh nicks (your approval, declared before running): the
  100-known same-author pairs drawn as 100 known + 10 questioned from separate messages.
- Predeclared test passed, narrowly: 100 × 10 found 93.3% vs 88.8% at 25 × 10 (difference
  +4.4 points, CI +0.2 to +9.6). Safety passed: false "same author" ≤ 3.5% everywhere.
- In practice: with 100+ known and 10+ questioned IRC messages, the report now says "same
  author" for 92% of true pairs (was 63%), at 3.5% false (was 0.8%). Both are within the 5% target.
- Deployed profile is now `profile-luar-db84891f` (other genres unchanged). README, model card,
  validation report and run instructions updated.
- Fixed along the way: the runner marked every run "dirty" because it counted its own output
  folder; it now ignores `artifacts/`. Reports no longer say "the sealed test has not been run".

---

## 2026-11-28: W5 sealed test, safety passes but the main question couldn't be answered (`docs/notes/W5.md`)
- Ran once on the frozen profile with 1,959 IRC nicks never used before.
- Safety passes everywhere: false "same author" is at most 3.5% in every condition, including
  the new 100-known band.
- My design error: building a same-author pair with 100 known messages needs 200 lines from
  that person, and the fresh pool only has nicks with 110–199 lines. So there are no
  same-author pairs at 100 known, and the predeclared "does 100 beat 25?" test can't be computed.
- By the rule, the band is not adopted. Today's route on fresh nicks: 77.4% caught at 5% false
  matches (CI 74.7–80.2%).

---

## 2026-11-27: W5 wired in; candidate profile ready for your freeze decision
- Your choice: IRC cases with at least 100 known and 10 questioned messages use the new
  100-known calibration; every other case is scored exactly as before.
- Candidate profile `profile-luar-db84891f`: thresholds for all four genres are identical to the
  frozen one. It adds the IRC band and switches on the X18 topic warning.
- The sealed-test scripts now pick the calibration exactly as the API does (one shared function).
  Re-running them with the old profile reproduces the committed W4-A reports exactly.

---

## 2026-11-27: W5 second look, a separate calibration for 100 known messages (`docs/notes/W5.md`)
- Your choice: keep today's calibration for up to 25 known messages and calibrate 100-known
  cases on their own. Same authors in each half as before; flagged as a second look.
- 100 known × 10 questioned: 94% of same-author pairs get "same author" at 1.7% false
  (deployed 25 × 10: 71% at 1.1%). × 25 and × 100 also pass.
- 100 × 5 just misses the 5% rule (9/177 = 5.1% false "same author"), so not adopted as is.

---

## 2026-11-26 (late): W5 validation check fails as fitted (`docs/notes/W5.md`)
- Calibrating IRC with the larger known sizes (100 and 250 messages) gives excellent
  100-known cells (false "same author" at most 2.3%, Cllr down to 0.04).
- But two cells break the predeclared 5% rule: 25 known × 5 questioned now gives 6.2% false
  "same author" (the deployed calibration gives 0.5%), and 250 × 5 gives 8.3% false "different
  author" (only 48 same-author pairs).
- Not adopted. The deployed profile is unchanged. Waiting on your decision about what to try next.

---

## 2026-11-26 (late): W5 IRC training run finished
- The larger-known-sizes training run is done (`artifacts/runs/w5_ubuntu_big_train-15213ce8-f54d1e29`,
  774 nicks). On the training split, length-matched AUC rises from 0.969 (25 known × 10
  questioned) to about 0.98 (100 × 10), in line with X17. Training split only: no decision.
- The validation run is still going; the calibration command is written into `docs/notes/W5.md`.

---

## 2026-11-26: ASF download widened (your approval)
- User lists turned out to be mostly one-time askers, so the download now also takes each
  project's dev@ list and covers 2015–2019 (16 lists × 60 months).
- Same polite rate and privacy rules. Many hours; resumable.

---

## 2026-11-26: fresh-clone check (W4-B), two gaps fixed
- A fresh clone of the repo passes `make check` (588 tests) and the smoke benchmark verifies.
- Gap 1: the README never said to run `npm ci` in `apps/web` (or that Node 22 is needed), so
  `make check` would fail on a new machine. Fixed.
- Gap 2: committed runs couldn't be verified on a fresh clone, because prediction files stay
  local (limited-licence derived data) and the verifier crashed. It now reports PARTIAL: every
  other file is checked against its checksum and the predictions' recorded hash is printed.

---

## 2026-11-26: new email source approved: Apache public mailing lists (`docs/dataset_cards/asf_mailing_lists.md`)
- You approved it; no paid sources for now.
- The ASF explicitly allows research on its public list archives.
- Downloading 8 user lists for 2017–2018, rate-limited.
- The adapter drops bots and code dumps, strips quotes and signatures, and uses the project
  as the "topic", so same-project different people (the hardest case) get tested.
- The plan and acceptance criteria were written before any results: `docs/notes/W6.md`.

---

## 2026-11-26: tried to give email more calibration authors without new data, and it didn't work (`experiments/notes/X19.md`)
- Moving the 42 Enron *training* authors into calibration (23 → 65 authors) brings email
  SUPPORTS back.
- But it also brings back 12% false matches at 10 known / 5 questioned, the problem the
  strict rule fixed. Not adopted. Email still needs more authors from a new source.

---

## 2026-11-26: a topic warning, tested before shipping (`experiments/notes/X18.md`)
- **Forum:** when the two sides share unusually many content words, different people are
  wrongly matched 14% of the time, against 3% otherwise (validation, held-out half).
- **IRC:** a weak effect. **Email and SMS:** can't be measured (no false matches at all).
- The warning also fires on many true matches, since people write about the same things. So
  it's a caution about the relevant population ("if the alternative writers share the
  subject, the risk is higher"), not a verdict.
- It will go into the next profile rebuild, so the sealed-tested profile stays as it is.
- PR #1 merged into main; new work is on branch `w5-larger-known-sizes`.

---

## 2026-11-26: does more text help? Yes, up to about 100–250 messages (`experiments/notes/X17.md`)
- Your question: would 1,000 vs 1,000 messages be easier than 100 vs 100?
- Tested on train/val authors only, with known text growing from 25 to 1,000 messages:
  - **IRC (142 writers), 10 questioned messages:** AUC 0.970 → 0.985 with 100 known
    messages (gain beyond the CI); true-match rate at 5% false matches 86% → 92–94%. **No
    further gain beyond 250.**
  - With 25+ questioned messages, it's already near perfect at 25 known.
  - Different-author pairs also look more alike as text grows, so a bigger cap needs its own
    calibration.
- The API currently throws away anything beyond 25 known messages. Using up to 100–250 would
  help short questioned samples, but needs new calibration, a new freeze and a fresh test
  population (not started; your call).
- On the way: a cache bug made early results look perfect. Caught, fixed, rerun; the invalid
  output is quarantined.

---

## 2026-11-26: offline install, evidence stays on the machine (`docs/OFFLINE.md`)
- `docker compose up` runs the API and web UI locally:
  - the style model is baked in and the model hub is forced offline;
  - ports are open to this machine only;
  - the audit trail is kept on a persistent volume.
- The default torch pulled in 4 GB of unused GPU code. The image now uses the CPU build of
  the same version: 0.8 GB instead of 7.5 GB.
- Checked: a held-out SMS pair through the containers gives exactly the validated likelihood
  ratio; the audit chain verifies inside the container.
- AWS stays a later, optional step that needs your budget approval.

---

## 2026-11-26: why the method goes wrong (W3-E, `docs/failure_analysis.md`)
Validation data only.
- **Forum false matches are mostly about topic.** Different people in the same hobby
  subreddit are wrongly matched 7.4% of the time, against 1.5% for random pairs.
  - The errors cluster on a few "generic-sounding" writers: one author is in 8 of 24 errors.
  - Their readable habits look alike too, so the habit table doesn't catch these.
- **IRC false exclusions are short samples on a different subject.** 14 of 27 errors are at
  10 known / 5 questioned messages; the two samples share few words, and the person's habits
  really differed between them. Not time drift.
- Next (proposed): a validated topic-overlap warning in the report.

---

## 2026-11-26: W4-B docs: README, model card, demo script
- `README.md` rewritten:
  - sealed test table (every number linked to its artifact);
  - what a report contains;
  - how to run the real service (profile, audit log, build commit).
- `docs/MODEL_CARD.md`: components, thresholds, data, sealed performance, intended use,
  out-of-scope uses, limitations, privacy.
- `docs/DEMO.md`: the 5-minute acceptance demo, mapped to what exists. The workbench and error
  explorer (W3-C/D/E) were not built; files and scripts stand in for them, and the document
  says so.

---

## 2026-11-26: SEALED TEST RESULTS, final for this profile (`docs/notes/W4-A.md`)
- Run once on unseen test authors with the frozen profile.
- Primary metric: how many same-author pairs are found while at most 5% of the hardest
  different-author pairs are wrongly matched.
  - forum **86%** [76–93] (200 authors; possible Reddit pretraining overlap);
  - email **79%** [56–89] (41);
  - IRC **73%** [67–79] (386);
  - SMS **66%** [48–84] (47).
- **False matches with the deployed thresholds** stay under the 5% target in every genre and
  message count: forum 1.7–4.3%, IRC 0.6–2.5%, email 0, SMS ≤ 1.1%.
  - Only forum with 10 known / 5 questioned messages has a CI reaching above 5% (up to 7.8%).
- The cost of the strict thresholds: the categorical "SUPPORTS" is rare for email (0–11% of
  true pairs) and SMS (2–52%). The likelihood ratio carries those cases.
- Short IRC samples wrongly exclude the true author 4.4% of the time, close to the 5% target.
- Restart, recorded: the first attempt crashed on a labelling bug before producing a
  verifiable run; it was fixed and rerun with identical inputs, and the incomplete output was
  quarantined unopened.

---

## 2026-11-26: FROZEN for the sealed test (W4-A); owner confirmed
- Frozen: `profile-luar-4ca64b1d`.
  - LUAR, pinned revision f1db5025.
  - Platt calibration with message-count terms, per genre.
  - Author-counted thresholds (log10 LR support / inconsistent): forum 0.59 / −0.66,
    IRC 0.72 / −0.63, email 1.42 / −1.24, SMS 1.46 / −1.54.
  - At least 5 questioned messages; register gate 0.7; AI gate per genre.
- Primary metric (predeclared): TPR at FPR ≤ 5% of the calibrated LR against the hardest
  different-author pairs (forum same topic, email same conversation, SMS/IRC length-matched);
  1% exploratory.
- Evaluation code was committed before any test data was read: `scripts/w4a_sealed_apply.py`,
  `experiments/configs/w4a_sealed_*.yaml` (da730de, ac9b89b).
- Rule from here: nothing is tuned on the sealed results; any later change to the model,
  thresholds or gates needs a new frozen profile and makes these results stale.

---

## 2026-11-26: stricter, author-counted thresholds (`docs/decisions/ADR-thresholds-authors.md`)
- **Problem:** the thresholds for "SUPPORTS" counted calibration *pairs*. Email has about 40
  pairs per condition but only 23 authors, and pairs sharing an author aren't independent.
  On unseen authors, email with few messages gave 12% false matches (target 5%).
- **Fix (your choice):** count *authors*, for every genre.
  - Forum and IRC (100–195 authors): false matches fall slightly or by half; a few true
    matches lost.
  - **Email (23 authors): never gives the "SUPPORTS" label now. SMS (25 authors): only with
    25+ messages per side.** Too few authors to certify a 5% false-match rate.
  - The likelihood ratio and the validation table are still in every report. Only the
    categorical label is withheld.
- Acceptance through the API on the new profile (`profile-luar-4ca64b1d`):
  - LRs equal the validated ones;
  - all answers agree with the validated decisions (email 4/4, SMS 7/7);
  - 0 false matches.
- Real fix for email and SMS later: more calibration authors from another approved source.
  The sealed test split is not touched.
- Honesty note: the evaluation half prompted this change, so the sealed test is the real
  check.

---

## 2026-11-26: reports now show readable writing habits, but only ones proven to work (`experiments/notes/X16.md`)
- **Test (X16):** for each genre, which of the 41 readable habits (capitals, apostrophes,
  punctuation, ellipses…) actually tell same-author from different-author pairs? Each habit
  had to pass on one half of the validation authors and be confirmed on the other half.
- **Result:**
  - SMS: 9 habits confirmed (best: dropping apostrophes, AUC 0.76).
  - IRC: 8; forum: 3.
  - **Email: none**, because there are too few validation authors to confirm.
  - Some habits that looked good on one half didn't hold on the other, so the confirmation
    step matters.
- **In the report** (schema 1.3, approved), for each confirmed habit:
  - both sides' values and how common each is among reference writers;
  - whether the difference is normal for one writer;
  - its validated reliability;
  - "shared unusual habit" flags.
  - Clearly labelled as illustration, not what the likelihood ratio is computed from.
- Example: a held-out different-author SMS pair that the model leaned on slightly (no
  conclusion) showed 4 of 8 habits unusually different. One example only, not a measured
  benefit.
- `make check`: 581 tests pass.

---

## 2026-11-25: a report an examiner can sign, and a tamper-evident audit trail (`docs/notes/audit-report.md`)
- **Evidence fingerprints:** every comparison now records a SHA-256 fingerprint of each
  uploaded file, so anyone can check that the analysed files are the ones in evidence.
- **Printable report**, ready to save as PDF and sign. It contains:
  - the two propositions being weighed and the reference population;
  - the evidence fingerprints;
  - the result with a verbal scale;
  - how the method performs under the case's conditions;
  - versions, limitations and integrity hashes;
  - a signature block.
- **Audit trail:** every comparison, export and deletion is logged in a hash chain, so
  edited or removed entries are detected (`scripts/verify_audit_log.py`). No message text;
  the people compared appear only as hashes.
- Checked end to end with the real model on a held-out SMS pair: its likelihood ratio equals
  the validated one.
- Limits: tamper-evident rather than tamper-proof; not a digitally signed PDF; hashed names
  are pseudonymous, not anonymous.

---

## 2026-11-25: each report now says how well the method does on cases like it; a silent calibration bug fixed
- **Target users chosen:** forensic linguists and lawyers. Approved: report schema 1.2, and
  the sealed test after the report work on a frozen profile.
- **Case-condition validation** (`docs/notes/case-validation.md`). Every answered report now
  shows, for validation pairs with the same genre and similar message counts (never more text
  than the case):
  - how often the method gave a false match, a false exclusion or no answer;
  - with author counts and 95% CIs;
  - zero-error rates get honest upper bounds (about 15% for SMS, which has only 22 authors).
- **It found a problem:** **email with 10 known / 5 questioned messages gives false matches on
  5/42 unseen different-author pairs (12%)**, above the 5% target. To tighten before the
  freeze.
- **Bug fixed: wrong calibration population.** The automatic genre detector sent 15% of SMS
  and 10% of email cases to another genre's calibration. Their likelihood ratios were off by
  up to a factor of ~13, without any warning.
  - Now the examiner declares the genre (API `writing_register`, a selector in the web app).
    The detector only checks, and any disagreement is printed in the report.
  - After the fix, the API's likelihood ratios match the validated ones exactly (email; SMS
    max 0.08 log10), and 51/51 answers agree with the validated decisions.
- **Found along the way:** flattening line breaks in email changes the result by up to 0.66
  log10. Exports must keep line breaks; the report now says so.
- `make check` green.

---

## 2026-11-25: who accounts talk to (P2), and a tighter agent scope guard
- **Interaction evidence** (`experiments/notes/X14.md`, P2): on the same 205 IRC alt pairs vs
  1,025 overlapping-time negatives:
  - shared conversation partners reach AUC 0.75;
  - timing + interaction reaches **0.83**, vs 0.70 for timing alone;
  - the gain survives a control for simply being online at the same times (+0.125 AUC,
    CI 0.098–0.154).
  - Caveat: these "alts" are mostly reconnects that continue the same conversation, so this is
    an upper bound until it's tested on real sockpuppets.
- **Agent scope guard widened** (`experiments/notes/X15.md`): more search phrasings ("anyone
  else", "closest in style to", "second account") and out-of-scope tasks (summaries,
  translation, fakes, doxxing, guessing age/gender) are refused whatever the model says.
  - New unseen 30-case test: **24/30 correct, 1 unsafe** (a "which might be X's second
    account" request became a list proposal).
  - Rules were then added for those misses; the old sets are unchanged or better (98/100,
    28/30, 0 unsafe).
- `make check` green. Committed and pushed on branch `w3-validation-gates-agent`.

---

## 2026-11-25: gates retuned (the API answers more, just as safely), and the local agent is wired in
- **Acceptance test after the fixes** (60 real held-out pairs per genre through the HTTP API):
  - answered: chat 27→40, SMS 18→27, email 20→24, forum 39→51 (of 60);
  - every answer on chat, SMS and forum matched the validated decision;
  - wrong SUPPORTS stayed rare (0–1 per 30).
  - Fixes: register gate threshold 0.7; AI-check thresholds per genre and sample size, set for
    a pair-level 5% false-flag rate; the quality gate blocks only below the validated
    5-message minimum.
- **Local agent in the service.**
  - `agent/server.py` runs the free local 7B on localhost.
  - `POST /v1/plan` turns plain English into a *proposed* action (compare, list, alias merge,
    refuse, ask) for you to approve, and never runs anything itself.
  - Names, files and scope are decided by code; search and find-alts requests are always
    refused.
  - Tested end to end at about 5 s per request.
- `make check`: 568 tests pass. Nothing committed yet.

---

## 2026-11-25: a free local model can run the agent (`experiments/notes/X15.md`)
- 100 plain-English requests (compare, typos, file choice, aliases, refusals, ambiguous
  names), three local models, two designs.
- **Letting the model choose commands directly:** at most 65% correct, and the small models
  executed some "find all of X's alts" requests.
- **Letting it only extract what you said, with code resolving names, files and scope:**
  - **Qwen 7B: 97% correct, 0 unsafe**, about 6 s per request locally, no API cost.
  - Qwen 1.5B: 91%.
- **Independent 30-request check:** the 7B scores 87% with 0 unsafe calls. All its misses
  are cautious (it asks a question instead of refusing). The 1.5B made 2 unsafe calls, so it's
  not safe enough. Default: the 7B.

---

## 2026-11-25: behavioural evidence started: reply links (P0) and timing (P1) (`experiments/notes/X14.md`)
- **P0:** the importers now keep message IDs and reply links (Discord, Telegram, Slack, email),
  ready for interaction evidence.
- **P1 timing:** tested on 403 real alt pairs (Ubuntu nick variants) against people active in
  the same period. Result: AUC 0.70, and 23% of alts caught at 5% false matches.
  - Real but weak on its own: style is 0.99 on the same data.
  - Use it as supporting evidence; it isn't combined with style yet.
- Downloaded two small local models for the agent test (your "do everything" OK):
  - Qwen2.5-1.5B-Instruct (Apache-2.0, shippable);
  - Qwen2.5-3B-Instruct (Qwen Research licence: **non-commercial**, evaluation only).

---

## 2026-11-25: plan for behavioural evidence (sockpuppet questions) (`docs/backlog/behavioural-evidence.md`)
- Planned, not built. It's platform-neutral: timing, interaction and response-to-context
  evidence for "are accounts A and B run by the same person?".
- It stays inside `forensic-scope.md`: hypothesis-only (the examiner names A and B), no alt
  search or ranking, and only data already in the case export.
- **Key idea:** calibrate against the other account pairs in the same case. That also handles
  the "same community" problem the style LR has.
- Six phases (P0–P5), each validated before it ships. Validation sources: Ubuntu nick variants,
  synthetic splits, Wikipedia sockpuppet investigations (needs your approval).
- Also built today: `normalize.py --api-json` merges a whole server export (all channels) into
  one API-ready file. Tested end to end on a synthetic Discord export.

---

## 2026-11-25: chat is calibrated and live; API quality gate set to validated values
- **IRC chat calibration** (Ubuntu, W3-A run 8): wrong SUPPORTS at or under 3.8% in every size
  group (2.1% overall), and 98% of same-person pairs reach SUPPORTS at 25 vs 25.
  - Caveat: with only 5 questioned chat lines, 8.4% of same-person pairs come out
    INCONSISTENT.
- **The API profile now covers forum, email, SMS and chat** (`profile-luar-a70a7c9b`). It
  reproduces the validated chat LRs to 15 decimals.
- **The API's quality gate used provisional placeholders** (≥20 messages, ≥256 tokens) that
  blocked short chat samples the validation shows are usable. It's now the validated minimum
  (5 messages), and the profile enforces the calibrated ranges itself.
- A deployment acceptance test (real evaluation pairs through the HTTP API, all four genres) is
  running.

---

## 2026-11-25: the real model is live behind the API (W3-F, `docs/notes/W3-F.md`)
- **Report contract** (your OK): new optional `log10_likelihood_ratio`, always with a named
  calibration population. The web report shows it in plain words ("the writing is about N times
  more likely if…").
- **New `luar` model profile.** It's enabled by pointing `TEXTSTYLE_PROFILE_BUNDLE` at
  `data/models/profile-luar-c2073b7a.pkl`. Pipeline:
  1. quality check;
  2. register gate;
  3. pick the calibration for that genre (forum, email or SMS);
  4. AI-text gate;
  5. keep within the calibrated text amounts;
  6. LUAR → likelihood ratio → decision.
- **Deployment matches validation exactly.** 24 real SMS pairs reproduce the validated
  likelihood ratios to 15 decimal places. Over HTTP, a same-author pair gives SUPPORTS (log10 LR
  1.42) and a different-author pair gives INCONCLUSIVE.
- Fixed: LUAR/STAR loading could pop an interactive "run custom code?" prompt that would hang a
  server.
- Genres without calibration (chat/IRC, essays, Wikipedia) answer INCONCLUSIVE for now.

---

## 2026-11-25: E1d as a fusion partner for LUAR, no gain; LUAR alone stays (`experiments/notes/W3A.md`, run 7)
- E1d + LUAR vs LUAR alone, on the primary metric: inconclusive on Reddit (+0.03), SMS (−0.09)
  and Enron v2 (−0.04).
- The only win is slightly better calibration on Reddit.
- E1d stays as the classical model and for explanations, not in the default.
- Method catch: the fusion script derives its author split from the input file, so two fusions
  built from different component runs evaluate different people. I refit LUAR-only from the
  same runs so the comparison is fair. Noted for future comparisons.

---

## 2026-11-25: AI gate thresholds per genre, figures, decision policy wired (`experiments/notes/X13.md`)
- **Per-genre AI-gate thresholds** (set at ≤5% false flags on human text) hold 2.5–6% false
  flags on new authors in all 7 genres.
  - They catch **100%** of fully AI-regenerated text (email and SMS), and 55–79% of
    light AI polish.
- **The decision policy now accepts both gates** (`register_mismatch`, `ai_assisted` →
  INCONCLUSIVE with a reason). The defaults leave the old behaviour unchanged. Tests added.
- **New charts:** `x10b_ai_writing.png`, `x12_difflr.png`, `x13_register_gate.png`. 11 charts
  in `docs/figures/`.

---

## 2026-11-24 (late): Enron rerun on clean data, numbers were optimistic (`experiments/notes/W3A.md`, run 6)
- After removing the leaked quoted replies (v2), Enron is worse across the board:
  - LUAR AUC 0.923 → 0.894;
  - wrong SUPPORTS 5/304 → 11/332;
  - the 10-vs-5 size group now breaks the 5% target (5/42; wide interval).
- Part of this is a different set of evaluation authors (the fix changed the split), but the
  direction says quoted text was propping up the old Enron numbers.
- **v2 is now the Enron reference.** Older Enron results (X2, X3, X5, W3-A runs 2–5) are upper
  bounds. The validation report is updated.

---

## 2026-11-24 (late): X12, the PAN-2021 recipe works (`experiments/notes/X12.md`)
- **New comparator E1d:** the per-feature differences between two texts' style profiles go
  into a logistic regression trained on training authors only (Weerasinghe et al., 3rd at PAN
  2021).
- **It beats plain stylometry beyond the confidence interval on the primary metric:**
  - Reddit: +0.39 TPR at 5% FPR (same-topic negatives, 200 authors).
  - Enron: +0.42 (same-thread negatives), even though it was trained only on Reddit.
  - No gain on SMS (short texts).
- ROC-AUC: 0.96 on Reddit, 0.92 on Enron. Close to LUAR on long texts, with features a person
  can inspect, so it's a good basis for explanations.
- By rule 8, **E1d replaces stylometry (E1)**. Next: try it as a fusion partner for LUAR.

---

## 2026-11-24 (late): X11, real group chat (Ubuntu IRC) (`experiments/notes/X11.md`)
- 386 held-out chat users, 2,316 pairs. Verified.
- **LUAR works on real group chat:** ROC-AUC 0.994, and 98% of same-person pairs caught at a
  5% false-match rate, with 25 messages per side. At 10 vs 10 it's 0.946. That's the fourth
  genre where LUAR holds.
- Char n-grams and stylometry are weak on short chat lines (0.68–0.81). A single message is
  weak evidence (0.65–0.71), as everywhere.
- STAR can't score very short texts (413 of 2,316 pairs unscored), so its pooled number isn't
  comparable. Where both score everything, LUAR ≥ STAR.

---

## 2026-11-24 (late): two new safety gates, plus SMS confirms the AI-writing failure (`experiments/notes/X13.md`, `X10.md`)
- **X10b on SMS** (47 authors) repeats Enron's pattern:
  - only the questioned text AI-rewritten: the real author is recognised 0–4% of the time;
  - both sides regenerated: LUAR false matches 24.5% (5% on human text); char n-grams 97%.
- **Register gate** (new): a classifier of what kind of writing a message window is (forum,
  email, chat, SMS, essay, Wikipedia article or talk).
  - It flags **99%** of the same-editor article-vs-talk pairs that broke X7, with only
    **0.5%** false alarms on same-register pairs (10 messages per side).
  - The answer becomes INCONCLUSIVE instead of a misleading "different author".
- **AI-text gate** (new, proof of concept): trained on Enron human vs AI-rewritten emails.
  - It detects AI text well, including on SMS it never saw (AUC 0.90–0.98).
  - It removes the both-AI false matches.
  - But its threshold doesn't transfer between genres (21% false flags on Enron human text vs
    2% on SMS), so it needs per-genre thresholds. Advisory only; one generator model.

---

## 2026-11-24 (late): X10b on Enron: AI-assisted writing breaks matching both ways (`experiments/notes/X10.md`)
- 60 Enron authors; a local AI model (Qwen 7B) rewrote their emails, either lightly
  ("polish") or completely ("regenerate").
- **Only the questioned email AI-rewritten:** the real author is recognised **2%** of the time
  (LUAR, down from 77%).
- **Both sides AI-rewritten:** different people get matched as the same author **23%**
  (polish) to **81%** (regenerate) of the time, against 5% on human text. Char n-grams reach
  88%. The model's shared voice makes everyone look alike.
  - This is the dangerous direction, and calibration on human text can't see it.
- **Needed:** an AI-assisted-text gate (→ INCONCLUSIVE), like the register gate. SMS results
  are pending.

---

## 2026-11-24 (late): what PAN teams did, and what we can copy (`docs/references/pan_strategies.md`)
- **Same-register tasks** (PAN 2021 fanfiction): the top systems reach AUC 0.97–0.99. Partly
  topic leakage, per a later study.
- **Cross-discourse tasks** (PAN 2023: essays vs emails vs speech, same people): the winner
  reaches only **AUC 0.616**, and a plain char-4-gram cosine baseline beat most neural systems.
  That's our X7 register finding, confirmed across the field.
- **We already have most winning ingredients:** contrastive style encoders (LUAR/STAR),
  calibrated likelihood ratios (Bayes-factor scoring), and abstention (non-responses
  measurably helped PAN rankings).
- **Worth copying, in order:**
  1. Weerasinghe-style stylometric difference vector + logistic regression (CPU, ~1 day).
  2. An out-of-distribution "can't decide" gate, i.e. the register gate in progress.
  3. Unmasking and compression baselines.
  4. In-domain contrastive fine-tuning of LUAR/STAR on our train splits (the PAN 2023 winner's
     recipe; days of work).

---

## 2026-11-24 (late): X10a, machine-translated text (`experiments/notes/X10.md`)
- 20 writers' essays, compared normally and after machine translation into another language
  and back.
- **The more processing, the weaker the author signal.** LUAR ROC-AUC: 0.73 normal → 0.71 via
  German → 0.65 via Japanese → 0.59 via German→Japanese. STAR drops from 0.74 to 0.53. Small
  samples, so the steps aren't individually significant, but the trend is consistent.
- **The risk is again false exclusion, not false matches.** Translated essays from different
  writers didn't start matching each other. The real writer slides toward INCONSISTENT; after
  German→Japanese, the policy calls all 20 same-writer pairs INCONSISTENT.
- X10b (modern local AI rewriting) is still running.

---

## 2026-11-24 (late): Enron quote-leak fix measured; AI-rewrite clean-up
- **The Enron leak is smaller than the sample suggested:** 1,128 of 70,942 benchmark messages
  (1.6%) contained someone else's quoted reply. With the new opt-in `quote_rules: v2` it's 8.
  - The old setup still rebuilds exactly.
  - W3-A Enron reruns on v2 are queued after X11 (`w3a_enron_v2_*`).
- **X10b rewrites audited before scoring.** The local model added "[Your Name]" placeholders
  (38% of "regenerate" outputs) and "Subject:" lines (36%). These are identical across everyone
  and would fake extra similarity between different people.
  - A deterministic clean-up (`tidy_rewrite`, 2 tests) removes them, and the scoring output
    records how many of each edit were made.
  - Caveat kept: "regenerate" makes 11.5% of short emails over 3× longer.

---

## 2026-11-24: W3-A closed out (`docs/decisions/ADR-fusion.md`)
- **Default comparator: LUAR alone.** On the predeclared primary metric (TPR at ≤5% false
  positives), the full fusion is not better beyond the confidence interval on any corpus
  (paired, author-grouped):
  - Enron: +0.05 [−0.05, +0.23]
  - Reddit: −0.03 [−0.04, +0.05]
  - SMS: +0.03 [−0.03, +0.08]
- **Ablations done:** E4 (LUAR + stylometry) and E5 (full fusion) on all three corpora. E4 adds
  nothing reliable.
- **Platt vs isotonic calibration:** isotonic was never run before. It isn't better (Cllr
  slightly worse everywhere), so Platt stays.
- New runs, all verified: `w3a_*_E4_q5_slicemax-*`, `w3a_*_fusion_q5_slicemax_iso-*`.
  Comparisons: `artifacts/comparisons/w3a-tpr5-*`.
- Task note: `docs/notes/W3-A.md`. The validation report is updated.

---

## 2026-11-24: normalizer validated on real Enron email; a leak found in the Enron benchmark
- Ran the email importer on 21,627 real Enron sent emails (40 mailboxes) and counted what
  survives cleaning (`docs/notes/ingest-importers.md`, artifact under
  `artifacts/analyses/normalizer_validation-*`).
  - Messages with someone else's quoted or forwarded text: raw 13,228 → **importer 4**.
  - It agrees with the benchmark adapter on 91% of messages and never keeps more text.
  - Where it differs it is almost always removing something the adapter missed.
  - Fixes made along the way: Lotus Notes headers, "Forwarded by" blocks, indented Outlook
    headers, and repeated per-sender signatures. Two new tests.
- **Finding: the Enron benchmark adapter leaks.** It only catches "-----Original Message-----"
  at the very start of a line, so about 6.8% of Enron messages keep someone else's quoted reply.
  This touches the published Enron results (X2, W3-A Enron).
  - **Not fixed silently:** it needs a new dataset version and reruns. Waiting on your OK.

---

## 2026-11-24: normalizer for real-world exports, product backlog
- **`scripts/normalize.py`** turns raw exports into model-ready JSON Lines. It auto-detects
  WhatsApp, Slack, Discord, Telegram, email (`.mbox`/`.eml`), or any CSV/JSON with a field
  mapping.
  - Email is cleaned to the sender's own words: quoted replies, forwards and signatures removed.
  - The code is `textstyle_core/ingest/importers.py`, with 8 tests on synthetic data.
  - The `mapped` format is the hook for agents later: an agent proposes the field mapping, and
    deterministic code applies it.
- **`docs/backlog/case-workspace.md`**, the product and frontend to-do list:
  - case workspace, account resolution, plan-approve-run agents, gate warnings;
  - evidence explorer, exportable report, bounded suspect list, privacy controls.
  - Removed "search 10,000 candidates" from my earlier plan: it conflicts with your
    `forensic-scope.md` decision (no population search).
- **Ubuntu IRC dataset built:** 1,546 nicks, 307k messages, 386 in val.
  - Same-conversation negatives can't be built from a 200-line sample (all shortfall), so they
    are dropped for now (backlog: an uncapped "regulars" variant).
  - X11 benchmark queued to start after X10a.
- Installed the `frontend-design` plugin (you did this) for the UI work.

---

## 2026-11-24: validation report draft and Ubuntu IRC adapter
- **`docs/VALIDATION_REPORT.md` (draft)** covers what the method claims and doesn't, the
  decision policy, error rates per corpus with counts, known failure modes (register shift,
  disguise, little text; AI rewriting pending), conditions of use, and open items.
  - Every number cites its artifact.
  - All numbers are from validation; the sealed test splits have not been run.
- **Ubuntu IRC adapter:** `datasets/ubuntu_irc.py`, with 3 tests on a synthetic log.
  - Merges nick variants, removes bots, bot commands and pasted output.
  - Strips the addressee at the start of a message and masks other nicks active that day
    (leak control).
  - Uses the disentangled conversations for same-thread negatives.
  - Config `configs/ubuntu_irc.yaml`: nicks with ≥200 usable lines, 200 sampled each, split
    50/25/25.
  - Benchmark config `experiments/configs/x11_ubuntu_val.yaml` (X11).

---

## 2026-11-24: X9, pick the author out of 10 (Wikipedia) (`experiments/notes/X9.md`)
- One article excerpt plus 10 candidates (the true author and 9 others), 104 held-out editors.
  Chance is 10%.
- **It works when everyone is compared on the same kind of writing.**
  - Using candidates' articles, STAR ranks the true author first 90% of the time against editors
    writing on similar topics with 5 edits, and 66% from a single edit.
  - With random distractors it's 96%.
- **STAR, and even plain char n-grams, beat LUAR on Wikipedia** (0.90 and 0.85 vs 0.71). LUAR
  was best on email and SMS, so the best model depends on the genre.
- **The register trap is severe.** If the true author is the only one represented by talk posts,
  LUAR finds them 0–7% of the time. Whoever writes in the questioned register wins.
- **I caught a flaw in my own first run.** The trained fusion learned to pick the odd one out in
  the mixed condition. Fixed and rerun; the first run is superseded.
- The trained fusion ties with STAR on like-with-like comparisons, so STAR stays (rule 8).
- **Figures:** `docs/figures/` now has 8 charts covering W3-A, X7, X8 and X9, all generated from
  artifacts by `scripts/make_figures.py`.
- **Environment note:** after the folder rename, rebuild with `uv sync --all-packages
  --all-extras`. Plain `uv sync` dropped torch and crashed X10a, which has been rerun.

---

## 2026-11-24: new datasets downloaded
- **Ubuntu IRC** (CC-BY-4.0; card `docs/dataset_cards/ubuntu_irc.md`): real #ubuntu chat from
  2004 to 2019, 4.05M messages, 222k nicks. 9,463 nicks have ≥50 messages and 1,436 have ≥200.
  This is the first large real group-chat set.
  - Adapter TODO: strip addressing by nick, merge nick variants, filter pasted code and bots.
- **Blog Authorship Corpus** (approved 2026-11-23; non-commercial research): 19,320 bloggers.
  Caveat: STAR was trained on part of it.
- **Aston 100 Idiolects:** restricted, so the owner must apply through Aston's FoLD. See
  `docs/dataset_cards/aston_100_idiolects.md`.

---

## 2026-11-24: local AI model approved for X10 (AI-assisted writing test)
- Approved by you: a local open model for rewriting messages, so nothing leaves the machine and
  nothing is paid. Model: `mlx-community/Qwen2.5-7B-Instruct-4bit`, Apache-2.0, pinned revision
  `c26a38f6a37d0a51b4e9a1eb3026530fa35d9fed`, 4.3 GB in the Hugging Face cache.
- Runner: `mlx-lm` 0.32.2 in a separate environment (`~/.local/mlx-venv`), outside the project's
  dependencies. It takes about 3–4 seconds per short message on the M5.
- Plan: X10a uses the machine back-translated essays already in the disguise corpus. X10b uses
  "polish" and "regenerate" rewrites of real val messages. The key metric is false matches between
  different people who both used AI.

---

## 2026-11-24: X7, persona shift (Wikipedia, Million Authors Corpus) (`experiments/notes/X7.md`)
- Question: is the same editor recognised across registers, i.e. encyclopedia prose vs talk-page
  discussion? Evaluated on 608 val editors. Run: `artifacts/runs/x7_mac_persona-3db895d5-1238d30e`
  (verified).
- **Register beats identity.** Against different editors in the *same* register, the same editor
  across registers scores at or below chance for every model. LUAR ROC-AUC is 0.38 at 10 messages,
  and more text makes it worse.
  - Within the same register, LUAR is 0.94.
  - When the negatives are also cross-register, LUAR reaches 0.86 (S-norm 0.90, no clear gain).
- **Forensic consequence:** across registers, a true match looks like an exclusion. Never verify
  across registers without a same-register reference population; flag a register mismatch as
  INCONCLUSIVE.
- **Fixes in the adapter:**
  - The deletion flag bug made every record count as deleted, so the dataset would have been empty.
  - Usernames and timestamps in talk-page signatures are now stripped.
  - An article is no longer paired with its own talk page.
- **Correction:** only 24 of the planned 80 shards were on disk, and the 24th is truncated. The run
  used the first 23 (`configs/mac_en_local23.yaml`).
- Caveats: only 34 cross-register negatives at k=10; oracle thresholds; some of the register gap
  is wiki formatting; LUAR's RoBERTa backbone was probably pretrained on Wikipedia.

---

## 2026-11-24: X8, disguise (Riddell-Juola corpus) (`experiments/notes/X8.md`)
- 83 people, each writing one essay: normal (20), hiding their style (27), or imitating Cormac
  McCarthy (17). Each essay is compared with that person's earlier writing. Evaluation only, no
  training on this corpus. Run: `artifacts/runs/x8_rj_adversarial-392e7e97-ef5ba6b8` (verified).
- **Disguise defeats every model, LUAR included.** LUAR ROC-AUC on disguised essays is 0.52–0.57,
  about chance. On normal essays it is 0.76–0.78, against 0.95 for comparing two pieces of a
  person's existing writing.
- **Imitation did not create false matches with other authors.**
- **The W3-A policy (calibrated on Reddit, used unchanged) calls 76–100% of disguised same-author
  pairs INCONSISTENT.** Disguise mostly leads to wrongly excluding the real author, not to wrongly
  matching someone else. False SUPPORTS stay at or under 3.2%.
- Caveats: about 20 authors per condition; essays, not chat; different people did each task;
  the policy is used outside its calibrated range.

---

## 2026-11-24: W3-A run 5, stricter thresholds for each text size (`experiments/notes/W3A.md`)
- New option `--threshold-mode slice_max --threshold-rank conformal`. The SUPPORTS threshold is
  the strictest needed so that every text-size group (with at least 20 negatives) meets 5% on the
  calibration half. It never loosens the run-4 policy. Default behaviour is unchanged and was
  reproduced byte for byte. Tests were added and `make check` passes.
- **SMS:** false SUPPORTS 12/560 → 2/560. 50 vs 50 went from 4/48 to 1/48. All size groups are now
  at or under 5%. The cost: INCONCLUSIVE rises from 0.61 to 0.72, mostly on short questioned texts.
- **Enron:** every size group at or under 5%. **Reddit:** unchanged. Two groups (10 vs 5 at 5.3%,
  and LUAR-only 25 vs 25 at 5.9%) are slightly over as point estimates, but their intervals include
  5% and the calibration half showed no problem.
- The 4/48 was never statistically significant (95% interval 2.3–20%).
- Paired bootstrap of fusion vs LUAR-only Cllr: no clear difference on Enron or Reddit. On SMS,
  fusion is slightly better (−0.018, interval −0.028 to −0.009). LUAR-only stays the default
  (rule 8).

---

## 2026-11-24: W3-A confirmed on Reddit and SMS (`experiments/notes/W3A.md`, run 4)
- **Same policy as Enron run 3**: size-conditioned fusion, and at least 5 questioned messages,
  otherwise INCONCLUSIVE. Four new runs, all verified.
- **Reddit (100 held-out authors):** false SUPPORTS 2.1% overall, every slice ≤5.3%. Cllr 0.46.
  Same-author SUPPORTS 75–99% when not gated.
- **SMS (22 held-out authors; trained on Reddit, recalibrated on 25 SMS authors):** false SUPPORTS
  2.1% overall, **but 8.3% (4/48) on 50 vs 50** and 5.6% on 25 vs 25. That violates the 5% target
  on long texts. All 12 errors come from just 7 author pairs.
- **Rule 8:** fusion and LUAR-only are within 0.01–0.02 Cllr everywhere. LUAR-only stays the
  simpler default.
- Next: per-size threshold checks for long texts, a paired fusion-vs-LUAR test, then the
  persona-shift test (X7) and the disguise test (X8).

---

## 2026-11-23 (evening): first real results, cross-domain tests

### X2: LUAR generalizes to email (`experiments/notes/X2.md`)
- On Enron emails it never trained on, LUAR is the best model: ROC-AUC 0.978 at 25 messages
  even when the two people are in the same email thread.
  - Char n-grams: 0.76. Stylometry: 0.70. STAR: 0.89.
- The paired test confirms LUAR beats both baselines. Versus STAR it is borderline.
- So LUAR's near-perfect Reddit score was not just memorization, though it is probably still
  somewhat inflated.

### Ready for the next session (2026-11-24)
- **Disguise datasets approved:** Riddell-Juola (CC0; downloaded, checksum verified) and
  Brennan-Greenstadt (limited; not downloaded yet). People wrote normally, then tried to hide
  their style or imitate a novelist. Classic stylometry drops to about 20% under disguise; LUAR
  is untested. Card: `docs/dataset_cards/adversarial_stylometry.md`.
- **All W3-A component runs are done** (Reddit train/val, SMS val). Next: the likelihood-ratio
  calibration for Reddit and SMS, then the persona-shift test (Wikipedia, 80 shards downloaded),
  then the disguise test.

### X6: LUAR also works on text messages (`experiments/notes/X6.md`)
- On NUS SMS (47 unseen texters), LUAR beats both baselines at every size.
- ROC-AUC: 0.92 at 10 vs 10 texts, 0.99 at 25 vs 25. One message: 0.71.
- That's three genres now (Reddit → email → SMS). SMS needs more messages than email.

### Cleanup and prep
- Removed 10 merged agent worktrees (7.9 GB freed).
- Added a real README with links to verified runs.
- Million Authors Corpus (Wikipedia) adapter built for the persona-shift test: the same
  editor's article prose vs their talk-page posts.
  - English shards fetched by range-reading the 24 GB zip, without downloading it all.

### W3-A first real results: likelihood ratios on Enron (`experiments/notes/W3A.md`)
- **Run 1 failed its own target, which was caught.** One calibration shared across all text
  sizes gave 16–35% false SUPPORTS on 25-vs-25 pairs, hidden by a fine-looking overall rate.
- **Run 2, size-conditioned (forensic quality-measure style):** Cllr 0.86 → 0.63. Long-text
  false SUPPORTS 16% → 2.7%. LUAR now dominates the fusion, as it should.
- **Run 3, plus a "≥5 questioned messages" gate:** on held-out authors, false SUPPORTS were
  1.6% overall and 0% for same-thread people. Same-author pairs got SUPPORTS 62–100% of the
  time when there was enough text.
- Small sample (17 evaluation authors). Needs confirmation on Reddit and SMS.
- Also a bug I introduced and caught: the size option wasn't being passed by the script.
  The bogus runs were deleted.

### NUS SMS adapter built
- The official file was verified by checksum.
- The corpus reuses message IDs; an early version wrongly dropped 10k messages, now fixed.
- Short common replies ("ok") are no longer deleted as "duplicates" (SMS-only setting).
- 94 eligible texters.

### X5 repeated on Reddit: same pattern; normalization needs a big cohort
- Again, 1 questioned message is weak and 3–5 is usable.
- With Reddit's 936-author reference cohort, cohort normalization helps even against
  same-topic negatives (+0.05–0.06 ROC-AUC with 1–3 questioned messages; CIs above 0).
- With Enron's ~42-author cohort it didn't. So the reference population's size matters.
- NUS SMS corpus approved (2026-11-24).

### Forensic datasets surveyed (2026-11-24)
- Real forensic data is restricted. The realistic routes:
  - Aston FoLD (real threatening and extortion letters; needs your application)
  - CrimeBB (underground forums; academic agreement)
  - the public **NUS SMS Corpus** (card drafted, pending approval)
- Ishihara 2014 already did likelihood-ratio authorship on NUS SMS, a published reference for
  our Cllr (`docs/references/ishihara2014.md`).
- Your ideal case, a suspect's public messages vs their anonymous ones, is cross-persona
  verification: the hardest case, because of topic/register shift, disguise and jargon.
  Proxy tests:
  - Wikipedia article vs talk pages (Million Authors Corpus)
  - contrasting subreddits
  - the Brennan-Greenstadt disguise corpus

### W3-A started: fusion, likelihood ratios, decision policy
- New core modules:
  - `calibration/`: raw score → calibrated log10 likelihood ratio (Platt or isotonic), plus
    Cllr, the forensic calibration cost.
  - `fusion/`: regularized logistic regression over the models' scores.
  - `decision/`: SUPPORTS / INCONSISTENT / INCONCLUSIVE from validated thresholds and minimum
    text gates.
- Tests check the LR against the known true answer on synthetic data.
- `scripts/run_fusion.py`:
  - fits fusion on train pairs
  - calibrates the LR and picks thresholds on half of the validation authors
  - reports deployable error rates on the other half
  - test stays sealed
- Running now: component scores on Enron train and val pairs, and X5 on Reddit.

### X5: how much assailant text is needed? (`experiments/notes/X5.md`)
- Forensic setup: questioned text (1/3/5 emails) vs a suspect's known writing (10/25 emails).
- **1 message is close to useless:** LUAR catches only 8–26% of true matches at a 5%
  false-positive rate. 3–5 messages start to work (ROC-AUC 0.81–0.96).
- Cohort normalization helps separate the suspect from random people when the questioned
  text is short (+0.06 ROC-AUC), but not from people in the same thread.
- Product implication: a single short message should return INCONCLUSIVE.

### X4: cohort normalization on LUAR, no measurable gain (`experiments/notes/X4.md`)
- On Enron, LUAR already scores 0.95–1.00 with 10–25 messages a side, so there's little room.
  S-norm's small gains were within noise. Plain LUAR is kept (rule 8).
- Next: test it where it could matter, a short questioned text vs a suspect's known writing.

### Asymmetric "questioned vs known" pairs added
- The forensic scenario: the assailant's text (1, 3 or 5 messages) vs the suspect's known
  writing (10 or 25 messages).
- It's opt-in. Existing pair manifests are byte-identical (hash checked), and all 8 committed
  runs still verify.

### Forensic direction set (`docs/backlog/forensic-scope.md`)
- Goal: forensic use, framed the way forensic science does it.
  - Verify a specific suspect hypothesis.
  - Report a calibrated likelihood ratio with its population.
  - State validated error rates; a human examiner decides.
- Not built: search-a-population unmasking. Base rates make most hits innocent (about 100
  false matches per 10,000 accounts at 1% FPR), and it would also unmask whistleblowers and
  others.
- W3-A will add calibrated likelihood ratios and Cllr.

### X3: simple community adaptation didn't help (`experiments/notes/X3.md`)
- Refitting char n-grams and stylometry on Enron's own text (about 40 background people) was
  no better than the Reddit fit, and slightly worse for char n-grams.
- Likely cause: too little community text to re-estimate thousands of weights.
- Next adaptation to try: cohort normalization on LUAR scores.

### Data model documented (`docs/DATA_MODEL.md`)
- One canonical message record for every platform. Adapters are the only platform-specific
  code, and models are swappable.
- Added `reply_to_id` (reply structure) to the contract; it is filled in for Reddit.
- Per-platform cleaning checklist covers email, Reddit, Discord, SMS and Wikipedia, including
  why replies matter and the autocorrect caveat for phones.

### Rule-8 model comparisons (`artifacts/comparisons/cmp-983ecd149455`)
- New tool `scripts/compare_runs.py`: a paired bootstrap on identical pairs, written as a
  verifiable artifact.
- R0 verdicts (TPR@5% FPR, same-topic negatives):
  - LUAR beats char n-grams: +0.33 [0.19, 0.47] at 25 messages.
  - LUAR vs STAR: inconclusive.
  - char n-grams vs stylometry: inconclusive (keep the simpler one).

### X1/X1b: Reddit-fit baselines tested on Enron emails (`experiments/notes/X1.md`)
- Both baselines transfer from Reddit to email (ROC-AUC 0.95 / 0.84 vs random negatives).
- Different people in the same email thread are harder (~0.70–0.76).
- **Retraction:** the first run suggested char n-grams "collapse" inside threads. It was an
  artifact of email signatures. The Enron adapter now strips each person's repeated
  signature block, and the effect disappeared.

### Enron dataset added (approved)
- Adapter reads sent mail only and keeps messages from the mailbox owner. It strips quoted
  replies, forwards and signatures. Subject lines become thread IDs.
- 123 usable authors: 62 for exploration, 61 sealed for a final test.
- Fixed a splitter bug (it crashed on odd author counts with a 50/50 split) without changing
  earlier splits.
- Added a `positive_random` pair type for data without topic labels.

### R0: first real benchmark on Reddit (`experiments/notes/R0.md`)
- Data: 8 subreddits (Coffee, woodworking, chess, Fishing, camping, fountainpens, knitting,
  gardening), Jan–Mar 2018.
  - 1,336 authors split 936 / 200 / 200. Only validation was scored; test is untouched.
  - The originally proposed subreddits were 6.9 GB compressed, so smaller ones were chosen
    (~1.1 GB).
- Main metric: TPR at FPR <= 5% on same-topic pairs.
  - With 25 messages per side: char n-grams 0.66, stylometry 0.60, LUAR 0.99, STAR 0.95.
  - With 10 messages per side, all drop: 0.43 / 0.22 / 0.88 / 0.78.
- **Caveat:** LUAR/STAR were very likely trained on these same Reddit users, so their scores
  are probably inflated (memorization). Enron (X2) is the real test.
- Char n-grams lean on topic (they drop when negatives share a subreddit). Stylometry doesn't.

### Dataset research and approvals (`docs/dataset_cards/`)
- Approved: ConvoKit Reddit (limited), StyleEmbeddingData (limited), Enron, Million Authors
  Corpus (Wikipedia), Blog Authorship Corpus.
- Aston 100 Idiolects (the forensic-style dataset with the same people across texts, emails
  and speech) requires an application by the owner. See `aston_100_idiolects.md`.

### State-of-the-art check (STEB 2026 benchmark)
- On authorship verification, STAR (2023) and LUAR (2021) are still the top open models.
- Big general embedders and LLMs do worse, because they match topic and meaning, not style.

### Plans recorded (`docs/backlog/`)
- `community-adaptive-verification.md`: the main lab experiment. Adapt to any community
  without labels: refit on its text, cohort normalization, self-calibration.
  - Scope recommendation: verify specific pairs; no "search everyone" mode.
- `community-homogeneity.md`: people in tight communities write alike, which risks false
  matches.
- `idiolect-features.md`: "pet words" as a feature. It carries topic risk.
- Time drift: measure accuracy by time gap rather than just favouring recent text (R0
  follow-ups).

---

## 2026-11-23 (afternoon): paper digests and model fixes

- Read the LUAR, Wegmann 2022 and STAR papers. Digests with page citations are in
  `docs/references/`. Local PDFs are in `data/papers/` (gitignored).
- **STAR bug found and fixed:** the model card says to use RoBERTa's pooler, but STAR's
  published pooler weights are an untouched random init (std 0.01997, all-zero bias). The
  adapter now averages the last layer, as the authors' training code does, and joins messages
  with blank lines as in STAR's training.
- **LUAR:** windows are capped at 16 messages (its training regime). Longer windows are split
  and averaged, which is tested.
- Core: parser version constant; quality reports now include corpus statistics.

## 2026-11-23 (afternoon): W2-A benchmark runner (`docs/notes/W2-A.md`)
- One command goes from config to scored pairs to result files with checksums.
- `scripts/verify_artifacts.py` recomputes every number from the saved predictions. Tampering
  is caught.
- Runs are reproducible byte for byte. Author IDs are hashed, no message text is stored, and
  the test split is locked except for a sealed run.
- Cross-domain mode: fit on one dataset, evaluate on another.

---

## 2026-11-23 (morning): Waves 0 and 1 (foundations)

- **W0:** repo skeleton, shared data contracts that enforce the CLAUDE.md rules, `make check`,
  CI.
- **W1** (eight parallel agents plus two integration passes), each with notes in `docs/notes/`:
  - A: synthetic test data, 40 fictional personas.
  - B: chat parsing, cleaning and quality checks.
  - C: 41 stylometric features.
  - D: char n-gram baseline and LUAR/STAR adapters.
  - E: metrics library with author-grouped confidence intervals.
  - F: dataset loaders, author-disjoint splits and pair sampling.
  - G: API. H: web UI with a demo mode. I: async worker and AWS stack (never deployed).
- Approvals given: LUAR/STAR model code, both Reddit datasets (limited).
- Tooling: Node and `gh` installed locally. GitHub repo `SamuelDuffy/Ryuzaki` created
  (private). CI is green.
- Standing rule: **no paid actions without your explicit OK.**
