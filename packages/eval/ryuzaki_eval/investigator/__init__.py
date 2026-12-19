"""Release-gate harness for agent-assisted investigation (lane AI-2, EXPERIMENTAL).

Synthetic case families with held-out answer keys (`families`), the snapshot an agent's
citations must resolve in (`snapshot`), a three-part draft scorer (`scorer`), and the
grouped-by-family report and predeclared release gate (`report`). Nothing here is fitted:
the review budget and every gate threshold come from the frozen config `release_gate.yaml`.
"""
