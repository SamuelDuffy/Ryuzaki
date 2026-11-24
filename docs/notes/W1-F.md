# W1-F — Data adapters, author-disjoint splitter, pair sampler

## Built
- `docs/dataset_cards/convokit_subreddit.md`, `docs/dataset_cards/style_embedding_data.md`:
  rights tables (outline 05A.9), author-ID semantics, known issues and the
  LUAR/STAR Reddit-contamination risk. Both are **PENDING USER APPROVAL**. No
  real data has been downloaded.
- `textstyle_eval.datasets`
  - `audit.py`: drops bot/[deleted] authors (explicit list + `_bot`/`Bot` suffix
    heuristic) and placeholder texts, then drops exact duplicates (normalized
    text sha256) and near duplicates (datasketch MinHash LSH, char 5-shingles,
    Jaccard ≥ 0.8). It keeps the first copy by message_id and flags authors under
    `min_messages`/`min_tokens`. Returns a `DatasetAudit` with counts only.
  - `base.py`: `BaseAdapter` implements the `DatasetAdapter` protocol once. The
    order is audit → `assign_authors` → `apply_split` → cross-split near-dup check →
    `sample_pairs` → `CorporaIndex`/`DatasetManifest`. It also writes `audit.json`,
    `split_manifest.json`, `pair_manifest.json` and `dataset_manifest.json` (IDs and counts, no text).
  - Adapters: `synthetic_fixture` (reads `tests/fixtures/synthetic_only/messages.jsonl`),
    `convokit_subreddit` (reads `<root>/subreddit-<Name>/utterances.jsonl`, topic = subreddit,
    supports the legacy `user` key, skips repeated IDs), and `style_embedding_data` (flattens
    the upstream A/U1/U2 TSV rows into unique utterances and warns on authors
    found in more than one published split and on IDs reused with different text).
  - `build.py` / `python -m textstyle_eval.datasets <config.yaml>`: refuses the gated
    datasets unless the config sets `source_rights_decision_id`.
  - `configs/*.yaml`: synthetic (runnable) and the two gated real-data configs.
- `textstyle_eval.splits`: seeded author → train/val/test assignment with a
  sha256-hashed `SplitManifest`. The manifest validator rejects any author listed
  twice and any hash mismatch. `apply_split` fails on unassigned authors.
  `check_no_cross_split_duplicates` fails if an exact or near-duplicate text spans two splits.
- `textstyle_eval.pairs`: within-split sampler. Strata are `positive_same_topic`,
  `positive_cross_topic` (the topic sets of A and B are disjoint), `negative_random`,
  `negative_same_topic` (same subreddit/topic) and `negative_length_matched` (total
  chars within ±15%). Side B of a positive prefers conversations side A doesn't
  use. Windows per side are configurable (`messages_per_side: [10, 25, ...]`).
  `PairRecord` rejects shared message IDs and wrong labels. `PairManifest` is
  frozen, hashed, and records seed, config, split-manifest hash and per-stratum
  shortfalls. `materialize_pair` builds the shared `Pair` (which checks again).

## Synthetic manifest
`uv run python -m textstyle_eval.datasets packages/eval/textstyle_eval/datasets/configs/synthetic_fixture.yaml`
writes `data/derived/synthetic_fixture/seed-13/` (gitignored). At seed 13 it has:
authors train/val/test 28/6/6, messages 1171/244/222, pairs 221/48/47.
The audit dropped 53 exact and 230 near-duplicate messages, because the fixture
text is templated. Split hash `0a125007…`, pair hash `d82f04d3…`. A test checks
that the build is byte-identical across runs. k=10 same-topic strata are short
by design (6 messages per persona per topic), and the shortfall is recorded.

## Tests (`tests/w1_f_data/`, 33 tests)
Leakage attacks (09A.12): a duplicate author in the splitter input fails; an author in two
splits fails even with a recomputed hash; a tampered manifest hash fails; a near-duplicate
across train/test fails; overlapping message IDs in a pair are rejected (PairRecord
and the shared Pair); a message split that disagrees with the manifest fails;
a pair author from another split is detected. There is also a Hypothesis property test of the
sampler and splitter invariants, adapter tests on hand-written synthetic ConvoKit and
StyleEmbeddingData files (`tests/w1_f_data/samples/`) and generated larger ones,
and a no-text-in-outputs check.

