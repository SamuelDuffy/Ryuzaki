# R5 plan: Residualized Similarity (arXiv 2510.05362) on our data

Written before any run.

## Question
Can an interpretable similarity s_I (from the 41-feature registry), plus a residual learned from
LUAR pair features, match LUAR alone on the primary metric? If it can, every score can be reported
as "explained part + unexplained residual".

## The paper's method (read from arxiv.org/html/2510.05362)
- s = the cosine of z-scored Gram2vec vectors, in [-1, 1]. No training.
- The residual target is y - s, with y = +1 for same author and -1 otherwise.
- A neural model (LUAR fine-tuned with LoRA, plus a regression head with tanh output) predicts the
  residual with MSE loss. The final score is s + res_pred.
- IntConf = (1 ± s) / (1 ± s + |res_pred|), where the sign follows the predicted class.
- Their result: on Reddit, AUC 0.80 for the replication vs 0.84 for LUAR alone (slightly worse).

## Our replication (deviations stated)
- Interpretable part (two variants):
  - **I_cos**: the paper's form. Cosine of the registry statistics, z-scored with a train-only
    median and robust scale, with missing values set to 0 and values capped at ±10. No fitting
    beyond the train-only standardisation.
  - **I_lr** (predeclared main variant): logistic regression on the per-statistic standardized
    |diff| (StylometricDistance.contributions; the scaler is fit on train authors). It is trained
    on TRAIN pairs. The score is s_I = tanh(logit/2) = 2p - 1, in [-1, 1]. The logit is linear in
    named features, so each feature's contribution is exact. No character n-grams, because they
    are not lay-interpretable.
- Residual: the target is y - s_I. Inputs are LUAR pair features: [e_a*e_b (512), |e_a-e_b| (512),
  cosine, s_I]. We use frozen cached LUAR embeddings (one window per side, the deployed setting
  window_tokens=1e6). We do not fine-tune LUAR; this is the main deviation from the paper.
  - Model (predeclared): sklearn MLPRegressor (256 hidden units, ReLU, early stopping on an
    internal 10% split of train pairs), with its prediction clipped to [-2, 2].
  - Sensitivity check: Ridge regression on the same inputs.
- No leakage of s_I into the residual target: s_I on train pairs is cross-fitted. Train authors
  are split into 2 halves by hash. I_lr is fit on pairs within one half and scores pairs within
  the other half. Pairs that span the two halves are not used to train the residual. The final
  I_lr used on validation is refit on all train pairs.
- s = s_I + r.

## Data (author-disjoint, existing splits; the sealed test split is never loaded for scoring)
- **Primary:** Reddit, `convokit_subreddit_q.yaml`, pair manifest 728df6a3. This is the same
  population as w3a_reddit_{train,val}.
  - TRAIN pairs: 29,064 from the train split (distinct authors: computed and reported).
  - VAL pairs: 6,192 from the val split, 200 distinct authors.
- **Secondary, if time allows:** ASF (`asf_mailing_lists.yaml`, manifest 6a18eaf7, units).

## Evaluation (val authors only)
- Deployed conditions: the >=5-questioned gate, so we keep symmetric pairs (k = 10 or 25) and
  k vs 5. Positives are evaluated against negative_same_topic.
- Metrics, for s_I alone, LUAR cosine alone and s:
  - TPR at FPR <= 5% (primary);
  - ROC-AUC;
  - TPR at FPR <= 1% (exploratory).
- Uncertainty: author-grouped (vertex) bootstrap, 1000 resamples, seed 0. We use
  textstyle_eval.metrics.paired_bootstrap for (s - LUAR) and (s - s_I).
- Explained share, on val primary pairs:
  - IntConf (the paper's formula);
  - var(s_I)/var(s) and corr(s_I, s)^2;
  - the share of decisions unchanged when the residual is dropped: (a) at s's own val 5%-FPR
    threshold applied to s_I, and (b) at each score's own val 5%-FPR threshold. These thresholds
    are set on val, so they are oracle thresholds, and they are labelled as such.
- Sample sizes are reported as distinct authors and as pairs.

## Decision rule (predeclared)
- **Viable replacement route:** s (I_lr + MLP residual) is viable if the paired CI of
  TPR5(s) - TPR5(LUAR) has a lower bound above -0.05 (a non-inferiority margin of 5 TPR points)
  and the point estimate is >= -0.02. In that case, report results as explained part + residual.
- **Otherwise:** report the size of the gap. Other variants (I_cos, Ridge) are exploratory and
  cannot change the verdict. By rule 8, s does not replace LUAR as the deployed score unless it
  wins beyond the CI. Even when it is "viable", it is an explanation route that is equivalent
  in accuracy, not an upgrade.

## Compute
- OMP/torch threads are set to 2. LUAR vectors are read lazily from data/cache/embeddings.
  Missing vectors are encoded only if needed.
- Outputs go to artifacts/analyses/r5_residualized/ (IDs, hashed authors, scores and metrics;
  no text).
