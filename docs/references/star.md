# Digest: STAR

**Huertas-Tato, Martín & Camacho. "Understanding writing style in social media with a supervised
contrastively pre-trained transformer." arXiv:2310.11081 (Oct 2023).** Model:
https://huggingface.co/AIDA-UPM/star · code: jahuerta92/star (per the paper).
Pages 1–8 of 15 read by the orchestrator on 2026-11-23. The later results pages and the
appendix were not read.

## What it is
- **STAR**, the Style Transformer for Authorship Representations, warm-started from
  **RoBERTa-large** (§4.3, Table 1).
- **Training:** supervised contrastive (SupCon) loss with a trainable temperature (§3.1, Eq. 2).
  - Batch size 16,384 = 16 texts from each of 1,024 authors. (Table 1 labels these
    "l=1024, k=16", but §3.1 defines k as authors and l as texts.)
  - Max length 512, 3,000 steps, AdamW, learning rate 1e-2.
- **Unit of input:** one **document chunk of up to 512 tokens**. Long texts are split into equal
  chunks without overlap. Only authors with **more than 16 texts** are used (§4.1).

## Training data (§4.1); about 73.5k authors and 4.5M texts, balanced to ¼ of authors each
- **Gutenberg:** 1,270 authors.
- **Blog Authorship corpus:** 4,837 authors.
- **Twitter:** 52,465 accounts from a geolocation dataset. Links and usernames are replaced by
  tokens, and **tweets are joined with a triple line break to fill 512 tokens**.
- **Reddit TL;DR (Völske et al. 2017):** 14,548 train authors and 1,616 test authors.
- So STAR has **seen Reddit and short informal social-media text**.

## Evaluation (§4.2, §5)
- **PAN attribution, zero-shot:** nearest known author by cosine. STAR beats RoBERTa,
  DeBERTa-v3, PART and Style-Embedding (Wegmann's model) on PAN-11/12/18/19 (Table 2).
- **PAN verification:** frozen embeddings feed a small siamese head, concat(E1, E2, |E1−E2|,
  E1·E2), then a feed-forward layer (Fig. 3). That is a trained classifier, not raw cosine.
- **Reddit test (abstract):** with 8 support documents of 512 tokens, it identifies authors
  among up to 1,616 candidates with at least 80% accuracy. That is attribution, not our metric.

## Pooling discrepancy (RESOLVED 2026-11-23)
- **The paper (§4.3)** says the embedding is a **weighted average of token embeddings, then a
  dense layer with no activation**.
- **Our adapter (`encoders/star.py`)** follows the **model card** and uses RoBERTa's
  `pooler_output`: dense + **tanh** on the `<s>` token. The checkpoint contains pooler weights,
  and the adapter refuses to load if they are missing.
- These are different operations. The published checkpoint and its card may differ from the
  paper's description, for example a later revision.
- **What the checks found:**
  - **The pooler is an untouched random init.** The published `pooler.dense` weight has std
    0.01997 (HF init is 0.02), and its bias is exactly zero. roberta-large ships no pooler
    weights, so STAR training never updated the pooler, and `pooler_output` is a random
    projection of `<s>`.
  - **The authors' code** (jahuerta92/star@a045458, `model.py`) defines
    `SupervisedContrastiveNoPoolerLast`: a masked mean of `last_hidden_state`, then
    `Linear(1024, 1024)`. `run.py` imports it, but instantiates a class name that doesn't
    exist at HEAD, so the code alone doesn't settle it.
  - **The Linear head is not in the published checkpoint.**
- **Fix:** the adapter now uses a masked mean of `last_hidden_state` (`POOLING = "masked-mean-v1"`,
  encoder name `star+masked-mean-v1`) and joins messages with `"\n\n\n"`.
  - The missing Linear head means cosine on the mean-pooled states only approximates the
    trained space. Treat E3 as "STAR backbone, mean-pooled".

## Implications for TextStyle
1. **Triple line break (done).** STAR packed tweets into 512-token chunks with `\n\n\n`
   between them, and the adapter now joins messages the same way.
2. **Use the full 512 tokens.** Training documents were full 512-token chunks, so our windows
   should be near 512 STAR tokens, not much less. Our windowing K (W1-B, default 128 regex
   tokens) is not the same unit. Pick STAR's window size in STAR tokens.
3. **Pretraining overlap.** Reddit TL;DR is Reddit content from 2006–2016 (Völske et al.; dates
   from the dataset, not this paper), so it may overlap our Reddit datasets. Keep the "possible
   pretraining overlap" label.
4. **Use raw cosine for E3.** Their verification results use a trained head. Our raw-cosine E3
   is a different, simpler use of the embeddings. Don't compare our numbers with theirs.
