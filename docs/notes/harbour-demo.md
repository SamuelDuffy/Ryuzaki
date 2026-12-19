# harbour-demo

Built: a deterministic synthetic demonstration case (`scripts/make_harbour_demo.py` ->
`tests/fixtures/synthetic_only/harbour_demo/`, six exhibits across the Discord, Telegram, mbox,
WhatsApp and mapped-CSV importers), `scripts/seed_demo_case.py` (creates the case through the
API; the walkthrough test uses the same function), `tests/w1_g_api/test_harbour_demo.py`
(timeline, drilldowns, heatmap, event windows, latency, communications, style change and export
checked against fixture-derived oracles, plus a no-text check on every payload and log) and
`docs/demo/harbour-dispatch.md`.

Decisions: the pinned `harbour_dispatch` and `harbour_stream` fixtures are untouched. File ids
are E1-E6 because the API pins `^E[1-9][0-9]{0,3}$`. E6 reuses `make_harbour_stream.profile_message`
so the style-change construction is the one already validated. Expected values come from the
generator or the fixture files, never from the API.

Known limits: the text-reuse passages are only checked in the files (the module lands
separately). The web UI wiring of the newer modules is not part of this change.
