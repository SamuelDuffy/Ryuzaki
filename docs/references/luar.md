# Digest: LUAR

**Rivera-Soto, Miano, Ordonez, Chen, Khan, Bishop & Andrews. "Learning Universal Authorship
Representations." EMNLP 2021, pp. 913–919.** DOI 10.18653/v1/2021.emnlp-main.70.
PDF: https://aclanthology.org/2021.emnlp-main.70.pdf · code: https://github.com/noa/uar.
Read in full by the orchestrator on 2026-11-23. Section and page numbers refer to the
proceedings PDF.

## What it is
- A function mapping a **collection of documents** by one author to a 512-d vector. Same-author
  collections should have higher cosine similarity than different-author ones (§2, p.914).
- **Training:** supervised contrastive loss (SupCon-style), temperature τ = 0.01. Mini-batches
  hold 256 collections: 2 collections each from 128 random authors (§2 + fn.1, p.914).
- **Architecture (Fig. 1, §2):** a pretrained SBERT. Each document excerpt goes through BERT, then
  attention-weighted mean pooling, giving w vectors of size 768. Self-attention across the w
  vectors, then max-pooling, then a linear layer to 512 dimensions. All weights are fine-tuned.

## Input construction (matters for our adapter)
- **Training:** each excerpt is **N = 32 consecutive BPE tokens** from one document. Each sample
  uses **w documents, w ∈ [1, 16]**, drawn as w = ⌈1 + 15x⌉ with x ~ Beta(3, 1), so it is skewed
  toward larger w (§2, p.914).
- **Test:** **w = 16** for Amazon and Reddit (§2, p.914). For fanfiction, paragraphs are the
  documents and w is the paragraph count.
- Random window sampling helps generalization, and varying w helps with collections of any
  size (§2, citing Boenninghoff 2020 and Khan 2021).

## Data (§3, p.915)
- **Reddit training set:** Pushshift (Baumgartner et al. 2020), **1M authors with ≥100 comments
  each**, the same split as Khan et al. 2021. **This paper gives no date range.** Our dataset
  cards cite Jan 2015–Oct 2019 from another source ([7] in the cards); treat that as unverified
  here.
- **Reddit evaluation set:** from Andrews & Bishop 2019. It is **disjoint from and later than**
  the training data.
- **Temporal rule:** where timestamps exist, evaluation data must be later than training data,
  and targets later than queries. This guards against topic, an "ephemeral" aspect of writing
  (§3, p.915).

## Evaluation and key results
- **Metrics:** retrieval, recall-at-8 (R@8) and MRR over query and target sets (§4, p.915).
  **This is not the same as our metric** (verification TPR at a fixed FPR), so the numbers are
  not comparable to ours.
- **Reddit in-domain (Table 1):**
  - the proposed model: R@8 65.61, MRR 50.37
  - the convolutional baseline: 56.32 / 42.38
  - **word-level TF-IDF baseline: 10.34 / 6.77**
- **Transfer:** a Reddit-trained model reaches more than 80% of the in-domain R@8 on Amazon and
  fanfiction (§4.1). Amazon- and fanfiction-trained models transfer poorly.
- **Topic diversity (§4.2):** Reddit authors cover more topics, and the gain of the neural
  models over TF-IDF, which the paper treats as a stand-in for topic, is largest on Reddit.
  The authors read this as the Reddit model relying less on topic.
- **Masking subwords at random during training** (p = 0.30–0.45) slightly improves transfer
  (Table 3).
- **Conclusion (§5):** neural authorship models are **not universal**. The training data must be
  carefully controlled to learn the desired invariances.

## Implications for TextStyle
1. **Cap at 16 messages per LUAR window.** Our adapter (`encoders/luar.py`) maps one Window to one
   episode with one message per document, and doesn't limit the message count. 32 tokens per
   message matches training. Windows of short chat messages can hold far more than 16 messages,
   which is outside anything LUAR saw in training.
   **Action (W2):** cap at 16 per episode (split, or sample with a fixed seed) and record the
   policy.
2. **Pretraining overlap is real for Reddit.** Training used 1M Pushshift authors. Keep the
   "possible pretraining overlap" label on all ConvoKit and StyleEmbeddingData results, as the
   dataset cards require.
3. **Consider a temporal split.** The paper's evaluation is later than its training data. If
   our data has timestamps, a test set later than validation, and validation later than train,
   would be a stronger check. It belongs in the W2-B config.
4. **A word-level TF-IDF baseline is cheap.** It is the paper's topic-model stand-in. Adding
   it next to our char n-gram baseline (E0) would show how much each model's gain comes from
   topic.
5. **Results don't carry across.** Their R@8/MRR use other data and metrics. Never quote them
   next to our TPR@FPR numbers.
