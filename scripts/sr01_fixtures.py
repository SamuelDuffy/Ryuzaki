"""Write the SR01 v1.0 development fixtures (SYNTHETIC ONLY).

    uv run --frozen --offline python scripts/sr01_fixtures.py

- data/sr01/development/runtime/<family>.json     what a search runtime may read (gitignored)
- data/sr01/development/evaluator/<family>.json   evaluator-only truth, kept apart (gitignored)
- artifacts/runs/sr01_dev_fixtures-<split8>/manifest.json   split, hashes and counts (no text)

Only development families are written: the sealed evaluation is built independently. These
fixtures test contracts; they are not retrieval effectiveness evidence.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from ryuzaki_eval.retrieval.sr01_fixtures import build_development

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--data", type=Path, default=ROOT / "data" / "sr01" / "development")
    ap.add_argument("--runs", type=Path, default=ROOT / "artifacts" / "runs")
    args = ap.parse_args()
    _, dev, manifest = build_development()
    for part in ("runtime", "evaluator"):
        (args.data / part).mkdir(parents=True, exist_ok=True)
    for fx in dev:
        fid = fx.runtime["family_id"]
        (args.data / "runtime" / f"{fid}.json").write_text(json.dumps(fx.runtime, indent=1))
        (args.data / "evaluator" / f"{fid}.json").write_text(json.dumps(fx.evaluator, indent=1))
    run = args.runs / f"sr01_dev_fixtures-{manifest['split_sha256'][:8]}"
    run.mkdir(parents=True, exist_ok=True)
    (run / "manifest.json").write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n")
    print(f"{len(dev)} development families validated; manifest {run.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
