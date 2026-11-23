# Dataset card: style_embedding_data (AnnaWegmann/StyleEmbeddingData)

Status: LIMITED (user decision 2026-11-23)

Prepared by W1-F on 2026-11-23 from public documentation only. Nothing from this
dataset has been downloaded. "unknown" means the public sources checked do not say.

## What it is
Contrastive authorship-verification tasks released with Wegmann, Schraagen &
Nguyen (2022), "Same Author or Just Same Topic? Towards Content-Independent Style
Representations" (RepL4NLP @ ACL 2022). [1][3]

- Hugging Face repo: 3 TSV files, about 300k rows: train 210k, dev 45k, test 45k. [2]
  Files: `train-210000__subreddits-100-2018_tasks-300000__topic-variable-conversation.tsv`,
  and matching `dev-45000__...` and `test-45000__...`. [2]
- Repo sha seen via the public API: `fea267127c95dff0f600c99dc8c53c2978fd2696`,
  last modified 2024-12-01, not gated. [2]
- Per the paper: a 2018 Reddit sample from 100 active, English-facing subreddits,
  extracted with ConvoKit. They sampled 600 conversations per subreddit, each with
  ≥10 utterances, and removed whitespace-only, `[deleted]` and `[removed]` utterances. [3]
- Each row holds an anchor A, a same-author U, and a different-author U. In the
  released "conversation" variant, the different-author utterance comes from the
  same conversation as the anchor. [3]

Proposed use (outline 05A.3): flatten the tasks into unique utterances, then
build our own fully audited, author-disjoint subset. The published split is ignored.

## Format (what the adapter reads)
Columns per the HF viewer: unnamed index, `Anchor (A)`, `Utterance 1 (U1)`,
`Utterance 2 (U2)`, `ID A|U1|U2`, `Author A|U1|U2`, `Conversation ID A|U1|U2`,
`Subreddit A|U1|U2`, `Same Author Label`. [2] The viewer calls it CSV, but the files
are `.tsv`. The adapter reads tab-separated files and fails with a clear error if
a column is missing. Exact header spelling is still unverified until the user approves a download.

## Dataset-rights decision table (outline 05A.9)
| Field | Value |
|---|---|
| dataset_id | style_embedding_data |
| upstream_url | https://huggingface.co/datasets/AnnaWegmann/StyleEmbeddingData |
| upstream_version | HF sha fea267127c95dff0f600c99dc8c53c2978fd2696 (as of 2026-11-23) [2] |
| upstream_publication_date | paper 2022-04 [1]; repo last modified 2024-12-01 [2] |
| author_id_available | yes: Reddit account names per slot [2] |
| author_id_granularity | account (not person) |
| metadata_available | utterance ID, conversation ID, subreddit (100 values); no timestamps [2] |
| row_count | about 300k task rows [2]; the number of unique utterances is unknown until flattening |
| unique_authors_estimate | unknown |
| text_unit | single Reddit comment/post (one utterance) |
| source_platform | Reddit (2018), via ConvoKit / Pushshift [3] |
| upstream_license_label | unknown. The HF card shows no license field, and the README has only the paper citation. [2] The paper lists licenses for ConvoKit (MIT), Sentence-Transformers (Apache-2.0) and STEL (MIT), not for this data. [3] |
| underlying_content_rights_status | unresolved. The text is Reddit user content. The same Reddit-terms question as convokit_subreddit applies. [5] |
| data_collection_policy | derived from a ConvoKit Reddit sample [3] |
| training_allowed | unknown, needs review |
| evaluation_allowed | unknown, needs review (outline proposes evaluation on an audited subset) |
| display_allowed | no (CLAUDE.md rule 4) |
| redistribution_allowed | no. Keep under `data/`. |
| review_owner | user (gate W1-F) |
| review_date | pending |
| evidence_urls | [1]–[5] below |
| known_overlap | Both this dataset and convokit_subreddit come from ConvoKit Reddit, so authors and utterances may overlap. Never mix the two in one split without cross-dataset dedup. LUAR/STAR overlap is covered below. |
| redaction_plan | as for convokit_subreddit: text only in `data/`, ID-only manifests |
| deletion_procedure | `rm -rf data/raw/style_embedding_data data/derived/style_embedding_data` |
| final_decision | PENDING |

