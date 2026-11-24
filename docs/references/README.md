# References

Cited digests of papers this project relies on. Agents read these instead of relying on
recall. Each digest marks what was and wasn't read.

- [x] [luar.md](luar.md): Rivera-Soto et al., "Learning Universal Authorship Representations" (EMNLP 2021)
- [x] [wegmann2022.md](wegmann2022.md): Wegmann et al., "Same Author or Just Same Topic?" (RepL4NLP 2022), source of StyleEmbeddingData
- [x] [star.md](star.md): Huertas-Tato et al., STAR (arXiv:2310.11081)

## Action items for Wave 2 (from the digests)
1. LUAR: cap episodes at 16 messages per window and record the policy (luar.md §1).
2. STAR: settle the pooling discrepancy between the paper and the model card
   (pooler_output vs weighted mean + dense), using the authors' code (star.md ⚠).
3. STAR: join messages with "\n\n\n" and size windows in STAR tokens, near 512 (star.md §1–2).
4. W2-B: add a same-conversation different-author negative slice (wegmann2022.md §1).
5. W2-B: consider a temporal split and a word-level TF-IDF topic baseline (luar.md §3–4).
6. Never compare our TPR@FPR with these papers' R@8/MRR/AUC/attribution accuracy.
