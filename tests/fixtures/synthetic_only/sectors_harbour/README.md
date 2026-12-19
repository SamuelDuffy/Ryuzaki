# sectors_harbour (synthetic only)

BT05 oracle: invented carrier event records (E1, local Europe/London time) and an invented dated
site/sector inventory (E2, UTC). Nothing comes from a carrier, a dataset or a real case.
Regenerate with `uv run python scripts/make_sectors_harbour.py`.

- `E1-carrier-events.csv`, `E2-site-inventory.csv`: the only files the examiner-facing import reads.
- `declarations.json`: how each file is read (examiner input, not truth).
- `truth.json`: the staged expected verdict and reason per record (only tests read it).
