"""W3-A: fuse comparators, calibrate to log10 LRs, choose thresholds on the val calibration
half, evaluate on the val evaluation half. Test data is never touched.

uv run python scripts/run_fusion.py TRAIN_RUN VAL_RUN --comp E0 --comp E1 --comp E2 \
    --name w3a_enron --population "enron_email val calibration-half authors"
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from textstyle_eval.artifacts import verify_run
from textstyle_eval.fusion_run import run_fusion


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("train_run", type=Path)
    ap.add_argument("val_run", type=Path)
    ap.add_argument("--comp", action="append", required=True)
    ap.add_argument("--name", required=True)
    ap.add_argument("--population", required=True)
    ap.add_argument("--method", default="platt", choices=["platt", "isotonic"])
    ap.add_argument("--max-fpr", type=float, default=0.05)
    ap.add_argument("--max-fnr", type=float, default=0.05)
    ap.add_argument("--min-questioned", type=int, default=1)
    ap.add_argument(
        "--size-features",
        action="store_true",
        help="condition fusion/calibration on evidence quantity",
    )
    ap.add_argument(
        "--threshold-mode",
        default="pooled",
        choices=["pooled", "slice_max"],
        help="slice_max: one threshold pair meeting the targets in every gated-in "
        "known x questioned calibration cell (conservative)",
    )
    ap.add_argument(
        "--threshold-rank",
        default="empirical",
        choices=["empirical", "conformal", "conformal_authors"],
    )
    ap.add_argument(
        "--extra-cal-run",
        type=Path,
        action="append",
        default=[],
        help="additional non-test run whose pairs join the calibration half (repeatable)",
    )
    ap.add_argument(
        "--known-size",
        type=int,
        action="append",
        default=[],
        help="fit only on pairs with this known size (repeatable): a size band's own calibration",
    )
    ap.add_argument("--min-slice-neg", type=int, default=20)
    ap.add_argument("--min-slice-pos", type=int, default=20)
    ap.add_argument("--artifacts", type=Path, default=Path("artifacts"))
    args = ap.parse_args()
    out = run_fusion(
        args.train_run,
        args.val_run,
        args.comp,
        args.artifacts,
        name=args.name,
        population=args.population,
        method=args.method,
        max_fpr=args.max_fpr,
        max_fnr=args.max_fnr,
        min_questioned=args.min_questioned,
        size_features=args.size_features,
        threshold_mode=args.threshold_mode,
        threshold_rank=args.threshold_rank,
        min_slice_neg=args.min_slice_neg,
        min_slice_pos=args.min_slice_pos,
        extra_cal_runs=args.extra_cal_run,
        known_sizes=args.known_size,
    )
    problems = verify_run(out)
    body = json.loads((out / "fusion.json").read_text())
    print(f"run_dir: {out}")
    print(
        json.dumps(
            {k: body[k] for k in ("fusion_coefficients", "calibration", "thresholds")}, indent=1
        )
    )
    for p in problems:
        print(f"VERIFY FAILED: {p}")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
