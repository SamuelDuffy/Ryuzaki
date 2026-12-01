# community-slices (backlog community-homogeneity, step 1)

**Built:** `scripts/community_slices.py`, which reads existing val-split predictions, assigns
each different-author pair a cell (same community; other community, same topic; other community,
other topic; mixed) from its own messages' metadata, and reports AUC, FPR at the run's val
5%-FPR threshold, and TPR@5% per cell. It also reports same-minus-other contrasts with joint
author-grouped bootstrap CIs. Output: `artifacts/analyses/community_slices-<hash>/report.json`.
Tests: `tests/community_slices/` (synthetic only).

**Decisions:** refuses any run whose `eval_split` is not `val`; checks the run's pair-manifest
hash; nothing is fitted; a cell needs at least 20 distinct negative authors and 20 negative pairs.
ASF list membership comes from the adapter's message-ID hash over the parse cache (IDs only).
IRC, Enron and NUS SMS can't be split by community, so they get no numbers.

**Results and limits:** `experiments/notes/community-slices.md`.
