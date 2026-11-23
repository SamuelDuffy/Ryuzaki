# Dataset card: convokit_subreddit

Status: LIMITED (user decision 2026-11-23)

Prepared by W1-F on 2026-11-23 from public documentation only. Nothing from this
dataset has been downloaded. "unknown" means the public sources checked do not say.

## What it is
Cornell ConvoKit "Reddit Corpus (by subreddit)": one ConvoKit corpus per
subreddit, built from the Pushshift.io Reddit dump. Each covers posts and
comments from the subreddit's start until October 2018. The docs list 948,169
subreddits and call the release beta. [1]

Proposed use (outline 05A.4): 6–10 small subreddits on clearly different topics
as an independent, author-disjoint benchmark that we split ourselves. The
candidate list is `Cooking, gardening, personalfinance, buildapc, running, books,
photography, boardgames` (in `packages/eval/textstyle_eval/datasets/configs/convokit_subreddit.yaml`).
Nobody has checked the size or activity of these subreddits yet. Check each
compressed file's size before any download; the docs warn that some are large. [1]

## Format (what the adapter reads)
`subreddit-<Name>/` holds `utterances.jsonl`, `speakers.json`, `conversations.json`,
`corpus.json` and `index.json`. [2] Each utterance line has `id`, `speaker`,
`conversation_id`, `reply_to`, `timestamp` and `text`, plus an optional `meta`
(score, top_level_comment, retrieved_on, gilded, stickied, permalink,
author_flair_text, ...). [1][2] Conversation metadata includes title, num_comments,
domain and subreddit. [1] The adapter reads only `utterances.jsonl`. It uses
the subreddit as the topic and the speaker as `author_id`.

## Dataset-rights decision table (outline 05A.9)
| Field | Value |
|---|---|
| dataset_id | convokit_subreddit |
| upstream_url | https://convokit.cornell.edu/documentation/subreddit.html |
| upstream_version | unknown (beta; no version number on the page) |
| upstream_publication_date | unknown; content ends Oct 2018 [1] |
| author_id_available | yes: Reddit account name [1] |
| author_id_granularity | account (not person) |
| metadata_available | conversation ID, reply_to, timestamp, subreddit, score, flair [1] |
| row_count | unknown per subreddit until the size is checked |
| unique_authors_estimate | unknown; the docs warn speaker activity counts may be inflated by duplicates [1] |
| text_unit | Reddit post body or comment |
| source_platform | Reddit, via Pushshift.io |
| upstream_license_label | unknown. The subreddit corpus page states none. [1] The ConvoKit software is MIT-licensed (stated in [4]), but that covers code, not corpus content. Other ConvoKit corpora (e.g. CAD, Wikipedia Talk) state CC BY 4.0, which does not carry over. [5] |
| underlying_content_rights_status | unresolved. The text is Reddit user content gathered by Pushshift. Reddit's current Data API terms / Public Content Policy restrict ML training and commercial use of Reddit content. How they apply to archival Pushshift-derived copies is unknown and needs a human decision (the policy page returned 403 to our fetch). [6] |
| data_collection_policy | Pushshift crawl of public Reddit; per public reporting, Reddit cut off Pushshift's API access in 2023 (not verified here) |
| training_allowed | unknown, needs review |
| evaluation_allowed | unknown, needs review (outline proposes evaluation only) |
| display_allowed | no. Never show excerpts in the UI or committed files (CLAUDE.md rule 4). |
| redistribution_allowed | no. Keep under `data/` (gitignored). Commit only aggregate metrics and ID-only manifests. |
| review_owner | user (gate W1-F) |
| review_date | pending |
| evidence_urls | [1]–[6] below |
| known_overlap | Wegmann et al.'s StyleEmbeddingData was extracted from a ConvoKit 2018 Reddit sample [4], so authors and utterances may overlap. LUAR/STAR pretraining overlap is covered below. |
| redaction_plan | Store raw text only in `data/`. Manifests carry message/author IDs and counts only. Bot/[deleted] accounts are removed by the audit. |
| deletion_procedure | `rm -rf data/raw/convokit data/derived/convokit_subreddit`; derived manifests hold no text |
| final_decision | PENDING |

