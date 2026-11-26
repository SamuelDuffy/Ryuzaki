# Dataset card: blog_authorship_corpus

Status: APPROVED (user decision 2026-11-23)

Sources were checked on 2026-11-23. **Downloaded 2026-11-24**: `data/raw/blog_authorship/data/blogs.zip` (gitignored),
from HF `barilan/blog_authorship_corpus` at revision `728947f6c98ade87aa396004440cb3b58f173cb8`.
- 312,949,121 bytes, 19,321 files, `unzip -t` OK.
- sha256 `1dfa6996…c64c983`, recorded in `SHA256SUMS`.
- Only the zip and README were fetched. The HF loader script was not downloaded or run.

## What it is
"The collected posts of **19,320 bloggers** gathered from blogger.com in August 2004." [1]
Citation: J. Schler, M. Koppel, S. Argamon & J. Pennebaker (2006), "Effects of Age and
Gender on Blogging", AAAI Spring Symposium. [1] Each blogger has self-reported age,
gender, industry and astrological sign. [1][2]

## Rights and access
| field | value |
|---|---|
| upstream_url | https://u.cs.biu.ac.il/~koppel/BlogCorpus.htm |
| license | **Unclear.** A Hugging Face loader revision states it "may be freely used for non-commercial research purposes". The HF dataset card lists the license as unknown. [2] Treat it as **non-commercial research only**. |
| mirror | Hugging Face `blog_authorship_corpus`, about 313 MB download. [2] |
| privacy | Real public blog posts by identifiable people, some of them minors (self-reported age). Never commit, quote or display text. Aggregates only. |
| proposed use | EXTERNAL test, with **demographic slices** (age band, gender) as a first check of "does it work for different kinds of people". Local only. |

## Author-ID semantics
The blogger ID is one blog. One person could run several blogs; that is unknown.

## Known issues
- Recorded in 2004: older internet language. Self-reported demographics are unverified.
- Many bloggers have few posts. Posts vary from a line to an essay.

## Pretraining-overlap risk: **STAR was trained on this corpus**
- STAR's training data includes the Blog Authorship corpus, 4,837 authors (star.md §4.1).
  **STAR results here are not an independent test.** Report them separately, labelled
  "trained on this dataset", or exclude STAR.
- LUAR-MUD (Reddit only) has no known overlap.

## Sources
[1] https://u.cs.biu.ac.il/~koppel/BlogCorpus.htm
[2] https://huggingface.co/datasets/blog_authorship_corpus

## Rights decision
- decision_id: `blog_authorship_corpus-approved-2026-11-23`
- status: **approved** by the project owner on 2026-11-23
- CLAUDE.md rules still apply: raw data stays in `data/` (gitignored); no text in logs,
  artifacts or commits; results are reported as aggregates.
- STAR results on this dataset stay labelled "trained on this dataset" (scientific validity, independent of rights).
