# Ryuzaki: method validation report

Status: **sealed test run 2026-11-26 on frozen profile `profile-luar-4ca64b1d`** (section 0);
**IRC 100-known band sealed-tested 2026-11-29 on `profile-luar-db84891f`** (section 0b). **Technical-email route sealed-tested 2026-12-03 on `profile-luar-1668bbdc`** (section 0c).
Deployed: `profile-luar-1668bbdc` = `profile-luar-2c424d74` (db84891f with the AI-gate
thresholds corrected, W5 notes) plus the technical-email route.
Sections 1–6 still describe validation-split behaviour (DRAFT of 2026-11-24, with the run-5
thresholds since replaced by author-counted ones; see ADR-thresholds-authors). Every figure
cites the artifact it was read from (rule 3). Charts are in `docs/figures/`.

## 0. Sealed test results (final for this profile; `docs/notes/W4-A.md`)
Unseen test authors; predeclared primary metric = TPR at FPR ≤ 5% of the calibrated LR
against the hardest different-author pairs. Author-grouped 95% CIs.

| Genre | Test authors | TPR @ FPR ≤ 5% | ROC-AUC | Highest false-SUPPORTS rate (condition) |
|---|---|---|---|---|
| Forum (Reddit)* | 200 | 0.857 [0.763, 0.929] | 0.985 | 4.3% [1.8, 7.8] (10 known × 5 questioned) |
| Email (Enron) | 41 | 0.793 [0.558, 0.893] | 0.948 | 0% (upper bound 8.6%) |
| IRC (Ubuntu) | 386 | 0.733 [0.667, 0.795] | 0.948 | 2.5% [0.8, 4.7] (25 × 25) |
| SMS (NUS) | 47 | 0.656 [0.482, 0.840] | 0.943 | 1.1% [0, 5.2] (10 × 5) |

\* Possible pretraining overlap (Reddit for LUAR).

- The thresholds are strict where calibration authors are few. True SUPPORTS: email 0–11%,
  SMS 2–52%; the LR is reported in every case.
- False exclusions: IRC 10 × 5 and 10 × 10 at 4.4% [2.3, 6.5].
- Sources: `artifacts/analyses/w4a_apply-*-test-*/report.json` and
  `artifacts/runs/w4a_sealed_*`.

## 0b. IRC with more known text (W5; `docs/notes/W5.md`)
Frozen profile `profile-luar-db84891f`; fresh IRC nicks (110–199 lines) never in any split.
The first sealed pass could not form 100-known same-author pairs (design error, recorded). The
second pass, declared before running, drew them as 100 known + q questioned from disjoint
messages.

| Condition | TPR @ FPR ≤ 5% | True SUPPORTS | False SUPPORTS |
|---|---|---|---|
| 25 known × 10 questioned (default route) | 0.888 | 63.3% | 0.8% |
| 100 × 10 (band) | 0.933 | 92.2% | 3.5% |
| 100 × 25 (band) | — | 99.7% | 2.9% |

- Predeclared primary: 100 × 10 minus 25 × 10 = +0.044, 95% CI [+0.002, +0.096] (joint
  author bootstrap, 1,959 nicks). Adopted.
- The band raises the false-SUPPORTS rate (still ≤ 5%) in exchange for many more true
  SUPPORTS. Cases with 5–9 questioned messages keep the default route (100 × 5 failed the
  validation rule).
- Sources: `artifacts/analyses/w5_compare-irc-test-2a6e5234`,
  `artifacts/analyses/w4a_apply-irc-test-a3a2bbf7`,
  `artifacts/runs/w5_sealed_irc_fresh_asym-7cd49e51-3a6242b5`.

## 0c. Technical email (W6, ASF mailing lists; `docs/notes/W6.md`)
Frozen profile `profile-luar-1668bbdc`; locked ASF test split (290 people, seed-13 split),
scored once. Route serves only cases with ≥ 10 questioned messages (decided 2026-12-02, after
10 × 5 failed on validation; this sealed test is the evidence for that narrower route).

