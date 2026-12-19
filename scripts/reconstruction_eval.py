"""Phase 08 acceptance run: reconstruct the synthetic thread exports and print the scores.

    uv run python scripts/reconstruction_eval.py --split held_out [--out data/recon/held_out.json]

Development threads and held-out threads are disjoint (ryuzaki_eval.simulator.reconstruction).
The corruption parameters and rules are frozen there. Output is JSON (counts with each ratio);
nothing here is a calibrated or authorship result.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from ryuzaki_eval.simulator.reconstruction import (
    CORRUPTION,
    RULES,
    development_threads,
    held_out_threads,
    run,
)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--split", choices=("development", "held_out"), required=True)
    ap.add_argument("--out", type=Path)
    a = ap.parse_args()
    threads = development_threads() if a.split == "development" else held_out_threads()
    doc = {"split": a.split, "corruption": repr(CORRUPTION), "rules": RULES, **run(threads)}
    text = json.dumps(doc, indent=1, sort_keys=True, default=str)
    if a.out:
        a.out.parent.mkdir(parents=True, exist_ok=True)
        a.out.write_text(text + "\n")
    else:
        print(text)


if __name__ == "__main__":
    main()
