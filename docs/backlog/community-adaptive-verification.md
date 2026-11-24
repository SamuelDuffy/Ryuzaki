# Plan: community-adaptive verification (main lab experiment)

Status: PLANNED (requested by the project owner 2026-11-23). Builds on
community-homogeneity.md.

## Goal
One general system that adapts to whatever community it runs in (Reddit, email, Wikipedia,
a forum with its own lingo) **without retraining and without labels**. It is judged by
cross-domain verification performance with and without adaptation.

## Method: base encoders + unsupervised per-community adaptation
1. **Background refit:** refit E0's IDF and E1's feature scaler on the target community's
   unlabelled text, so community-wide lingo stops looking distinctive.
2. **Cohort normalization (S-norm / adaptive S-norm):** normalize score(A, B) by A's and
   B's score distributions against a cohort of other community members.
3. **Self-supervised calibration:** split each account's messages in half to get same-author
   pairs, and treat different accounts as different-author pairs. That yields per-community
   thresholds and calibration with no manual labels. Known bias: sockpuppets and shared
   accounts.
4. Abstain (INCONCLUSIVE) when the community is too small or too homogeneous to estimate
   the cohort or calibration reliably (rule 6).

## Evaluation
- A cross-domain table (Reddit → Enron, MAC/Wikipedia, Blogs) for each base model, ×
  {no adaptation, background refit, + S-norm, + self-calibration}, on identical pairs.
- Primary metric per domain; paired bootstrap against the unadapted model (rule 8).
- Report each domain separately; never pool them into one "general" number.

## Scope (recommended, owner to confirm)
- The product does **verification** of specific hypothesized pairs, not 1-vs-N
  identification across a community. Search-everyone use is what de-anonymizes people
  (whistleblowers, survivors, activists), and forensic practice limits it to authorized
  cases with stated error rates and a human expert deciding.
- The intended use goes in the model card (W4-B).

## Cost
Local CPU (embeddings of the community corpus). No paid services.
