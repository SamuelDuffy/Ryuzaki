# Kumar, Cheng, Leskovec & Subrahmanian (2017), "An Army of Me: Sockpuppets in Online Discussion Communities"

WWW 2017; arXiv:1703.07355. **Digest from the abstract only** (read 2026-11-25). Dataset
construction, counts and detection metrics are in the full paper and are NOT yet read. Do not
cite numbers from here.

## Findings (per abstract)
- Nine online discussion communities.
- Sockpuppets start fewer discussions, write shorter posts, and use more first-person
  pronouns ("I").
- Their ego-networks are more clustered.
- **Pairs of sockpuppets run by one person are more likely than ordinary pairs to post in the
  same discussion at the same time.**
- Sockpuppet pairs vary on two axes: *deceptiveness* (pretending to be different people) and
  *supportiveness* (backing each other's arguments).
- The authors predict whether two accounts share an operator.

## What it changes for our plan (`docs/backlog/behavioural-evidence.md`)
- **It corrects an assumption.** The plan described sockpuppets as typically *alternating*
  (low co-activity). This paper reports the opposite tendency for same-discussion, same-time
  posting.
  - Our `coactive_rate` and `switch_gap_log` features are direction-free inputs to a fitted
    model, so the code is unaffected.
  - But the plan text and any hand-written rules must not assume a direction.
- **Thread co-presence and supportiveness** (P2 interaction) are directly supported as
  signals.
- Short posts and first-person usage overlap with style features, so they are a dependence
  risk when combining with the style LR (P5).
- **Ubuntu nick variants are a different phenomenon** (reconnect collisions, rarely
  concurrent). This is a further reason they are only weak stand-ins for deliberate
  sockpuppets.

## To do
- Read the full paper: data construction (how sockpuppets were identified, e.g. shared IP
  plus activity), pair-prediction features and metrics, and data availability.
