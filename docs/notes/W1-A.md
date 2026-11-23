# W1-A — Synthetic fixtures

## Built
- `textstyle_core.fixtures`: deterministic generator of 40 fictional personas
  with controllable style traits (casing, terminal punctuation, emoji rate,
  abbreviation rate, mean message length, filler-word rate). They write on 8
  shared topics (cooking, gaming, hiking, movies, music, pets, weather, work).
- Regenerate: `uv run python -m textstyle_core.fixtures --out tests/fixtures/synthetic_only --seed 0`
- `tests/fixtures/synthetic_only/`:
  - `personas.json`: persona traits (the ground truth for style).
  - `messages.jsonl`: 1920 canonical `Message` records (6 per persona per topic).
  - `chats/conv_<topic>_<group>.{txt,json}`: 80 multi-speaker chats with 4 personas each.
    TXT format is `[YYYY-MM-DD HH:MM:SS] Speaker: text`. JSON is an array of
    `{speaker, content, timestamp, conversation_id}` (outline 06.1).
  - `edge_cases/`: empty, emoji-only, quotes/forwards, bot/system/media/deleted
    lines, mixed language, BOM+CRLF, near-identical speaker names, multiline and
    colons in JSON. `edge_cases/README.md` states the expected parser behaviour for each.
  - `MANIFEST.json`: generator version, seed and counts.

## Decisions
- Seeded `random.Random` per stage, a fixed base timestamp and fixed JSON key
  order. Output is byte-identical for a given seed, and a test checks the
  committed files against a fresh regeneration.
- Abbreviations replace whole words only (`\b` boundaries).
- Persona names are built from made-up syllables, so they aren't real people.

## Known limits
- Text comes from templates, so topic vocabulary is small and shared. Same-topic
  negatives are easy to tell apart by style but carry little content signal.
  These fixtures suit plumbing and tests, not benchmark numbers.
- English only, apart from the mixed-language edge case.
