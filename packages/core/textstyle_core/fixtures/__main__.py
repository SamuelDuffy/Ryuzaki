"""python -m textstyle_core.fixtures --out tests/fixtures/synthetic_only --seed 0"""

import argparse
from pathlib import Path

from .generator import write_fixtures


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=Path("tests/fixtures/synthetic_only"))
    ap.add_argument("--seed", type=int, default=0)
    args = ap.parse_args()
    write_fixtures(args.out, args.seed)


if __name__ == "__main__":
    main()
