# More calibration authors for email and SMS (proposal; nothing downloaded)

Why: email has 23 and SMS 25 calibration authors, so their author-counted thresholds almost
never allow SUPPORTS (ADR-thresholds-authors). Re-using Enron training authors restored
SUPPORTS but also 12% false matches at 10×5 (X19), so email and SMS need more, new authors.
Researched 2026-11-26; licence terms must be read in full before any download.

## Email
| Source | What | Access | Fit | Status |
|---|---|---|---|---|
| **Avocado Research Email Collection** (LDC2015T03) | Corporate email of a real (anonymised) IT company | LDC licence: an organisational agreement **and** an end-user agreement; a fee for non-members; research and technology-development use only | Best register match to Enron (business email) | Needs your approval **and spending**: not pursued |
| **Public mailing-list archives** (e.g. Apache, W3C, Linux kernel) | Public email threads with sender addresses; very many authors | Public web archives; reuse terms per list to be checked | Technical register, different from Enron's business mail; quoting must be stripped (the normalizer already does) | Free; a rights check needed, then a dataset card |
| **Enron, authors below the current eligibility (< 40 messages)** | Same corpus, never in any split | Already approved (Enron card) | Same register; too few messages for 25-message sides; usable as a fresh test pool at 10×5 | Free; same trick as the fresh IRC pool |
| Enron Authorship Verification Corpus (Halvani, Mendeley) | 80 PAN-style cases built from Enron | Licence not stated on the listing | Same Enron authors: adds no new people | Not useful |

## SMS
| Source | What | Access | Fit | Status |
|---|---|---|---|---|
| **LDC BOLT English SMS/Chat** (LDC2018T19) | Donated and live-collected SMS/chat between native English speakers, with participant IDs (consistent within each donated archive) | LDC licence, not free | Good match | Needs your approval **and spending** |
| SMS Spam Collection (UCI / HF) | 5,574 messages labelled ham/spam | Free | No sender IDs, so authorship can't be labelled | Unusable |
| Earlier SMS studies listed in the NUS paper (How & Kan 2005, Tagg 2009) | Small collections | Release status unknown | Unknown | Not pursued |

Owner decision 2026-11-26: **no paying for now** (Avocado and LDC BOLT not pursued).

Owner decision 2026-12-06: **"approve all data sources"**, with a total spending budget of $10.
What that unblocks:
- Avocado (LDC2015T03) and LDC BOLT SMS/Chat (LDC2018T19): approved in principle, but both need
  an LDC licence signed by an organisation (plus an end-user agreement) and a non-member fee far
  above $10. Neither can be obtained by the agent: the owner must sign and pay. Not downloaded.
- Free candidates already approved and used: ASF mailing lists (W6), Enron fresh pool (13
  authors, too few). No other free English SMS source with sender labels exists (see above).
- The approval does not change the "local only" terms on existing cards: their text is still
  never sent to outside services (docs/notes/W3-B.md).

## Recommendation
1. **Email, free:** rights check done for the ASF archives: research on the public lists is
   explicitly permitted, with rate limits. Draft card: `docs/dataset_cards/asf_mailing_lists.md`
   (PROPOSED, awaiting the owner's decision). It would be its own calibration population,
   validated on held-out authors.
2. **Email, fresh test:** checked 2026-11-26. `enron_email_fresh.yaml` (audit option
   `exclude_if_eligible_under`) builds an Enron pool disjoint from the main build, but only
   **13 authors** qualify (≥ 15 messages): too few for a meaningful sealed test. A future email
   sealed test therefore needs the new source too.
3. **SMS:** no free English source with sender labels was found. LDC BOLT is the candidate if
   you approve the cost; otherwise SMS stays strict (LR plus validation table, rare SUPPORTS).

Sources: [Avocado LDC2015T03](https://catalog.ldc.upenn.edu/LDC2015T03),
[Avocado individual agreement](https://catalog.ldc.upenn.edu/license/avocado-collection-individual-agreement.pdf),
[NYU guide to Avocado](https://guides.nyu.edu/tdm/arec),
[LDC BOLT English SMS/Chat README](https://catalog.ldc.upenn.edu/docs/LDC2018T19/README.txt),
[SMS Spam Collection](https://huggingface.co/datasets/codesignal/sms-spam-collection),
[NUS SMS corpus paper](https://arxiv.org/pdf/1112.2468),
[Enron Authorship Verification Corpus](https://data.mendeley.com/datasets/n77w7mygwg/1),
[STEB benchmark (PAN licences)](https://arxiv.org/pdf/2606.31741).
