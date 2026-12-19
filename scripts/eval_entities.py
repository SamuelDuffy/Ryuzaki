"""Span quality of the mention extractor on the frozen held-out annotation set (synthetic).

    uv run python scripts/eval_entities.py
    # -> tests/fixtures/synthetic_only/entities/eval-heldout.json

Deterministic: the same extractor version and set give the same bytes, and
`tests/test_entities_core.py` checks the committed file against a fresh run. Counts carry their
denominators; intervals are Wilson 95%. The set is small and written by the same author as the
extractor, so the numbers describe this set only.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ryuzaki_core.entities import evaluate

ROOT = Path(__file__).resolve().parents[1]
DIR = ROOT / "tests" / "fixtures" / "synthetic_only" / "entities"


def run() -> dict[str, Any]:
    data = json.loads((DIR / "annotations-heldout.json").read_text(encoding="utf-8"))
    return {"set": "annotations-heldout.json", "synthetic_only": True, **evaluate(data["messages"])}


def main() -> int:
    out = DIR / "eval-heldout.json"
    out.write_text(json.dumps(run(), ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
