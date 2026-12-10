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

## W8 search for more texting data (2026-12-06)
Owner: "go ahead with W8, find more texting data". Searched free sources; nothing downloaded.
| Source | What | Verdict |
|---|---|---|
| **NUS SMS, unused senders** | 343 senders have IDs; 99 have ≥ 40 messages (94 in the build: 47 val, 47 test). 36 more have 15–39 messages and were never used. | Clean but small, and only usable for 10-known cells. A changed SMS route needs a sealed test on never-seen people, and the NUS test split is used, so these 36 would have to be split between calibration and test: too few for both. Not pursued. |
| **NUS ABC Codemixed Corpus** (Churina et al. 2025, arXiv 2506.00332) | 355,641 WhatsApp/Telegram messages, 477 chats, 166 Singaporean student donors, sender IDs; same population as NUS SMS | Best fit on paper, but: (1) the release strips punctuation (except ! ? >) and expands contractions, removing style signal; (2) the datasheet says it is "unsuitable for personal identification or user profiling"; (3) the paper gives both "research-only" and CC BY 4.0; (4) donors consented, their chat partners did not. Needs the owner to ask the authors for unstripped text and confirm that calibrating a verification tool is acceptable. |
| WhatsApp Data Set (Seufert et al., figshare 19785193) | 4.6 GB of group chats | Unusable: messages are hashes plus character/emoji counts, no text; no licence stated. |
| PoliWAM (CC BY 4.0) | Indian political WhatsApp groups, Hindi-English | Poor fit: mostly forwarded political content, code-mixed. |
| freeCodeCamp gitter-history (BSD-3, user IDs) | Developer chat | Chat, not SMS; a possible extra chat population, not an SMS fix. |
| Aston forensic databank / PAN22 (includes text messages, ~100 people) | Access on application | Terms could not be read (403). The owner would need to apply. |

**Recommendation.** No free source fixes SMS today. Options for the owner, in order: (1) write to the
NUS ABC authors asking for the unstripped release and permission for verification calibration;
(2) apply to the Aston databank; (3) license LDC BOLT SMS/Chat (fee + organisation signature).
