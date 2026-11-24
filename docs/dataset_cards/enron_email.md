# Dataset card: enron_email

Status: APPROVED (user decision 2026-11-23)

Sources were checked on 2026-11-23. Nothing has been downloaded.

## What it is
The CMU Enron Email Dataset, the "May 7, 2015 Version" (earlier versions are no longer
distributed). It holds about 0.5M messages from **about 150 users, mostly senior
management of Enron**. Download: `enron_mail_20150507.tar.gz`, about 1.7 GB. [1]

## Rights and ethics
| field | value |
|---|---|
| upstream_url | https://www.cs.cmu.edu/~enron/ |
| legal_status | Made public by the US Federal Energy Regulatory Commission (FERC) during its 2003 investigation. [2][3] |
| license | **No formal license on the CMU page.** It is "distributed as a resource for researchers", with a request to "be sensitive to the privacy of the people involved". [1] A third-party repackaging (EDRM v2) states CC BY 3.0 US; that does not apply to the CMU release. [3] |
| redactions | Some messages were removed "due to requests from affected employees"; attachments are excluded. [1] |
| privacy risk | **High.** These are real, named people's work and personal emails. Never commit, quote or display text. Results are reported as aggregates only. |
| proposed use | Cross-domain EXTERNAL test: train/tune on Reddit, evaluate on Enron. Local only, under `data/`. |

## Author-ID semantics (important for the adapter)
- A mailbox folder holds **received** mail as well as sent mail. The author of a message is
  its `From:` header, not the mailbox owner.
- **Adapter rule:** use only messages from each user's sent folders whose `From:` matches
  that user.
- Strip quoted replies (`>` lines, "-----Original Message-----" blocks), forwarded content,
  signatures and legal disclaimers, so that only text the person wrote remains.
- Duplicate copies across folders (sent, sent_items, all_documents) must be deduplicated
  (the existing MinHash audit does this).

## Known issues
- **Narrow population:** about 150 people, mostly senior US corporate staff, 1999–2002.
- Data-integrity problems were corrected by SRI staff. [1] There is a known
  sender-impersonation flaw, which CMU says "probably does not affect NLP uses". [1]
- **Topic leakage:** colleagues email about the same deals. Per-thread or per-recipient
  structure gives a natural **same-conversation** negative stratum, which Reddit lacked.
- **Timestamps** support a time-gap slice: the same person years apart.

## Pretraining-overlap risk
- **LUAR-MUD:** trained on Reddit only (luar.md), so no direct overlap is known.
- **STAR:** its training sets were Gutenberg, blogs, Twitter and Reddit TL;DR (star.md). Enron
  is not listed. STAR used PAN-11, which is Enron-derived, for *evaluation only*.
- **The RoBERTa backbones** were pretrained on web crawls that may include Enron text.
  Unknown; assume possible.

## Sources
[1] https://www.cs.cmu.edu/~enron/
[2] https://en.wikipedia.org/wiki/Enron_Corpus
[3] https://wstyler.ucsd.edu/enronsent/ ; https://huggingface.co/datasets/intellekthq/enron-ferc-pst

## Rights decision
- decision_id: `enron_email-approved-2026-11-23`
- status: **approved** by the project owner on 2026-11-23
- CLAUDE.md rules still apply: raw data stays in `data/` (gitignored); no text in logs,
  artifacts or commits; results are reported as aggregates.
