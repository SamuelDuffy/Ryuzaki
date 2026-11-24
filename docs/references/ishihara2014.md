# Digest: Ishihara 2014 — LR-based forensic text comparison on SMS

**S. Ishihara (2014). "A likelihood ratio-based evaluation of strength of authorship
attribution evidence in SMS messages using N-grams." International Journal of Speech, Language
and the Law 21(1), 23–49. doi:10.1558/ijsll.v21i1.23.**
Read: the **abstract and publication page only** (2026-11-24). The full paper is behind the
journal's paywall and was not read. Details marked "not read" must be checked in the paper.

## What it is
- One of the earliest applications of the **forensic likelihood-ratio framework** to authorship
  of short messages. It evaluates with **Cllr** and Tippett plots, the same framework as our
  W3-A (docs/backlog/forensic-scope.md).
- Data: the **NUS SMS Corpus** (docs/dataset_cards/nus_sms_corpus.md).
- Features: N-grams (exact n and the LR estimation method: not read).
- Text amounts tested: **200, 1000, 2000 and 3000 words** per side.

## Key reported finding (abstract)
N-grams discriminate same- vs different-author SMS, but "a fairly large amount of data are
needed to do it well" to reach **Cllr < 0.75**. (Cllr per length: not read.)

## Implications for TextStyle
1. **External reference point:** once W3-A produces Cllr on SMS, compare it with Ishihara's
   at matched word counts. Neural LUAR plus fusion should need far less text than N-grams for
   the same Cllr. That is a testable claim.
2. **Same conclusion as our X5:** evidence strength depends heavily on text quantity.
   Reports must state the amount of questioned and known text.
3. Report results in **words** as well as messages, because SMS messages are very short.
