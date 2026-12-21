"""Phase 08 acceptance run: reconstruct the synthetic thread exports and print the scores.

    uv run python scripts/reconstruction_eval.py --split held_out [--platform telegram]
    uv run python scripts/reconstruction_eval.py --split held_out --run-dir artifacts/runs

Development threads and held-out threads are disjoint (ryuzaki_eval.simulator.reconstruction).
The corruption parameters and rules are frozen there. Output is JSON (counts with each ratio),
one entry per platform; nothing here is a calibrated or authorship result. `--run-dir` writes
`<run-dir>/reconstruction_platforms-<config digest>/<split>.json`.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from ryuzaki_core.reconstruction import RECONSTRUCTION_REVISION
from ryuzaki_eval.simulator.reconstruction import (
    CORRUPTION,
    PLATFORMS,
    RULES,
    SCENARIO,
    SCENARIO_VERSION,
    development_threads,
    held_out_threads,
    run,
)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--split", choices=("development", "held_out"), required=True)
    ap.add_argument("--platform", choices=(*PLATFORMS, "all"), default="all")
    ap.add_argument("--run-dir", type=Path)
    a = ap.parse_args()
    platforms = PLATFORMS if a.platform == "all" else (a.platform,)
    config = {
        "scenario": SCENARIO,
        "scenario_version": SCENARIO_VERSION,
        "reconstruction_revision": RECONSTRUCTION_REVISION,
        "corruption": repr(CORRUPTION),
        "rules": RULES,
        "platforms": list(platforms),
    }
    digest = hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()[:12]
    results = {}
    for p in platforms:
        threads = development_threads() if a.split == "development" else held_out_threads()
        results[p] = run(threads, p)
    doc = {"split": a.split, "config": config, "config_sha256_12": digest, "results": results}
    text = json.dumps(doc, indent=1, sort_keys=True, default=str)
    if a.run_dir:
        out = a.run_dir / f"reconstruction_platforms-{digest}" / f"{a.split}.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text + "\n")
        print(out)
    else:
        print(text)


if __name__ == "__main__":
    main()
