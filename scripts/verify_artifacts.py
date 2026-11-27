"""Verify run directories: checksums and every metric recomputed from predictions.

Where predictions.parquet is absent (prediction files stay local; git ignores them), the run is
reported PARTIAL: the other files are checked against checksums.sha256, and the recorded hash
of the predictions is printed so anyone who holds the file can check it.

uv run python scripts/verify_artifacts.py artifacts/runs/<run_id> [...]
Exit code 1 if any run fails.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from textstyle_eval.artifacts import verify_run
from textstyle_eval.artifacts.verify import PREDICTIONS, verify_without_predictions


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("run_dirs", type=Path, nargs="+")
    args = ap.parse_args()
    failed = 0
    for d in args.run_dirs:
        if not (d / PREDICTIONS).exists() and (d / "manifest.json").exists():
            # Prediction files stay local (derived from limited-licence datasets).
            problems, digest = verify_without_predictions(d)
            tag = "PARTIAL" if not problems else "FAIL"
            print(f"{tag} {d}")
            if not problems:
                print(
                    "     - every other file matches checksums.sha256; metrics NOT recomputed: "
                    f"{PREDICTIONS} is not in this checkout (recorded sha256 {digest})"
                )
            for p in problems:
                print(f"     - {p}")
            failed += bool(problems)
            continue
        problems = verify_run(d)
        print(f"{'OK  ' if not problems else 'FAIL'} {d}")
        for p in problems:
            print(f"     - {p}")
        failed += bool(problems)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
