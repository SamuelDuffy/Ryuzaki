"""Paired comparison (CLAUDE.md rule 8) of comparators on identical pairs.

uv run python scripts/compare_runs.py --pair E2:E0 --pair E2:E3 RUN_DIR_A RUN_DIR_B
Writes artifacts/comparisons/<id>/ and prints the verdict for the primary slices.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from textstyle_eval.artifacts.compare import verify_comparison, write_comparison


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("run_dirs", type=Path, nargs="+")
    ap.add_argument("--pair", action="append", required=True, help="A:B comparator ids")
    ap.add_argument("--artifacts", type=Path, default=Path("artifacts"))
    ap.add_argument("--n-resamples", type=int, default=1000)
    ap.add_argument("--seed", type=int, default=0)
    args = ap.parse_args()
    pairs = [tuple(p.split(":", 1)) for p in args.pair]
    out = write_comparison(
        args.run_dirs, pairs, args.artifacts, n_resamples=args.n_resamples, seed=args.seed
    )
    problems = verify_comparison(out, args.artifacts / "runs")
    body = json.loads((out / "comparison.json").read_text())
    print(f"comparison: {out}")
    for r in body["results"]:
        s = r["record"]["slice"]
        if r["key"] == "tpr_at_fpr_0p05" and "same_" in s and not s.startswith("mps=all"):
            rec = r["record"]
            ci = (
                ""
                if rec["ci_lower"] is None
                else f" [{rec['ci_lower']:.3f}, {rec['ci_upper']:.3f}]"
            )
            val = "—" if rec["value"] is None else f"{rec['value']:+.3f}"
            print(f"{r['a']} - {r['b']}  {s:38s} {val}{ci}  {r['verdict']}")
    for p in problems:
        print(f"VERIFY FAILED: {p}")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
