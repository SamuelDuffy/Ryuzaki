# TextStyle: project log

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
