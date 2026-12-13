# Roadmap: from a working verifier to a forensic instrument

Written 2026-12-08 after a literature search. It sets out the three things that separate a forensic
tool from an ML demo, what Ryuzaki already has for each, and an ordered to-do list. PAN is
deliberately out: no item here depends on a PAN benchmark. Rules in CLAUDE.md apply to every item.
In particular, no metric is written anywhere until a run under `artifacts/runs/` produces it.

Where things stand: LUAR scores, a validation-calibrated log10 likelihood ratio with a named
population (`textstyle_core/calibration`), Cllr and per-condition error rates (`case_validation.py`),
a verbal-strength scale on the report, abstention, an audit trail. The scoring model has no failing
gate. The A8 gate that fails (197/257) is the case-preparation agent's, not the verifier's.

---

## 1. Likelihood ratios that meet forensic reporting practice

The ENFSI evaluative reporting guideline makes the LR, or a verbal scale tied to it, the form of
the conclusion. Ryuzaki already reports one. The gaps are in how defensible its size is.

- [ ] **Bound the LR by the data (ELUB).** Replace the fixed `_EPS_FLOOR` clip with the empirical
      lower and upper bound method from forensic voice comparison. This caps |log10 LR| by what the
      calibration set can support, and the bound goes in the report.
- [ ] **Split Cllr.** Report Cllr_min (discrimination) and Cllr_cal (miscalibration) next to Cllr,
      so a bad Cllr says whether the model or the calibration is at fault.
- [ ] **Tippett plots** per validated condition on the Research page, built from the reference run.
- [ ] **Compare calibration methods** on validation only: the current logistic regression and
      isotonic, versus the normalisation approach of arXiv 2607.09501. That paper finds logistic
      regression calibration best in most conditions, but with poor Cllr at some lengths. Keep the
      simpler one unless the other wins beyond the CI (rule 8).
- [ ] **Relevant population.** Let the examiner choose the calibration population that fits the
      case (platform, community, language) from the validated ones. Refuse an LR when none fits.
      `docs/backlog/community-*.md` already sketches the community-level part.
- [ ] **Check the verbal scale against ENFSI.** The bands in `BenchResult.tsx` /
      `WorkspaceReport.tsx` should be the published scale, with its source named on the report.
- [ ] **LR-level fusion** with the interpretable system from section 3: logistic-regression fusion
      of two calibrated systems, fitted on validation. Prior work fuses stylometric and embedding
      LRs (arXiv 2606.13991, Japanese).

## 2. Validation on conditions like casework

Courts weigh known error rates (Daubert, FRE 702). The question is always "on data like this
case?". `case_validation.py` covers sample-size conditions. The rest of the mismatch space is
open.

- [ ] **Mismatch conditions, each a validated cell:**
      - cross-topic;
      - cross-platform (chat vs email);
      - a time gap between known and questioned;
      - short questioned samples (≤ 5 messages);
      - non-English.

      The report already looks up the cell for each case. Add the axes, and say "not validated"
      when a case falls outside every cell.
- [ ] **False negatives get equal weight.** Report false INCONSISTENT next to false SUPPORTS in
      every cell (arXiv 2412.05398: eliminations need validating too).
- [ ] **AI-assisted writing and impersonation.** Replicate Zeng & Nini 2026 (arXiv 2603.29454) on our
      data: impersonation via LLM prompting did not evade six AV methods. Generate with the local
      model only, from public or synthetic authors. Then test the hard case the paper leaves open:
      iterative prompting with verifier feedback.
- [ ] **Validation dossier per method version.** One document per frozen model, profile and
      calibration: the data, populations, cells, error rates with author-grouped CIs, Cllr, known
      limits. The report links to the dossier of the version that produced it.
- [ ] **Independent check.** Give one or two forensic linguists the dossier and a blind set
      (synthetic or public authors), and record their results as a separate run.

## 3. Explanations an examiner can defend

LUAR itself is not interpretable. Explanations built from its embedding alone are post-hoc and
can't be trusted to be faithful (arXiv 2510.05362 argues exactly this). The literature has
options:

| option | what it gives | faithful to the score? | fit for Ryuzaki |
|---|---|---|---|
| **Residualized Similarity** (arXiv 2510.05362) | Gram2vec interpretable similarity, plus LUAR predicting only the residual. Matches LUAR alone in their tests | Yes, for the interpretable part; the residual is reported as "unexplained" | Best overall fit |
| **Gram2vec** (arXiv 2406.12131, github eric-sclafani/gram2vec) | Named grammatical and lexical features, z-scored against a background | Yes (it is the measurement) | Building block for the row above |
| **LambdaG** (arXiv 2403.08462; `pip install lambdag`, R `idiolect`) | An LR from grammar models, with token-level visualisations; competitive with neural AV | Yes | Second, independent system; strong forensic pedigree. Short-message performance unknown: test it |
| **Message-level leave-one-out on LUAR** (our idea, not from the literature) | Which known and questioned messages pull the score up or down | Yes, for LUAR itself | Cheap; plugs straight into the reader |
| **Latent-space interpretation** (COLING 2025) | Describes LUAR space via clusters of author embeddings | Approximate | Research only |
| **LISA** (arXiv 2305.12696) | LLM-written style attributes | No (the LLM reads the text) | Only with a local model; needs a policy on reading text |
| **Sparse autoencoders on LUAR** | Disentangled latent features | Unknown | No authorship work found; a research bet |

