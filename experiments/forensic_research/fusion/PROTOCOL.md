# Paired evidence-channel evaluation

Use the same eligible pairs for both models. In a real run, partition connected author, thread, and duplicate families before pairing. Fit learned channel scores out of fold within development, fit fusion on those scores, fit calibrators independently, and assess the final cohort once. Lock one pair manifest, profile hashes, thresholds, availability rules, and uncertainty method in advance. The synthetic inputs are generated base scores, so there are no fitted upstream channel models and no OOF generation step.

Primary contrast is paired candidate minus lexical Cllr, with bootstrap resampling of intact author components. Match decision coverage using cutoffs fitted on independent calibration, then report both erroneous decision directions and achieved coverage on final pairs. Veto a promotion on missingness or shortcut controls, error inflation, or failed precision criteria. Fit one fusion and calibrate its single output.

The prior IRC multiview studies are exploratory. Their public/local summary JSON lacks matched per-pair LRs, reliable person-level identity, disjoint source/thread lineage, and a final cohort untouched by earlier exploration. The smoke test adds reproducible mechanics and makes no empirical claim about the corpus.
