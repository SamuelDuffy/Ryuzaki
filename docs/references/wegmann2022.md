# Digest: Wegmann et al. 2022 (StyleEmbeddingData)

**Wegmann, Schraagen & Nguyen. "Same Author or Just Same Topic? Towards Content-Independent Style
Representations." RepL4NLP @ ACL 2022, pp. 249–268.** arXiv:2204.04907.
Code and data: https://github.com/nlpsoc/Style-Embeddings. Main text (pp. 1–6 of the arXiv
version) read by the orchestrator on 2026-11-23. The appendices were skimmed only.

## Core argument
- Training on authorship verification (AV) assumes "same author ≈ same style". But authors
  stick to certain topics, so AV-trained representations can **encode topic instead of style**
  (Abstract, §1).
- A good AV score **does not show** a representation captures style. It may be latching onto
  content (§4.1, p.6).

## Method
- **Content control (CC):** the different-author negative (B) is sampled at three levels
  (§3.1, p.3):
  - **same conversation**, the strongest topic control
  - **same domain** (subreddit)
  - **random**
- **CAV setup:** triples (anchor A1, same-author A2, different-author B). A triple splits into
  two AV pairs (§3.1).
- **Models (§3.3):** Sentence-Transformers siamese networks on bert-base (cased and uncased)
  and roberta-base, with contrastive or triplet loss, margin 0.4–0.6, batch size 8, 4 epochs.

## Data (= our `style_embedding_data`, §3.2, Table 1)
- **Source:** **2018 Reddit**, **100 active subreddits**, extracted with ConvoKit. **600
  conversations per subreddit**, each with at least 10 utterances. English-audience subreddits
  only.
- **Removed:** invalid utterances, i.e. whitespace-only, `[removed]` and `[deleted]` variants
  (fn.4).
- **Splits:** authors are divided **70% / 15% / 15% into non-overlapping** train/dev/test sets.
  - Tasks per CC level: 210k train / 45k dev / 45k test CAV tasks (420k / 90k / 90k AV pairs).
  - About 547k unique train utterances.
  - About 195k–270k train authors, depending on the CC level.
- **Utterance-level:** each task compares **single utterances**, not collections. Weighted
  sampling caps any author at 9 appearances as A1.

## Key results (Table 2, roberta-base; AV = AUC)
- **Same-conversation negatives are hardest.** Every model scores lowest on the conversation
  test set, higher on domain, and highest on random (§4.1).
  - Model trained with no CC: AUC .58 (conversation) → .63 (domain) → .79 (random).
  - Model trained with conversation CC: .69 → .70 → .71. More consistent, and it seems to
    encode less content.
  - Untuned roberta-base: .53 / .57 / .61.
- **STEL style probes (§4.2):** fine-tuning slightly **lowered** STEL performance compared with
  plain RoBERTa. Formality and contraction dimensions held up; complexity and number-substitution
  ("nb3r") dimensions dropped. The paper notes that nb3r use clusters by conversation and topic.

## Implications for TextStyle
1. **Add a same-conversation negative slice.** This is the paper's strongest topic control, and
   stronger than our same-subreddit "same_topic" negatives.
   - Our `Message.conversation_id` already supports it.
   - **Action (W2-B):** sample same-conversation different-author negatives and report them as
     their own slice.
   - This also directly serves `docs/backlog/community-homogeneity.md`.
2. **Report every slice separately.** The random → domain → conversation drop (.79 → .58 for an
   uncontrolled model) shows how much easy negatives inflate results. Our predeclared primary
   metric (same-topic negatives) already follows this logic.
3. **Granularity doesn't match our pair sampler.** The dataset is built for single-utterance
   pairs. Our sampler builds 10–100-message collections per side. Many authors have few
   utterances, so collection-level pairs will be scarce. Expect `insufficient` slices, and
   count distinct authors (CLAUDE.md rule 7).
4. **Data overlap.** 2018 Reddit falls inside LUAR's Reddit pretraining (see `luar.md`) and
   overlaps the ConvoKit corpora. The dataset card's rules stand: label the overlap, and
   deduplicate across datasets before combining them.
5. **The idiolect proposal faces the same confound.** Pet words (`docs/backlog/idiolect-features.md`)
   are exactly the kind of content signal this paper warns about. Judge that feature on
   same-conversation negatives.
