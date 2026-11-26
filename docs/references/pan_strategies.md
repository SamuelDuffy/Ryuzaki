# What PAN authorship-verification teams did, and what we can replicate (2026-11-24)

Sources were read directly from the official overview papers; numbers are copied from their
tables.
- PAN 2021: Kestemont et al., CEUR Vol-2936 paper 147, Table 1.
- PAN 2023: Stamatatos et al., CEUR Vol-3497 paper 199, Tables 3–6.
- O2D2: Boenninghoff et al., arXiv 2106.15825.
- Brad et al., "Rethinking the Authorship Verification Experimental Setups", arXiv 2112.05125.

## The two very different regimes
| | PAN 2020–21 (fanfiction, cross-topic) | PAN 2022–23 (Aston 100 Idiolects, cross-discourse) |
|---|---|---|
| Task | same register, different fandoms (topics) | same people, different discourse types (essay, email, interview, speech) |
| Best AUROC | 0.987 (boenninghoff21) | **0.616** (Ibrahim et al. 2023) |
| Strong cheap baseline | unmasking 0.83, compression 0.79 | char 4-gram cosine (cngdist) ranked 4th overall, ahead of most neural systems |

- **Lesson 1:** within one register, everything strong does well. Across registers (our X7/X9
  problem) the whole field is near chance. The PAN 2023 organisers: "it is really difficult to
  identify personal stylistic features of authors across different discourse types".
  Written-vs-spoken pairs were hardest.
- **Lesson 2:** PAN 2021's near-perfect scores are partly topic leakage. Brad et al. found a
  BERT baseline matching O2D2, and O2D2 doing "poorly" on their hardest open split. This is the
  same caution we apply with same-topic and same-conversation negatives.

## PAN 2021 top systems (test set, overall = mean of AUC, c@1, F1, F0.5u, Brier)
| rank | team | overall | AUC | approach |
|---|---|---|---|---|
| 1 | boenninghoff21 (O2D2) | 0.9545 | 0.9869 | neural feature extraction + deep metric learning, **deep Bayes-factor scoring**, uncertainty adaptation, an **out-of-distribution detector for non-responses**, majority-vote ensemble |
| 2 | embarcaderoruiz21 | 0.9359 | 0.9697 | text-as-graph, Siamese graph network + stylometric ensemble |
| 3 | weerasinghe21 | 0.9327 | 0.9719 | **stylometric features → absolute difference of the two vectors → logistic regression** (char and POS n-grams, special characters, function words, vocabulary richness, POS chunks, unique spellings) |
| 4 | menta21 | 0.9198 | 0.9635 | char n-gram and punctuation networks, stacked |
| 5 | peng21 | 0.9177 | 0.9172 | BERT on text fragments, concatenated |

Baselines were unmasking 0.7836, naive 0.7600 and compression 0.7581. Non-responses (answering
0.5) clearly helped rankings: "systems … that delivered binary answers without any
non-responses were at a clear disadvantage".

## PAN 2023 (11 teams, 27 runs)
- **Winner: Ibrahim et al.** S-BERT with contrastive learning, data augmentation (pairs built
  from author metadata), and chunking of long texts.
  - Overall 0.623, AUROC 0.616; 13.9% non-responses.
- 2nd: Guo et al., BERT + contrastive learning, overall 0.614.
- Only one team (Petropoulos) used discourse-type-specific models; it was not better.
- **The cngdist baseline** (cosine of the most common character 4-grams, two thresholds, middle
  band = no answer) came 4th of 31 runs (0.595), beating most BERT systems.
- Several teams lost heavily on Brier because they output hard 0/1 answers instead of
  probabilities.

## What we already match
| PAN idea | Our version |
|---|---|
| Deep metric learning on style (O2D2, contrastive BERT) | LUAR and STAR, contrastively trained authorship encoders |
| Bayes-factor scoring and calibration (O2D2) | Platt-calibrated log10 likelihood ratios per community (W3-A) |
| Non-responses: a 0.5 zone and an OOD detector | INCONCLUSIVE band, ≥5-message gate, per-size thresholds; register gate in progress |
| cngdist char-n-gram baseline | E0 char n-gram TF-IDF cosine |
| Chunking long texts | LUAR/STAR windowing and essay chunking (X8) |

## What we can reasonably replicate (ranked by value / cost)
1. **Weerasinghe-style "difference vector + logistic regression"** (CPU, about a day). We use
   stylometry as a single distance (E1). Training a logistic regression on the
   *per-feature absolute differences* (our 41 features plus char n-gram profile differences),
   on train pairs, is the 3rd-placed 2021 recipe. Optional POS features need a tagger, which
   is a new dependency. **Recommended first.**
2. **An O2D2-style out-of-distribution gate for non-responses** (CPU). This is the
   register/genre-mismatch gate already in progress. O2D2 shows non-responses for undecidable
   pairs pay off.
3. **Unmasking and compression baselines** (CPU, hours). These are classic topic-robust
   comparators (Koppel & Schler unmasking; PPM or lzma cross-entropy) and are cheap extra
   fusion inputs or sanity baselines.
4. **In-domain contrastive fine-tuning of LUAR/STAR** (the PAN 2023 winner's recipe). This
   means fine-tuning on our *train* splits (Ubuntu 774 nicks, MAC 1,215 editors, Enron train)
   with positives from same-author, cross-register pairs, the augmentation PAN 2023 used.
   - Feasible on the M5 for a small number of epochs.
   - It is the only route the field found to move cross-discourse AUROC at all, and only to
     about 0.6.
   - Larger effort (days). Must not touch val/test authors.
5. **Not worth replicating:** full O2D2 (a heavy custom training stack on fanfiction) and
   graph-network approaches. Their gains over simpler methods were small or didn't hold up off
   the PAN data.

## Data to make the comparison real
- **PAN 2020/21 fanfiction verification sets** are on Zenodo, possibly by request. Running our
  pipeline offline on the PAN 2021 test set would place us directly against the table above.
- **Aston 100 Idiolects** (PAN 2022/23) is restricted, and the owner must apply
  (`docs/dataset_cards/aston_100_idiolects.md`).
- PAN's metrics (c@1, F0.5u, Brier) reward abstention and calibrated probabilities. That fits
  our INCONCLUSIVE + LR design, so we can report them alongside ours.