## Author-ID semantics
`Author *` holds the Reddit account name as released. That is an account, not a
person (multiple accounts and throwaways exist). The authors removed
`[deleted]`/`[removed]` utterances upstream. [3] Our audit still applies bot and
deleted filters.

## Known issues
- Rows reuse the same utterances and authors across tasks (outline 05A.3). The
  adapter dedups by utterance ID, counts IDs reused with different text, and the
  audit drops exact and near-duplicate texts.
- The paper says the published train/dev/test split is author-disjoint
  (70/15/15 of authors). [3] We do not rely on that. The adapter counts authors
  who appear in more than one published file and re-splits by author with our seed.
- The sample is conversation-centred (600 conversations per subreddit). Many authors
  have only a few utterances, so many will be flagged low-text and dropped. Windows
  of 10+ messages per side may leave few eligible authors. Measure after approval.
- No timestamps, so no longitudinal or time-split evaluation.
- Possible demographic skew (younger, male, locally based subreddits), noted by the authors. [3]
- Old public Reddit, not private chat.

## Reddit pretraining-contamination risk for LUAR / STAR
- **LUAR-CRUD** was trained on Pushshift Reddit from Jan 2015 to Oct 2019
  (≥100 comments per author). [4] This dataset is 2018 Reddit, inside that window,
  so prolific authors and their comments very likely appear in LUAR-CRUD training.
  **LUAR-MUD** uses the Reddit Million User Dataset [6]. Its time range is unknown
  here, so the overlap is unknown but plausible.
- **STAR** training includes Reddit TL;DR data (plus Twitter, blogs, Gutenberg). [7]
  Overlap with 2018 Reddit is unknown.
- Separately, this dataset was built to train style embeddings. Any model trained
  on it (Wegmann's style models and derivatives) must never be evaluated on it.
- Consequence: label LUAR/STAR results as **"possibly seen in pretraining"**. Use
  E0/E1 as the uncontaminated reference. This dataset can't serve as a clean final
  external test for Reddit-pretrained encoders.

## Sources
1. arXiv abstract: https://arxiv.org/abs/2204.04907 (fetched 2026-11-23)
2. HF dataset page and API: https://huggingface.co/datasets/AnnaWegmann/StyleEmbeddingData, https://huggingface.co/api/datasets/AnnaWegmann/StyleEmbeddingData (fetched 2026-11-23)
3. Paper full text (ar5iv HTML): https://ar5iv.labs.arxiv.org/html/2204.04907 (fetched 2026-11-23)
4. LUAR-CRUD model card: https://huggingface.co/rrivera1849/LUAR-CRUD (search-result summary only, not fetched)
5. Reddit Public Content Policy: https://support.reddithelp.com/hc/en-us/articles/26410290525844-Public-Content-Policy (fetch returned HTTP 403; content not verified)
6. LUAR-MUD model card: https://huggingface.co/rrivera1849/LUAR-MUD (fetched 2026-11-23)
7. STAR paper: https://arxiv.org/abs/2310.11081 (search-result summary only, not fetched)

## Rights decision
- decision_id: `style_embedding_data-limited-2026-11-23`
- status: **limited**, decided by the project owner on 2026-11-23
- conditions:
  - Local research use only. Raw data stays in `data/` (gitignored) and is never
    redistributed or committed.
  - LUAR/STAR results on this dataset carry the label "possible pretraining overlap".
    The char n-gram (E0) and stylometry (E1) baselines are the reference.
  - Results are not presented as external generalization.
  - Never combined with convokit_subreddit without cross-dataset deduplication first.
