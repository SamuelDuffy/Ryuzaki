# Research tab: plain-language study catalogue

## Built
- `apps/web/lib/researchCatalog.ts`: one entry per study (code, title, what it asked, why it
  mattered, write-up path), matched to run ids by prefix. Every one of the 104 runs maps to a study.
- Research workbench: study cards grouped as "How the app's model was built", "Stress tests",
  "Newer candidates" and "Tooling checks"; a folded key for run-name parts and model codes
  (E0–E4); a Study column and filter on the run table (a card's run count filters to it). Each run
  page shows its study at the top.

## Decisions
- Descriptions say what was asked, not results: every number still comes from the run's files
  (rule 3). The two qualitative lines (R0 picked LUAR; X2 neural models carried over to email)
  follow the notes and the deployed choice.
- Written from experiments/notes and docs/notes; new studies need a catalogue entry, or they
  show "unavailable" in the Study column.

## Known limits
- Analyses (artifacts/analyses) and paired comparisons are not yet described.