Order:

- [ ] **Message-level contributions:** leave one message out of each side and re-score with LUAR.
      Show the most pulling messages in the reader, highlighted. Text stays on screen only, never
      in logs or artifacts (rule 4). Measure the cost first: one re-score per message.
- [ ] **Feature evidence:** add Gram2vec next to the 41-feature registry. On the report, show "both
      sides differ from the population the same way" for the top features (z-scores against a
      train-only background), each with its counts.
- [ ] **Residualized Similarity:** replicate it on our validation data. If the interpretable part
      plus residual matches LUAR's TPR within the CI, make it the scoring route, so every score
      splits into explained and unexplained parts.
- [ ] **LambdaG as a second system:** run it on our short-message conditions (POSNoise
      preprocessing). Keep it only if it adds beyond the CI when fused (section 1, rule 8).
      Either way, its token-level view is an explanation.
- [ ] **Pet words:** `docs/backlog/idiolect-features.md` (parked). It is the most lay-readable
      explanation, but it has topic leakage and privacy risks. Revisit after the steps above.

---

## Results of the first experiment round (2026-12-09)

Notes: `docs/notes/R1.md` … `R8.md`. Every number below is in the matching `artifacts/analyses/r<N>_*` folder. Validation data only.

| | Experiment | Verdict | Next |
|---|---|---|---|
| R1 | ELUB bounds, Cllr split, Tippett plots | `_EPS_FLOOR` never applies (deployed calibrators are Platt). Deployed LRs are unbounded (down to log10 −11.6). Capping fails the rule; **report the bound next to the LR instead**. Email/SMS SUPPORTS thresholds are above their ELUB ceilings | Owner: verbal scale vs ENFSI; email/SMS thresholds; schema 1.3 |
| R2 | Calibration methods | Keep Platt. S-norm improves forum Cllr beyond the CI (a gain in the score, not the calibration) | Predeclared S-norm experiment on all registers, with ELUB |
| R3 | Message-level leave-one-out | Faithful (deletion gap well above 0 at every k). Latency inconclusive under load. **Many SUPPORTS rest on 1–2 messages** | Rerun on profile 1668bbdc, idle machine; then a contract field and reader highlights |
| R4 | Gram2vec | Not adopted. Side finding: the **registry scored as z-cosine beats E1** beyond the CI on IRC | Use registry z-cos as the interpretable layer |
| R5 | Residualized Similarity | Level with a size-aware LUAR, not an accuracy gain. Interpretable part ≈ ¼–⅓ of each score | Explanation split only; ASF rerun |
| R6 | LambdaG | No fusion (CI includes 0). **Email: LambdaG alone AUC 0.973 vs LUAR 0.958**; the fused TPR point gain is large | Explanation view for email; re-test fusion on a larger email set |
| R7 | Mismatch matrix | 20/77 cells validated. **Gaps over 18 months cause false eliminations.** Enron email, SMS, non-English and cross-platform same-author can't be validated with local data | Report "not validated" wording; language check; gap note |
| R8 | Iterative impersonation | False SUPPORTS 1/40 → 4/40 over 5 rounds; **the AI gate never fires**. The predeclared rule turned out to be uninformative | Paired rule; X20 disagreement detector; limitation line |

## Suggested order
1. Message-level contributions in the reader: visible, cheap, builds on what just shipped.
2. ELUB bounds and the Cllr split: small changes that make the existing LR defensible.
3. Gram2vec features, then Residualized Similarity: the main explainability step.
4. Mismatch validation cells and the dossier: ongoing, and needed before anyone else relies on it.
5. LambdaG and fusion, impersonation tests, independent check.

## Sources
- ENFSI Guideline for Evaluative Reporting (2015): https://enfsi.eu/wp-content/uploads/2016/09/m1_guideline.pdf
- Residualized Similarity for Faithfully Explainable AV: https://arxiv.org/abs/2510.05362
- Gram2Vec: https://arxiv.org/abs/2406.12131
- LambdaG / Grammar as a Behavioral Biometric: https://arxiv.org/abs/2403.08462
- LISA, interpretable style embeddings: https://arxiv.org/abs/2305.12696
- Latent space interpretation for stylistic analysis (COLING 2025): https://aclanthology.org/2025.coling-main.75.pdf
- XAM, interactive explainability for attribution: https://arxiv.org/abs/2512.06924
- Normalisation-based LR estimation for forensic AV: https://arxiv.org/abs/2607.09501
- Fusing stylometric and embedding LRs (Japanese): https://arxiv.org/abs/2606.13991
- Overview of Cllr in forensic science: https://pmc.ncbi.nlm.nih.gov/articles/PMC11031735/
- LLM impersonation does not evade AV: https://arxiv.org/abs/2603.29454
- The neglected error (false negatives): https://arxiv.org/abs/2412.05398
- LLMs and forensic linguistics review: https://arxiv.org/abs/2512.06922

Most of these were read through search summaries, not in full. Read the paper before building on a
claim.
