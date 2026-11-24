"""Run a benchmark from a YAML config.

uv run python scripts/run_benchmark.py experiments/configs/smoke_synthetic.yaml
"""

from __future__ import annotations

import argparse
from pathlib import Path

from textstyle_eval.artifacts import verify_run
from textstyle_eval.runner import load_run_config, run_benchmark


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("config", type=Path)
    ap.add_argument("--base-dir", type=Path, default=Path.cwd())
    ap.add_argument("--artifacts", type=Path, default=Path("artifacts"))
    ap.add_argument("--cache", type=Path, default=Path("data/cache/embeddings"))
    args = ap.parse_args()
    cfg = load_run_config(args.config)
    res = run_benchmark(
        cfg, base_dir=args.base_dir, artifacts_root=args.artifacts, cache_dir=args.cache
    )
    problems = verify_run(res.run_dir)
    print(f"run_id: {res.run_id}\nrun_dir: {res.run_dir}")
    for p in problems:
        print(f"VERIFY FAILED: {p}")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
