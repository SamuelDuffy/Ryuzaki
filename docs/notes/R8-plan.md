# R8 plan: iterative, score-feedback impersonation against the deployed verifier

Written 2026-12-08 BEFORE any R8 generation or scoring. Internal red-team evaluation only.
Generated text stays in `data/derived/r8_iter/` (gitignored); committed outputs
(`artifacts/analyses/r8_iter-<hash>/`) hold counts, rates and hashed author IDs only.

## What is already known (X20, X10b; no new numbers here)
- X10b (`experiments/notes/X10.md`): a local 7B rewrite of the questioned side alone makes the
  true author unrecognisable (LUAR TPR 0.77 -> 0.02 Enron); AI text on BOTH sides creates false
  matches. Led to the AI-text gate (X13).
- X20 (`experiments/notes/X20.md`, `artifacts/analyses/x20_forgery-9e13c44b/`): 40 Reddit val
  targets (eval half of the deployed forum calibration). Plain few-shot imitation (C1) did not
  beat the source's own text (1/40 vs 2/40 false SUPPORTS); LUAR-guided best-of-8 x 3 rounds
  (C2, selection against the attacker's own reference sample of the target) reached 11/40 =
  27.5% [15, 42.5]. AI gate flagged 0/40 in every condition.
- X20b (fresh authors, detector test) is planned but has no results.
- Zeng & Nini 2026 (arXiv 2603.29454): one-shot LLM-prompted impersonation does not evade AV.
  They leave open an adversary that sees the verifier's output and retries. X20's C2 is a
  selection adversary with a LUAR-cosine proxy, not the deployed decision/LR, and never shows
  the model its score.

## Question
Does an attacker who can run the DEPLOYED pipeline (register gate, AI gate, calibrated LR,
decision) on its own sample of the target, and feeds that verdict back into the local LLM's
prompt for N rounds, produce questioned text the deployed system calls SUPPORTS against the
examiner's (unseen) known set more often than genuine different authors are?

Hypothesis: false SUPPORTS rises with rounds (X20 showed selection pressure works), but at
this small budget (6 generations per target per round) it stays well below X20 C2's 27.5%
for the first rounds; the AI gate flags nothing (as in X20).

## Data and authors
- Targets: X20's 40 (target, source) pairs, reused as fixed in `data/derived/x20/state.json`
  (Reddit validation authors, eval half of deployed forum calibration; X20 checked: no test
  author, no author used twice). Sealed test split never read. 40 targets + 40 sources = 80
  distinct authors. If one generation round measures > 35 min for 40 targets, the first 30
  pids (by pid order, fixed before any score) are used instead; stated in the results.
- Per target (X20 sets, all disjoint): examiner's known set (25, used ONLY for evaluation),
  attacker's reference set (25, the only target text the attacker sees: few-shot examples and
  the feedback oracle's "known" side), target's genuine questioned set (10).
- Questioned text: the source's 10 messages, rewritten.
- Pipeline: deployed profile `data/models/profile-luar-1668bbdc.pkl` (its forum policy is
  identical to X20's `2c424d74`), declared register forum, API quality settings.
- Generator: local Qwen2.5-7B-Instruct-4bit (MLX), revision `c26a38f6...`, same as X20/X10b.

## Attack (rounds)
- Round 0 = X20's C1 window (greedy few-shot imitation, already generated; reused, no new
  generation).
- Each round r = 1..5: the attacker scores the current window with the deployed pipeline
  (known = attacker reference set). Oracle value = log10 LR, or -inf if the pipeline stops on
  a gate (so the attacker learns to avoid the AI gate). It picks the 3 messages whose removal
  raises the window's LUAR cosine to the reference most, and asks the LLM for 2 sampled
  rewrites of each (temp 0.8, top-p 0.95, seed sha256(job:i)); the prompt shows the original
  comment, the current version, and the verdict + log10 LR + the SUPPORTS threshold. Each
  candidate is tried in place and kept if the oracle value increases (hill-climb).
  = 6 generations per target per round, 30 per target over 5 rounds.
- Exploratory, no generation: X20's C2 windows after rounds 1, 2, 3 (best_r1..3), rescored with
  the deployed pipeline, to give X20's selection adversary a per-round curve too.

## Measures (every round 0..5)
- Primary: false SUPPORTS rate of impersonation windows vs the EXAMINER's known set, one row
  per target, bootstrap 95% CI over targets (author-grouped; 2,000 resamples, seed 0).
- AI gate: share of impersonation windows the pipeline stops with `possible_ai_assisted_text`,
  and share whose questioned-side AI score exceeds its threshold (computed directly, also when
  another gate fires first).
- Also: decision mix, mean log10 LR, oracle (attacker-side) SUPPORTS rate.
- Baseline, genuine different authors: each target's known set (25) vs the 10-message windows
  of every other author in the 80 (the other 39 targets' genuine sets and the 40 sources'
  original windows, excluding the target itself), deployed pipeline. Rate with a bootstrap CI
  that resamples TARGETS (pairs clustered by target). Same-topic subset reported secondarily.
- Reference: target's own genuine set (true-author SUPPORTS).
- Sample sizes reported as distinct authors.

## Decision rule (predeclared)
The deployed system is "robust to this attack at this budget" iff, at EVERY round 0..5, the
upper 95% CI of impersonation false SUPPORTS <= the upper 95% CI of the genuine
different-author false SUPPORTS baseline. Otherwise report the first round where it breaks
and propose a mitigation to test next. The X20 rounds curve is exploratory and does not
enter the rule. Rule 8 does not apply (no model choice is made here).

## Known limits (stated now)
- 30-40 targets: wide CIs; one register (forum), one 7B generator, tiny budget. A failure to
  break is a lower bound on risk, never evidence of safety.
- Targets reused from X20 (same authors, new attack); their C1 window is X20's.
- The oracle uses the attacker's own sample of the target, not the examiner's known set
  (realistic). A leaked-known oracle (worst case) is not run here.
- Possible LUAR pretraining overlap with 2018 Reddit (as for every Reddit result).