## Decisions
- Duplicates are dropped before splitting (first copy by message_id is kept), so
  the cross-split check is an independent assertion, not the mechanism.
- Low-text authors (including authors left with 0 messages) are excluded from splits.
- `CorporaIndex.corpora` holds the A/B corpora of every sampled pair
  (`corpus_id = <pair_id>/A|B`), because `Corpus` requires an author slot.
- Length-matched negatives use `PairDifficulty="random"`. The pair manifest's
  `stratum` keeps the distinction (no schema change).
- Reddit usernames are kept as `author_id` inside `data/`. They are not pseudonymized.
- `datasketch` has no type stubs. I used a local `# type: ignore[import-untyped]` because root pyproject is not mine.

## Schema requests (not applied)
1. Add `"length_matched"` to `PairDifficulty`, or add a `stratum` field to `Pair`.
2. Clarify what `CorporaIndex.corpora` should hold (pair sides vs. per-author corpora).
3. Consider promoting `SplitManifest`/`PairManifest` to `textstyle_core.schemas`, since W2-A consumes them.

## Known limits
- The audit loads all messages into memory (fine for 6–10 small subreddits; not streaming).
  MinHash costs about 1 ms per message.
- The bot filter is a name heuristic. Near-dup detection skips very short texts
  (< 10 shingles), which only get the exact-match check.
- The ConvoKit and StyleEmbeddingData parsers are built from documentation only.
  Header spellings and fields must be confirmed on the first approved download.
- Real-data manifests wait for the dataset-card gate.
- The cross-topic positive split is greedy over topics and records a shortfall when it can't fit.

## Additions for W2-B (2026-11-23)
- New stratum `negative_same_conversation` (sampler version 2; `PairDifficulty` gains
  `same_conversation`). Both sides are drawn only from conversations both authors posted in,
  which is the strongest topic control (docs/references/wegmann2022.md). It is appended
  after the existing strata, so pairs from earlier strata are unchanged for a given seed.
  Shortfalls are recorded as usual.
- ConvoKit adapter: optional `date_range: {from, to}` (from inclusive, to exclusive, UTC).
  It filters while streaming, before the audit, to bound memory. Utterances without a
  timestamp are dropped when a range is set, and are counted in the read warnings.

## Enron adapter and fixes (2026-11-23)
- `enron_email` adapter: sent folders only, kept when From = the mailbox owner's most
  frequent address, quoted and forwarded blocks stripped (Outlook, Lotus, inline headers,
  `>`), thread = normalized subject. Gated by its dataset card (approved 2026-11-23).
- Splitter bug fixed: independent rounding of val and test could overshoot the author count
  (e.g. 0/0.5/0.5 with an odd count) and raise. The excess now comes out of test. This only
  triggers on overflow, so earlier splits are unchanged (regression test: 1336 authors →
  936/200/200).
- New opt-in stratum `positive_random` (difficulty `positive_random`) for corpora without
  topic labels. It is not in the default STRATA, so existing pair manifests are unchanged.
- First Enron build: 148 mailboxes, 123 eligible, split 0/62/61. 627 val pairs, including
  88 same-conversation negatives at k=10 (via shared subject threads).

## NUS SMS adapter and audit option (2026-11-24)
- `nus_sms_corpus` adapter for the 2015.03.09 English XML release (CC BY 4.0). The file was
  taken from the corpus author's GitHub (kite1988), and its MD5 matches the official
  ScholarBank@NUS checksum `8b3e0d6496fbb5d9925df4a4d6a43178`. ScholarBank downloads need
  a login.
- The release **reuses message ids** across collection batches (10,117 ids appear twice, always
  with different senders and texts), so message_id = id + hashed sender. The first version
  wrongly dropped those 10k messages as duplicates; the bug was caught by inspecting counts.
- New `AuditConfig.exact_dup_min_chars` (default 0 = old behaviour, so existing datasets are
  byte-identical; synthetic pair hash checked). Texts shorter than it are exempt from exact
  AND near-duplicate removal, so independent short replies ("ok") from different people are
  kept. NUS uses 20.
- NUS build: 343 senders, 94 eligible (47 val / 47 test), 3,824 val pairs.
