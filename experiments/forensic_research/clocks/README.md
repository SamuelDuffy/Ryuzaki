# BT01 synthetic clock reconciliation

The proof reconstructs reference time from pre-associated anchors in three simulated clock streams. Anchor readings have independent event IDs and bounded source and reference timing errors. Match by explicit clock segment to keep events after a reset separate.

For a positive affine slope, each anchor becomes two linear inequalities requiring the mapped source-time interval to intersect the reference interval. Optimize the target's lower and upper time limits over all feasible affine maps. The default is offset-only. Drift requires at least two separated anchors and a declared slope bound. Exclude the target and named held-out events from fitting. The ordering test uses strict separation of the marginal intervals with a floating-point tolerance. It is conservative if clocks have shared constraints.

```sh
.venv/bin/python -m experiments.forensic_research.clocks.proof
.venv/bin/python -m pytest -q experiments/forensic_research/clocks
```

The staged oracle covers all three held-out times. CCTV precedes the door record and its order relative to the alarm is ambiguous. A reset without anchors returns insufficient evidence. The tests also exercise contradictory constraints, duplicate anchor IDs, short drift support, and exclusion of injected target and holdout observations. See [aggregate results](results.json).

The fixture supplies timestamps and manually established event matches. Original CCTV or audio decoding, CSV import, anchor association, and automatic reset detection remain unimplemented. Bounds rely on the supplied error ranges and affine model. Use synthetic timing checks to demonstrate mechanics before testing any real evidence sources.
