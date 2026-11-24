# Dataset card: nus_sms_corpus

Status: APPROVED (user decision 2026-11-24)

Source checked 2026-11-24 (the corpus paper, read in full via text extraction). Nothing has
been downloaded.

## What it is
The NUS SMS Corpus (Tao Chen & Min-Yen Kan, National University of Singapore): **real,
personal, sent text messages** donated by paid, consenting contributors, mainly English and
Mandarin. [1] The paper reports about 60,000 messages at the time. It was released as XML and
MySQL dumps, updated monthly, with contributor demographic profiles. [1]

## Rights and consent
| field | value |
|---|---|
| consent | Contributors donated their **own sent messages only**. Received messages were disallowed because "the consent of the sender is not guaranteed". [1] |
| license | The authors "pursued an open license, public domain development methodology" approved by their university's IP department, to make the messages "publicly available without restriction on access or use". [1] Confirm the exact license text on the current download page before downloading. |
| anonymization | Phone numbers replaced by **DES-encrypted one-way identifiers**, "preserving the fact that multiple messages linked to the original, same source are attributed correctly". Dates, times, numbers, emails, URLs and IPs in bodies replaced by placeholders (e.g. `<EMAIL>`). [1] The authors note privacy cannot be fully guaranteed. |
| download | Originally http://wing.comp.nus.edu.sg/SMSCorpus (2011). Find the current location at download time. |
| proposed use | EXTERNAL cross-domain test (SMS genre). The questioned-vs-known setup (X5) is most relevant here. Local only. Aggregates only. |

## Author-ID semantics
- Sender ID = an encrypted phone number, present for messages collected by phone export or
  upload. **Transcribed messages may lack sender metadata** but can link to a contributor
  profile. [1] The adapter must use only messages with a reliable per-person ID and report
  how many were dropped.
- One phone can mean one person (usually), but a shared phone is possible.

## Known issues
- **Short texts:** SMS are often a few words, so X5 suggests many messages per side are
  needed. Placeholders (`<DATE>`, `<EMAIL>`) alter style features.
- **Population:** many contributors were recruited via the university (Singapore) and
  crowdsourcing (MTurk, Chinese platforms) [1]. Mixed English varieties (Singlish), not
  representative of any single community.
- **Era:** around 2010–2011 phones, with predictive text and T9 effects.

## Pretraining-overlap risk
Unknown. It is not listed in LUAR's or STAR's training data. The RoBERTa backbones may have
seen it via web crawls.

## Related forensic work
Ishihara (2014) used this corpus for **likelihood-ratio** forensic text comparison
(docs/references/ishihara2014.md). It is directly comparable to our W3-A Cllr evaluation.

## Sources
[1] T. Chen & M.-Y. Kan, "Creating a Live, Public Short Message Service Corpus: The NUS SMS
Corpus", arXiv:1112.2468 (later in Language Resources and Evaluation).

## Rights decision
- decision_id: `nus_sms_corpus-approved-2026-11-24`
- status: **approved** by the project owner on 2026-11-24
- The exact license text on the current download page must be checked before download.
- CLAUDE.md rules apply: data stays in `data/`; no text in logs, artifacts or commits.
