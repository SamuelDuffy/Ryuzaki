# Edge-case fixtures (hand-written, synthetic)

| file | what a parser must do |
|---|---|
| empty.txt / empty.json | parse to zero messages, no crash |
| emoji_only.txt | keep messages; style features see emoji only |
| quotes_forwards.txt | `> ...` and `Forwarded message:` lines excluded as quote/forward |
| bot_and_system.txt | SYSTEM and `[bot]` lines excluded; `<Media omitted>` excluded as media; `This message was deleted` excluded as system |
| mixed_language.txt | messages kept; language counts show more than one language |
| bom_crlf.txt | BOM stripped, CRLF normalized; first speaker is exactly `Kavo Lenri` |
| near_identical_names.txt | `Rina Vell`, `Rina VeIl` (capital I) and `Rina  Vell` (two spaces) are listed as 3 distinct speakers; never merged automatically |
| multiline_and_colons.json | content keeps its newline and colons; whitespace-only content excluded as empty |
