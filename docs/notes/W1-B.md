# W1-B — Parsing, normalization, windowing, quality gates

## What was built
- `textstyle_core.ingest`
  - `parse_txt_chat` (`[YYYY-MM-DD HH:MM:SS] Speaker: text`, continuation lines =
    multi-line messages), `parse_txt_single` (one message per non-blank line,
    caller-named speaker), `parse_json_chat` (`[{speaker, content, timestamp?,
    conversation_id?}]`), `parse(data, fmt, ...)` dispatcher -> `ParseResult` of
    `RawMessage` (all speakers).
  - `decode_input`: size cap, UTF-8 (BOM stripped) or UTF-16-with-BOM only, NUL
    bytes rejected. `ParseConfig(max_bytes, max_messages)`.
  - `list_speakers` (exact names, first-appearance order, counts) and
    `select_speaker(parsed, speakers, author_id, platform)` -> eligible `Message`s of
    exactly the named speaker(s) plus `excluded_reason_counts`.
  - `prepare_corpus(...)` -> `PreparedCorpus` (Corpus in "style" or "masked" view,
    windows, `QualityReport`, `CorpusStats`, mask counts); `mask_messages`.
- `textstyle_core.normalize`: `style_view` (BOM, CRLF/CR -> LF, NFC; nothing else),
  `mask_sensitive` (URL/EMAIL/HANDLE/PHONE/ID/NAME typed placeholders + counts),
  `classify` eligibility with reasons system/bot/quote/forward/empty/media.
- `textstyle_core.windows`: tokenizer `regex-v1`, `build_windows` (non-overlapping,
  whole messages, closest-to-K rule, long-message cap, short-tail drop).
- `textstyle_core.quality`: `corpus_stats` (order-independent bag statistics),
  `detect_language` heuristic, `assess_quality` -> `QualityReport` with warning
  codes from outline 06.7 plus `too_few_tokens` / `too_few_windows`.

## Decisions
- **Speakers are never merged.** Exact string identity only; `Rina Vell`,
  `Rina VeIl`, `Rina  Vell` are 3 speakers. Merging = selecting several names
  explicitly. Property test (hypothesis, TXT and JSON, near-identical name
  variants): speaker B's text never appears in A's corpus.
- **Deleted notices are `system`**, per `edge_cases/README.md` (the reason set has
  no separate `deleted` code).
- **Partial quotes**: if all non-blank lines start with `>` the message is excluded
  as `quote`; if only some do, the quoted lines are removed (not authored) and the
  message is kept and counted towards the `mostly_quotes` warning.
- **Tokenizer `regex-v1`**: word runs (`\w+` with internal apostrophes) or single
  non-space symbol code points; ZWJ / U+FE0F are not tokens. Not an encoder
  tokenizer; encoders apply their own truncation.
- **Windows**: close the current window if it has >= K tokens or if adding the next
  message would overshoot K more than it currently undershoots (so multi-message
  windows are <= 2K). Messages longer than `max_message_tokens` count as the cap
  and are reported as capped; consumers truncate with `truncate_to_tokens`. A final
  window under `min_window_fraction * K` is dropped and reported. Defaults
  K=128, cap=512, fraction=0.5 are provisional experiment parameters.
- **Both views share windows**: windows and quality stats are computed on the style
  view, so masked and style corpora have identical message IDs and windows.
- **Thresholds are config** (`QualityConfig`): min_messages=20, min_tokens=256,
  min_windows=2, max_quote_fraction=0.5, max_one_word_fraction=0.5,
  max_duplicate_fraction=0.3, min_language_share=0.1. These are provisional
  usability defaults, not derived from any accuracy result; replace with
  validation-selected values. `blocking_warnings` (default: the three size
  warnings) decide `sufficient`; others are advisory.
- `warnings` holds stable codes; `WARNING_TEXT` maps them to user-facing text.
- TXT timestamps have no zone and are taken as UTC; a TXT file is one conversation
  (`conversation_id = source_id`).
- Errors contain positions/counts only, never content or speaker names (tested).

## Known limits
- Language ID is a stopword heuristic for en/es/fr/de/pt/it/nl plus non-Latin
  script tags (`und-cyrillic`, ...); short messages are mostly `und`. Only for
  warnings.
- Masking is regex based: misses street addresses and personal names not supplied
  as `known_names`; bare 9+ digit phone numbers are masked as `<ID>`. Placeholders
  add `<`/`>`, so compute punctuation features on the style view.
- TXT speaker names cannot contain `": "`; a continuation line that happens to look
  like a header is parsed as a new message.
- Window metadata (conversation / time span per window) is not stored: the shared
  `Window` schema has no fields for it. Windows can span conversation boundaries.
- No WhatsApp/Discord/CSV formats (V1 per outline 06.1). No templated-bot
  detection beyond exact/folded duplicates.

## Schema change requests (not made)
- Optional: `Window` could carry `n_messages`, `conversation_ids` and time span
  (outline 06.6 "track ... metadata"); currently derivable from `message_ids`.
- Optional: `QualityReport` could carry `n_total_messages`, `unique_words`,
  `n_conversations`, `time_span_seconds` (outline 06.5 tracking list); these are
  available today in `CorpusStats` returned alongside it.
