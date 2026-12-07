X23 — authorship-model challengers (research only)

Run from the repository root using .venv/bin/python. Production scoring is unchanged.
Raw messages and derived vectors/checkpoints stay under data/derived/x23 (gitignored).
No remote inference, paid compute, new dataset download, or sealed-test scoring.

Candidates and sources
- ModernBERT-large authorship encoder (2026):
  https://arxiv.org/abs/2609.28471
  https://huggingface.co/peterkirby/modernbert-large-pan2020-authorship-verification
  Pinned 171ec8a0285f8ae6b49ccfe1501920315458f3fa.
  This experiment uses 512-token joined collections for a tractable first screen.
  Published PAN results use longer inputs and fanfiction; they are not Ryuzaki results.
- StyleDistance (2025):
  https://aclanthology.org/2025.naacl-long.436/
  https://huggingface.co/StyleDistance/styledistance
  Pinned b7df5f0b0480773c097ba3121d83ca32b71015ca.
  Masked-mean token pooling; individual messages capped at 128 tokens here.
- Multilingual authorship representation (2025):
  https://aclanthology.org/2025.emnlp-main.1766/
  https://huggingface.co/Blablablab/multilingual-style-representation
  Pinned b0147bbf450424fe72c8525fcc02e2e39e3a4024.
  XLM-R-large; masked-mean pooling, individual messages capped at 128 tokens.

Custom architectures
1. HDV: normalized message embeddings, centroid agreement, variance distance,
   uncertainty-scaled centroid difference, second-order polynomial-kernel MMD,
   cross-message similarity quantiles and bidirectional matching coverage.
   Combine these with LUAR and ModernBERT scores using a regularized logistic
   classifier or shallow boosted trees. Probabilities are used only as ranking
   scores; no empirical likelihood-ratio calibration is asserted.
2. Learned set encoder: message MLP 768->256->128, pool mean and standard
   deviation, collection MLP 256->128->128, L2-normalized output. Bidirectional
   contrastive loss, disjoint positive message sets and same-genre negatives.
3. Hierarchical Gaussian/PLDA: separate stable author covariance from within-
   author message noise. Shrink both covariance estimates, retain 64 generalized
   eigenvectors, and calculate a message-count-dependent same-vs-different score.
   Gaussian/independent-message assumptions need checking; this is not calibrated
   forensic evidence. These building blocks are established techniques; this
   experiment claims a project-specific design, not scientific novelty.

Evaluation
Read protocol.json for the exact split, arms, fixed hyperparameters and primary
cells. Only existing validation authors are used. Development/confirmation is a
fixed author hash split, cross-half negative pairs dropped. The pretrained models
are not fine-tuned. Custom heads and covariance estimates use development authors
only; no checkpoint or hyperparameter is selected on confirmation results.

The confirmation subset was newly defined here, but its authors are part of the
project's previously explored validation set. Multiple arms imply selection risk;
nominal paired bootstrap CIs are exploratory. No claim of independent sealed-test
superiority, and no deployment promotion, follows from this screen.
Forum is the actual same-topic evaluation. SMS/IRC lack topic labels and use
length-matched negatives; email uses same-conversation negatives and may have too
few for the metric. Never substitute an easier negative set without labelling it.

Commands
  .venv/bin/python experiments/x23/prepare.py
  .venv/bin/python experiments/x23/check_baseline.py
  .venv/bin/python experiments/x23/encode.py style --genres sms irc email forum
  .venv/bin/python experiments/x23/encode.py modern --genres sms irc email forum
  .venv/bin/python experiments/x23/encode.py multi --genres sms irc email forum
  .venv/bin/python experiments/x23/hierarchy.py --genres sms irc email forum
  .venv/bin/python experiments/x23/plda.py
  .venv/bin/python experiments/x23/analyze.py --genres sms irc email forum --hierarchy --plda --name x23_architecture_ablation
  .venv/bin/python experiments/x23/analyze.py --genres sms irc email forum --modern --hierarchy --multilingual --plda --name x23_full
  .venv/bin/python experiments/x23/verify.py artifacts/runs/<x23 run>
  .venv/bin/pytest -q experiments/x23/test_architecture.py

Additional confirmation
Read additional-confirmation.json for the frozen first-ablation model and two
fixed primary cells. Forum and IRC use original TRAIN authors disjoint from X23's
VAL authors. The populations are already present in existing project corpora.
Keep the exact local checkpoint and pair predictions named in the specification
and report. A regenerated run may receive a different artifact identifier as
code provenance changes.

  .venv/bin/python experiments/x23/prepare_confirmation.py
  .venv/bin/python experiments/x23/check_baseline.py --genres forum_fresh irc_fresh --output data/derived/x23/baseline_confirmation_check.json
  .venv/bin/python experiments/x23/encode.py style --genres forum_fresh irc_fresh --device cpu --batch 32
  .venv/bin/python experiments/x23/confirm.py
  .venv/bin/python experiments/x23/verify.py artifacts/runs/<x23 additional confirmation run>

encode.py defaults to CPU. Use --device mps where GPU access is already available.
Weights must already exist at the pinned local snapshots; no remote code executes.
Embedding outputs checkpoint periodically and can resume. A cache's companion
JSON signals completion. Do not analyze a partially generated cache.

X23 outputs have their own report.json/protocol.json/predictions.parquet layout
and verifier; they are exploratory comparison artifacts, not standard production
benchmark manifests. The verifier recomputes point metrics and checks separation;
it does not independently retrain models or recompute bootstrap intervals.