| Condition (negatives) | False SUPPORTS | True SUPPORTS | False INCONSISTENT | TPR @ FPR ≤ 5% |
|---|---|---|---|---|
| 10 × 10 (all) | 2.4% [1.1, 4.0] (41/1,739) | 74.0% (490/662) | 1.2% | 0.841 |
| 10 × 10 (same project) | 3.4% [1.1, 6.8] (20/580) | 74.0% | 1.2% | 0.820 |
| 25 × 25 (all) | 0.4% [0, 1.0] (7/1,729) | 84.5% (404/478) | 0% | 0.992 |
| 25 × 25 (same project) | 0.5% [0, 1.8] (3/572) | 84.5% | 0% | 0.985 |

- Predeclared rule (false SUPPORTS ≤ 5% point estimate in 10 × 10 and 25 × 25, all and
  same-project negatives, ≥ 20 pairs per side): **pass**. Adopted.
- Primary (same-project negatives, author-grouped bootstrap): TPR @ FPR ≤ 5% = 0.903
  [0.852, 0.942], 290 people, 2,292 pairs. Over all 4,608 served pairs: ROC-AUC 0.984,
  Cllr 0.244.
- The 10 × 10 same-project upper CI bound (6.8%) is above 5%; the rule judges point estimates.
- Sources: `artifacts/analyses/w6_sealed_cells-b4fe31ef`,
  `artifacts/analyses/w4a_apply-email_technical-test-ce1d5856`,
  `artifacts/runs/w6_sealed_asf-233bb5e4-6a18eaf7`.

## 1. What the method claims, and what it does not
- **Claim:** given two collections of messages, it reports whether their *writing style* is
  consistent with a common author. The output is a likelihood ratio (LR) and one of three
  conclusions:
  - **SUPPORTS** (same author)
  - **INCONSISTENT** (different author)
  - **INCONCLUSIVE**
- **Not claimed:**
  - Identity. Style consistency is not proof that a named person wrote something.
  - Robustness to deliberate disguise, to a change of register (formal vs casual), or to
    AI-rewritten text. Section 5 shows these are failure modes.
- **Authorship units** are account-level: a Reddit user, an Enron mailbox, an SMS sender
  number, an IRC nick. None of these is a verified person.

## 2. Method
- **Comparators:**
  - E0, character n-gram TF-IDF cosine
  - E1, 41 stylometric features
  - E2, LUAR neural style embedding
  - E3, STAR style embedding (used in X9)
- **Fusion and calibration (W3-A, run 5):**
  - Fusion is logistic regression over E0, E1 and E2 scores plus evidence quantity (log known
    size, log questioned size and their interactions), trained on Reddit train authors.
  - Scores are converted to log10 LRs by Platt calibration on a *calibration half* of validation
    authors in the target community.
- **Decision policy:**
  - Fewer than 5 questioned messages gives **INCONCLUSIVE** (rule 6).
  - Otherwise the LR is compared with two thresholds chosen on the calibration half for at most
    5% false SUPPORTS and 5% false INCONSISTENT.
  - The SUPPORTS threshold is the strictest one needed in any text-size slice with at least 20
    negatives, with a small-sample (conformal) correction (`--threshold-mode slice_max
    --threshold-rank conformal`).
- **Evaluation:** on the *other* half of the validation authors, disjoint from the calibration
  authors. Splits are author-disjoint everywhere (rule 1).
- **Simpler-model rule (rule 8):** on the primary metric (TPR at FPR ≤ 5%), fusion vs
  LUAR-only is inconclusive on all three corpora. Paired author-grouped bootstrap, questioned ≥ 5:
  - Enron: +0.053 [−0.052, +0.228]
  - Reddit: −0.026 [−0.042, +0.046]
  - SMS: +0.035 [−0.030, +0.084]
  - Artifacts: `artifacts/comparisons/w3a-tpr5-*`.
  
  **LUAR-only is therefore the default** (`docs/decisions/ADR-fusion.md`). Platt beat isotonic
  calibration on Cllr in all three corpora.

## 3. Validation populations
| Corpus | Genre | Evaluation authors | Calibration authors | Run (fusion, run 5) |
|---|---|---|---|---|
| Enron (v1: quoted replies leaked; see note) | corporate email | 17 | 24 | `artifacts/runs/w3a_enron_fusion_q5_slicemax-5459f404` |
| **Enron v2 (clean, the reference)** | corporate email | 18 | | `artifacts/runs/w3a_enron_v2_fusion_q5_slicemax-48a19a7a` |
| Reddit | forum comments | 100 | 100 | `artifacts/runs/w3a_reddit_fusion_q5_slicemax-91d68deb` |
| NUS SMS | text messages | 22 | 25 | `artifacts/runs/w3a_nus_fusion_q5_slicemax-cdee406a` |

