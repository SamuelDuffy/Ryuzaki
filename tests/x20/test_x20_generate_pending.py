"""X20 generation bookkeeping: resumable job counting (synthetic jobs, no model)."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "x20_generate", Path(__file__).resolve().parents[2] / "scripts" / "x20_generate.py"
)
assert _spec is not None and _spec.loader is not None
gen = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gen)


def test_pending_skips_done_generations(tmp_path: Path) -> None:
    jobs = [
        {"job": "p0s0g", "examples": ["x"], "text": "y", "n": 1, "greedy": True},
        {"job": "p0s0r1", "examples": ["x"], "text": "y", "n": 8, "greedy": False},
    ]
    (tmp_path / "jobs_r1.jsonl").write_text("".join(json.dumps(j) + "\n" for j in jobs))
    _, todo, done = gen.pending(tmp_path, 1)
    assert (len(todo), done) == (9, 0)
    (tmp_path / "cands_r1.jsonl").write_text(
        "".join(json.dumps({"job": "p0s0r1", "i": i, "text": "z"}) + "\n" for i in range(5))
    )
    _, todo, done = gen.pending(tmp_path, 1)
    assert (len(todo), done) == (4, 5)
    assert {(j["job"], i) for j, i in todo} == {("p0s0g", 0), *(("p0s0r1", i) for i in (5, 6, 7))}
