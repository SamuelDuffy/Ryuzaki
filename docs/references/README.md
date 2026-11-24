# References

Cited digests of papers this project relies on. Agents read these instead of relying on
recall. Each digest marks what was and wasn't read.

- [x] [luar.md](luar.md): Rivera-Soto et al., "Learning Universal Authorship Representations" (EMNLP 2021)
- [x] [wegmann2022.md](wegmann2022.md): Wegmann et al., "Same Author or Just Same Topic?" (RepL4NLP 2022), source of StyleEmbeddingData
- [x] [ishihara2014.md](ishihara2014.md): Ishihara 2014, LR-based forensic text comparison on SMS (abstract only)
- [ ] Wang, Juola & Riddell 2026 (adversarial stylometry replication): summarized in `docs/dataset_cards/adversarial_stylometry.md`
- [x] [star.md](star.md): Huertas-Tato et al., STAR (arXiv:2310.11081)

## Action items for Wave 2 (from the digests)
1. ~~LUAR: cap episodes at 16~~ DONE 2026-11-23 (split16-meannorm-v1, see W1-D notes).
2. ~~STAR pooling~~ DONE 2026-11-23: masked mean; the pooler was an untouched random init (star.md).
3. STAR: ~~join with "\n\n\n"~~ (done); size windows in STAR tokens, near 512 (star.md §2).
4. W2-B: add a same-conversation different-author negative slice (wegmann2022.md §1).
5. W2-B: consider a temporal split and a word-level TF-IDF topic baseline (luar.md §3–4).
6. Never compare our TPR@FPR with these papers' R@8/MRR/AUC/attribution accuracy.