## Author-ID semantics
`speaker` is a Reddit account name. One person may run several accounts, and
throwaway accounts are common. `[deleted]` is a placeholder that merges many
people, so the audit drops it, along with `AutoModerator`, `[removed]` and
`*_bot`/`*Bot` accounts. The bot rule is a name heuristic, so it has false
negatives. Results count accounts, not people.

## Known issues
- Beta release. Not every subreddit is included, and complete history is not guaranteed. [1]
- Some `reply_to` IDs point to utterances that are not in the data (broken threads). [1]
- Duplicated entries from processing can inflate speaker counts. [1] The adapter
  skips repeated utterance IDs, and the audit drops exact and near-duplicate texts.
- Post bodies are often empty (link posts), and deleted comments read `[deleted]`/`[removed]`.
  The audit drops these.
- The data is old (≤ 2018) public Reddit, not modern private chat. Do not infer chat
  performance from it (outline 05A.4).
- Demographic skew of Reddit, noted for a similar sample in [4].
- Subreddit = topic is coarse. Within-subreddit topics still vary.

## Reddit pretraining-contamination risk for LUAR / STAR
- **LUAR-MUD** (`rrivera1849/LUAR-MUD`) was trained on the Reddit Million User Dataset. [3]
  **LUAR-CRUD** was trained on a Pushshift Reddit subsample of about 5M users,
  January 2015 to October 2019, limited to authors with ≥100 comments. [7] ConvoKit
  subreddit data is also Pushshift Reddit through Oct 2018. For any active author
  in 2015–2018, both the author and the exact comments very likely sit in the LUAR
  training data. We cannot measure the overlap without LUAR's training IDs (unknown).
- **STAR** (AIDA-UPM/star) was trained on about 4.5M texts from about 70k authors,
  including Reddit TL;DR data, plus Twitter, blogs and Gutenberg. [8] Overlap with
  pre-2018 ConvoKit subreddits is possible but unknown.
- Consequence: report LUAR and STAR results on this dataset as **"possibly seen
  in pretraining"** and never as a clean external test. E0 (char n-gram) and E1
  (stylometry) have no pretraining exposure and act as the uncontaminated reference.
  Since ConvoKit ends in Oct 2018, no post-training time slice is available here.

## Sources
1. ConvoKit, "Reddit Corpus (by subreddit)": https://convokit.cornell.edu/documentation/subreddit.html (fetched 2026-11-23)
2. ConvoKit data format: https://convokit.cornell.edu/documentation/data_format.html (fetched 2026-11-23)
3. LUAR-MUD model card: https://huggingface.co/rrivera1849/LUAR-MUD (fetched 2026-11-23)
4. Wegmann, Schraagen, Nguyen (2022), "Same Author or Just Same Topic?", RepL4NLP@ACL: https://arxiv.org/abs/2204.04907 (HTML via ar5iv, fetched 2026-11-23)
5. ConvoKit CAD corpus page (CC BY 4.0 example): https://convokit.cornell.edu/documentation/cad.html (seen in search results, not fetched)
6. Reddit Public Content Policy: https://support.reddithelp.com/hc/en-us/articles/26410290525844-Public-Content-Policy (fetch returned HTTP 403; content not verified)
7. LUAR-CRUD model card: https://huggingface.co/rrivera1849/LUAR-CRUD (seen in search-result summary only, not fetched)
8. Huertas-Tato, Martín, Camacho (2023), STAR: https://arxiv.org/abs/2310.11081 (search-result summary only, not fetched)

## Rights decision
- decision_id: `convokit_subreddit-limited-2026-11-23`
- status: **limited**, decided by the project owner on 2026-11-23
- conditions:
  - Local research use only. Raw data stays in `data/` (gitignored) and is never
    redistributed or committed.
  - LUAR/STAR results on this dataset carry the label "possible pretraining overlap".
    The char n-gram (E0) and stylometry (E1) baselines are the reference.
  - Results are not presented as external generalization.
