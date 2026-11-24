# Forensic application: scope, the base-rate problem, likelihood ratios

Status: DIRECTION SET 2026-11-23. The project owner's end goal is forensic use. This file
records what that does and doesn't mean for the design.

## Why "unmasking by search" is not the goal
Suppose an excellent model has TPR 95% at FPR 1%. Search an unknown text against N candidate
accounts:

| candidates searched | expected innocent "matches" at FPR 1% | at FPR 0.1% |
|---|---|---|
| 100 | ~1 | ~0.1 |
| 10,000 | ~100 | ~10 |
| 1,000,000 | ~10,000 | ~1,000 |

With one true author among them, most "hits" are innocent people, however good the model
is. Open-set search therefore produces suspects mostly by chance. The same capability also
de-anonymizes whistleblowers, abuse survivors and dissidents. **TextStyle will not build a
search-a-population-to-name-someone mode.**

## What forensic authorship analysis uses (the target)
1. **A specific hypothesis**, from other evidence: "Is questioned text Q consistent with
   suspect X's known writing K?" That is verification, which is what TextStyle does.
2. **A likelihood ratio (LR), not a verdict:**
   LR = P(score | same author) / P(score | different author, relevant population).
   - It is reported with its calibration population, e.g. "the evidence is ~40× more likely if
     X wrote Q than if another member of [population] did".
   - The population matters: community adaptation (S-norm, per-community calibration) is
     exactly what makes the LR's denominator relevant to the case.
3. **Validated error rates** on data like the case's (domain, length, genre), reported with
   uncertainty, plus the calibration metric Cllr (log-likelihood-ratio cost), standard in
   forensic voice and text comparison.
4. **Abstention** when the evidence is insufficient or out of domain (rule 6).
5. **A trained human examiner** makes the call. The tool is decision support.

## Plan changes
- **W3-A:** besides a calibrated probability, output a **calibrated LR** (logistic-regression
  calibration on validation pairs from a named population). Evaluate it with **Cllr** and
  Tippett plots.
- **Report:** state the LR, its calibration population, data sufficiency and limitations.
  Never say "this person wrote it".
- **Model card (W4-B):** intended use is authorized verification of specific hypotheses.
  Out of scope: open-set identification, mass search, unauthorized de-anonymization.

## How far off is forensic-grade?
- **Verification signal:** promising. LUAR ROC-AUC 0.98 on same-thread negatives on unseen
  email with 25 messages a side (X2).
- **Missing:**
  - calibrated LRs (W3-A)
  - genre-crossing tests, i.e. the same person across texts, email and speech (Aston 100
    Idiolects, needs the owner's application)
  - short-sample performance (casework often has a few messages)
  - robustness to disguise and to AI-assisted writing
  - independent validation
