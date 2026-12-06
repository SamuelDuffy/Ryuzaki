"""dirty_tree ignores run outputs under artifacts/ but sees code changes."""

from __future__ import annotations

import subprocess
from pathlib import Path

from textstyle_eval.runner.run import _dirty_tree


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


def test_dirty_tree_ignores_artifacts(tmp_path: Path) -> None:
    _git(tmp_path, "init", "-q")
    (tmp_path / "code.py").write_text("x = 1\n")
    _git(tmp_path, "add", "code.py")
    _git(tmp_path, "-c", "user.email=t@example.org", "-c", "user.name=t", "commit", "-qm", "c")
    assert _dirty_tree(tmp_path) is False
    (tmp_path / "artifacts" / "runs" / "r1").mkdir(parents=True)
    (tmp_path / "artifacts" / "runs" / "r1" / "metrics.json").write_text("{}")
    assert _dirty_tree(tmp_path) is False  # a run's own output is not dirt
    (tmp_path / "code.py").write_text("x = 2\n")
    assert _dirty_tree(tmp_path) is True