The SMS fusion was trained on Reddit and only *recalibrated* on SMS (community-adaptive
calibration). Nothing was trained on SMS.

## 4. Performance under ordinary conditions (run 5, evaluation half)
> **Enron correction (run 6):** on clean Enron data (quote rules v2) the fusion gives false
> SUPPORTS 11/332 overall, and the worst slice is 5/42 (10 vs 5), which **violates** the 5%
> target. LUAR ROC-AUC is 0.894 (v1: 0.923). The Enron column below (v1) is an upper bound. See
> `experiments/notes/W3A.md` run 6.

Rows only count pairs with at least 5 questioned messages (gated-in). Shorter questioned texts
are always INCONCLUSIVE.

| | Enron | Reddit | SMS |
|---|---|---|---|
| **False SUPPORTS** (different author reported as same) | 5/152 | 25/606 | 2/322 |
| Worst single text-size slice, false SUPPORTS | 2/39 (10 vs 10) | 8/151 (10 vs 5) | 1/36 (25 vs 25) |
| **Correct SUPPORTS** (same author) | 103/132 | 298/346 | 130/316 |
| Correct INCONSISTENT (different author) | 82/152 | 477/606 | 183/322 |
| False INCONSISTENT (same author reported as different), all pairs | 3/264 | 3/692 | 3/556 |
| INCONCLUSIVE share, all pairs including gated | 0.66 | 0.58 | 0.72 |

Source: `fusion.json` → `evaluation_half` in the runs listed in §3.
- **False SUPPORTS are rare.** Every text-size slice is at or under 5% except Reddit 10 vs 5
  (8/151 = 5.3%), whose 95% interval [2.3%, 10.2%] includes 5%.
- **Same-author recall depends heavily on genre and text amount.** On SMS only 130/316 gated-in
  same-author pairs reach SUPPORTS, because the stricter per-size threshold makes the method
  cautious.
- **Uncertainty is large.** There are 17–100 evaluation authors, and errors cluster in a few
  author pairs: on SMS, run 4's 12 false SUPPORTS came from 7 author pairs. Pair-level
  intervals understate this.

## 5. Known failure modes (stress tests)
| Condition | What happens | Evidence |
|---|---|---|
| **Register shift** (same person, formal vs casual writing) | The same Wikipedia editor's article vs talk-page text scores *below* different editors who write in the same register. LUAR ROC-AUC 0.38 at 10 messages per side, where 0.5 is chance. More text makes it worse. **Risk: false exclusion.** | X7, `artifacts/analyses/x7_persona_shift/` |
| **Register trap in a suspect list** | If the true author is the only candidate represented by a different register, LUAR ranks them first 0–7% of the time out of 10 candidates. | X9, `artifacts/analyses/x9_closed_set-d0470979/` |
| **Deliberate disguise** (obfuscation or imitation) | All comparators fall to about chance: LUAR ROC-AUC 0.56 (obfuscation) and 0.57 (imitation) vs 0.78 for a normal essay. The Reddit-calibrated policy calls 23/27 obfuscated and 16/16 imitation same-author pairs INCONSISTENT. **Risk: false exclusion.** Imitation did *not* create false matches. | X8, `artifacts/runs/x8_rj_adversarial-392e7e97-ef5ba6b8`, `artifacts/analyses/x8_strata-204047cb/` |
| **A newly elicited text** vs pre-existing writing | Even an undisguised new essay drops LUAR from 0.95 (two existing documents) to 0.78. | X8 |
| **Very little questioned text** | One questioned message gives LRs with Cllr above 1 in some corpora (worse than uninformative). It is gated to INCONCLUSIVE. | W3-A runs 1–2 (`experiments/notes/W3A.md`) |
| **Machine translation** (en→de/ja→en) | Steady weakening: LUAR ROC-AUC 0.73 normal → 0.59 after en→de→ja→en. False matches do not rise; same-author pairs slide toward INCONSISTENT. | X10a, `artifacts/runs/x10a_rj_backtranslation-6b66de6b-25405272` |
| **AI-assisted questioned text, human-written history** | The true author is almost never recognised: LUAR TPR at the human-text threshold 0.77 → 0.02 (Enron) and 0.98 → 0.04 (SMS). **Risk: false exclusion.** | X10b, `artifacts/analyses/x10b_enron-840a748d`, `x10b_sms-243005ea` |
| **Same topic, different people** (forum) | Most false SUPPORTS are same-subreddit pairs: 14/188 (7.4%) vs 3/198 (1.5%) for random pairs, concentrated on a few generic-sounding writers. When the two sides share unusually many content words, false SUPPORTS reach 9/63 (14.3%, CI 1.4–33) vs 15/543 (2.8%). The readable habits look alike too, so they don't catch it. **Risk: false inclusion** when the realistic alternatives share the subject. | W3-E `docs/failure_analysis.md`; X18 `artifacts/analyses/x18_topic_warning-forum-*` |
| **Short sample on a different subject** (IRC) | 14 of 27 false INCONSISTENT are at 10 known × 5 questioned; the two samples share few words and the writer's habits really differ. Not time drift. **Risk: false exclusion.** | W3-E `artifacts/analyses/w3e_failures-irc-c241c0b8` |
| **AI-assisted text on BOTH sides** | **Different people match:** LUAR false matches at the human-text threshold rise from 5% to 81% (Enron, regenerate) and 24.5% (SMS); char n-grams reach 88–97%. **Risk: false inclusion**, invisible to a policy calibrated on human text. | X10b (same artifacts) |

