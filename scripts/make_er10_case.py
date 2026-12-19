"""ER10 ground-truth simulator CLI (SYNTHETIC ONLY, deterministic: seeded, no clock, no network).

    uv run python scripts/make_er10_case.py --seed 7 --out data/er10/seed7
    # -> data/er10/seed7/examiner_export/   importable exhibits + case_export.json (no labels)
    # -> data/er10/seed7/evaluation/manifest.json   hidden ground truth (never import this)

Same seed and settings give byte-identical output. See docs/notes/ER10.md.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from textstyle_eval.simulator import SimulatorSettings, write_case


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--messages-per-account", type=int, default=24)
    ap.add_argument("--n-shared", type=int, default=10, help="X1 messages re-exported as X3")
    ap.add_argument("--no-context", action="store_true", help="omit the optional context release")
    args = ap.parse_args()
    paths = write_case(
        args.out,
        SimulatorSettings(
            seed=args.seed,
            messages_per_account=args.messages_per_account,
            n_shared=args.n_shared,
            include_context=not args.no_context,
        ),
    )
    print(f"examiner export: {paths['export']}")
    print(f"evaluation manifest: {paths['manifest']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
