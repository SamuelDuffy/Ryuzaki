# Dataset card: million_authors_corpus (MAC)

Status: APPROVED (user decision 2026-11-23)

Sources were checked on 2026-11-23. Nothing has been downloaded.

## What it is
Israeli, Liu, May & Jurgens. "The Million Authors Corpus: A Cross-Lingual and Cross-Domain
Wikipedia Dataset for Authorship Verification." Findings of ACL 2025, pp. 25997–26017. [1]
- **60.08M** long, contiguous text chunks from Wikipedia edits, linked to **1.29M** authors
  (Wikipedia accounts), in dozens of languages. [1]
- **Cross-domain by design:** the same author writes on different pages and namespaces.
  The paper's motivation is to stop models relying on topic. [1]

## Rights and access
| field | value |
|---|---|
| full corpus | Zenodo record 15538126, "The Million Authors Corpus (MAC)". **License CC BY 4.0**, open access. One file, `MAC-full-dataset.zip`, **23.95 GB**: 60 language directories, each with a CSV of page metadata and zipped JSONL chunks. [2] |
| concise version | Hugging Face `Blablablab/MAC`, license **CC BY-SA 4.0**, not gated, revision `6f6c2374170530787acf2736fe0ee6107f685d8b`. Small (tagged n<1K); used for the paper's training and test. [3] |
| underlying text | Wikipedia contributions, licensed CC BY-SA by their authors. |
| proposed use | Cross-domain EXTERNAL test, **English only** at first. Local only, under `data/`. |
| download plan | Avoid downloading 24 GB for one language. Either use the concise HF version, or fetch only the English directory from the Zenodo zip with HTTP range reads (zip central directory). Decide after inspecting the file listing. |

## Author-ID semantics
- The author is a Wikipedia account: an account, not a verified person. Shared and bot
  accounts are possible. Whether IP (anonymous) editors are included is **unknown**; check
  on the first inspection.
- Text chunks are an editor's contiguous additions, often **encyclopedic article prose**.
  That is a very different register from chat. Talk-page text, if present, is closer to
  conversation.

## Pretraining-overlap risk
- **High for every RoBERTa-based model** (LUAR, STAR, and our E5 candidate). RoBERTa's
  pretraining data includes English Wikipedia, so the backbones have likely seen this exact
  article text.
- LUAR and STAR were not trained on Wikipedia *authorship* labels, so the authorship
  objective itself has no known overlap.

## Value
- **Population:** editors in many countries. It skews educated and male, a known Wikipedia
  bias, but it is far broader than 8 hobby subreddits.
- **Topic control:** the same author across different pages is the clean test of topic
  independence that Reddit couldn't give us (no cross-topic positives in R0).

## Sources
[1] https://aclanthology.org/2025.findings-acl.1335/
[2] https://zenodo.org/records/15538126 (license and file list read via the Zenodo API, 2026-11-23)
[3] https://huggingface.co/datasets/Blablablab/MAC (license read via the HF API, 2026-11-23)

## Rights decision
- decision_id: `million_authors_corpus-approved-2026-11-23`
- status: **approved** by the project owner on 2026-11-23
- CLAUDE.md rules still apply: raw data stays in `data/` (gitignored); no text in logs,
  artifacts or commits; results are reported as aggregates.
