"""Verify run directories: checksums and every metric recomputed from predictions.

uv run python scripts/verify_artifacts.py artifacts/runs/<run_id> [...]
Exit code 1 if any run fails.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from textstyle_eval.artifacts import verify_run


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("run_dirs", type=Path, nargs="+")
    args = ap.parse_args()
    failed = 0
    for d in args.run_dirs:
        problems = verify_run(d)
        print(f"{'OK  ' if not problems else 'FAIL'} {d}")
        for p in problems:
            print(f"     - {p}")
        failed += bool(problems)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
