# Dataset card: asf_mailing_lists (PROPOSED)

Status: **APPROVED** (owner decision 2026-11-27: "Approve"). Scope as below. Drafted
2026-11-27 to give email more calibration and test authors (`docs/backlog/calibration-data.md`,
X19).

## What it is
Public mailing lists of the Apache Software Foundation (ASF), archived on lists.apache.org
(Pony Mail) and, for most lists, as monthly raw mbox files. [1][3]
- **Real email between named participants**, many with hundreds of messages over years. It is
  the free email source with the most authors that the search found.
- Genre: technical email (user-help lists and developer lists). Enron is business email, so
  this is a *different email community*: it would be its own calibration population, not
  pooled with Enron unless validation shows that's safe.

## Rights and access
| field | value |
|---|---|
| upstream | lists.apache.org (Pony Mail API) and mail-archives.apache.org mbox files [1][3] |
| research use | The ASF's research page: "Research on our publicly archived mailing lists is permitted"; use the Pony Mail API "with smart rate limits"; researchers follow their own organisation's policies. [2] |
| archive policy | The ASF's Public Forum Archive Policy: posts to public lists become public, and the ASF does not remove them; most public lists are also mirrored by third parties. Some lists are private and are not in the public archives. [4] |
| license | **No content licence is stated** for the message text (authors keep copyright in their posts). Treat it as research use only: local processing, never redistributed, nothing quoted. |
| privacy | Names and email addresses of real people. Hash sender IDs in all artifacts; never commit, log or display text; aggregates only (rule 4). People can't opt out of public archives here, so the "no text leaves the machine" rule matters more. |
| proposed use | Email calibration population (validation authors) and a fresh email sealed-test population, split by author, local only. |

## Proposed scope (to agree before download)
- **Scope (owner-approved 2026-11-27, widened the same day):** for spark, hadoop, flink, hive,
  cassandra, ignite, tomcat and kafka, both the dev@ list and the user list (user@, or users@ for
  tomcat and kafka), for 2015-01 to 2019-12. One monthly mbox each from the Pony Mail API
  (`/api/mbox.lua`), one request every 3 s, with retries; months that keep failing go to
  `FAILED_MONTHS.txt` (`scripts/fetch_asf_lists.py`). It was widened because user lists are
  mostly one-time askers (W6 smoke test: 28 senders with ≥ 40 messages in the first 48 months).
- Author ID = normalised sender address. Known issues: one person with several addresses
  (under-merging makes negatives noisy) and shared or role addresses (to exclude).
- Cleaning:
  - drop automated senders (JIRA, CI, commit bots, "noreply");
  - strip quoted replies and signatures with the existing normalizer;
  - exclude messages that are mostly code or logs.
- Eligibility like Enron (≥ 40 messages, ≥ 400 tokens).
- Split: train / val / test by author before pairs. The test split stays sealed for a future
  frozen email profile.

## Known risks
- **Topic homogeneity:** everyone on a project list discusses the same software, which is the
  W3-E/X18 risk (same-topic false matches). Same-list different-author negatives must be part
  of validation.
- **Pretraining overlap:** public web text (possible RoBERTa pretraining data), so results get
  the "possible pretraining overlap" label.
- **Register:** technical help mail differs from business mail. The register gate and a
  per-community calibration handle it; it is not a drop-in for Enron.

## Alternatives considered
- Webis Gmane Email Corpus 2019: very large and parsed, but access only for individual
  researchers and institutions. [5]
- LKML5Ws (Linux kernel lists, Zenodo): large; licence and author-identity fields to check. [6]
- Avocado (LDC2015T03) and LDC BOLT SMS/Chat: licence fees, not pursued (owner: no paying).

## Sources
[1] ASF mailing lists: https://apache.org/foundation/mailinglists
[2] ASF research information portal: https://apache.googlesource.com/www-site/+/refs/heads/main/content/research/index.md
[3] Tips for Apache email contributors (raw mbox per list): https://infra.apache.org/contrib-email-tips
[4] ASF Public Forum Archive Policy: https://www.apache.org/foundation/public-archives
[5] Webis Gmane Email Corpus (summary via search; see the ACL 2020 paper)
[6] LKML5Ws dataset: https://zenodo.org/records/17567225