**Pattern:** when a person's writing changes (disguise, register, a new context, machine
translation), the method tends to *fail to recognise them* rather than *match someone else*.
INCONSISTENT is therefore weaker evidence than SUPPORTS. **The exception is AI-assisted text on
both sides, which produces false matches.**

**Text quantity (X17):** with 10 questioned messages, more *known* text helps up to about
100–250 messages (IRC AUC 0.970 → 0.985, paired gain +0.014 [+0.006, +0.024]); beyond that
there is no further gain. The deployed profile uses at most 25 known messages for IRC; W5
(`docs/notes/W5.md`) tests a larger cap against a fresh population.

**Mitigations (X13, `experiments/notes/X13.md`; register and AI gates are now in the deployed
policy, see section 0):**
- **Register gate** (→ INCONCLUSIVE): it flags 99.4% of same-editor article-vs-talk pairs with
  0.5% false alarms on same-register pairs (10 messages per side).
- **AI-assisted-text gate** (advisory): it detects one local model's rewrites with AUC
  0.90–1.00, including on an unseen genre, and removes the both-AI false matches. But its
  threshold must be set per genre (21% false flags on Enron human text at τ = 0.5).

## 6. Conditions of use
1. Compare like with like: the same genre and register on both sides. A register or genre
   mismatch should be INCONCLUSIVE. (Recommended rule; not yet automated.)
2. Require at least 5 questioned messages, and prefer 10 or more on SMS-like text.
3. Calibrate on a reference population from the same community and genre as the case material.
   Report that population with every LR (rule 5).
4. Treat INCONSISTENT with caution when disguise or a context change is plausible.
5. Report the error rates above, with their sample sizes, alongside any conclusion.

## 7. Open items before this report can be final
- [x] Run the sealed test splits, once and with frozen settings (2026-11-26, section 0).
- [x] X10: the effect of AI-assisted writing measured (above). [ ] Test other generators, and partial human edits.
- [x] Wire the register and AI-text gates into the decision policy; per-genre AI-gate thresholds.
- [x] Automate the register mismatch check (→ INCONCLUSIVE); the genre is now declared by
  the examiner, with the automatic check reported.
- [ ] Topic-overlap caution in the report (X18 validated for forum; ships with the next profile).
- [ ] Larger known samples (X17 → W5, IRC first; predeclared criteria in `docs/notes/W5.md`).
- [x] Ubuntu IRC calibrated and sealed-tested (386 test nicks).
- [ ] More email and SMS calibration authors; the Aston 100 Idiolects corpus (the owner must
  apply for access).
- [x] Explanations: readable habits confirmed per genre (X16; illustration, not the LR basis).
- [ ] Possible pretraining overlap: Reddit for LUAR, Wikipedia and blogs for RoBERTa-family
  models. A sealed, never-published test set would remove this doubt.
