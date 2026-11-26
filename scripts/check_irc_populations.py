"""Safety check for the large-size IRC work (W5): run before any big/fresh IRC run.

    uv run python scripts/check_irc_populations.py

1. ubuntu_irc_big.yaml must assign every nick to the same split as ubuntu_irc.yaml (the sealed
   test authors stay test; no test author leaks into train/val).
2. ubuntu_irc_fresh.yaml's nicks must share no nick with either >= 200-line build (a fresh,
   never-evaluated test population).
Prints counts only; exits non-zero on any violation.
"""

from __future__ import annotations

import sys
from pathlib import Path

from textstyle_eval.runner.run import _build_dataset

C = Path("packages/eval/textstyle_eval/datasets/configs")


def _split(cfg: str) -> dict[str, str]:
    _, built = _build_dataset(C / cfg, Path("."))
    return {m.author_id: str(m.split) for m in built.messages}


def main() -> int:
    orig, big, fresh = (
        _split("ubuntu_irc.yaml"),
        _split("ubuntu_irc_big.yaml"),
        _split("ubuntu_irc_fresh.yaml"),
    )
    same = sum(orig.get(a) == s for a, s in big.items())
    ok1 = same == len(big) == len(orig)
    overlap = set(fresh) & (set(orig) | set(big))
    ok2 = not overlap and set(fresh.values()) == {"test"}
    v1, v2 = "OK" if ok1 else "FAIL", "OK" if ok2 else "FAIL"
    print(f"big vs original split agreement: {same}/{len(big)} (original {len(orig)}) -> {v1}")
    print(f"fresh nicks: {len(fresh)}; overlap with >=200-line builds: {len(overlap)}")
    print(f"fresh splits {sorted(set(fresh.values()))} -> {v2}")
    return 0 if ok1 and ok2 else 1


if __name__ == "__main__":
    sys.exit(main())
