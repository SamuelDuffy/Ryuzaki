"""X10b tidy-up of local-model rewrites (synthetic strings only)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "x10b", Path(__file__).resolve().parents[2] / "scripts" / "x10b_aiwriting.py"
)
assert _spec is not None and _spec.loader is not None
x10b = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(x10b)


def test_tidy_removes_assistant_artifacts() -> None:
    raw = (
        "Sure, here's a polished version:\n"
        "Subject: Meeting tomorrow\n\n"
        "Hi [Recipient's Name],\n\n**Please** confirm by noon.\n\nBest,\n[Your Name]"
    )
    text, edits = x10b.tidy_rewrite(raw)
    assert text == "Hi ,\n\nPlease confirm by noon.\n\nBest,"
    assert set(edits) == {"preamble", "subject", "placeholder", "markdown"}


def test_tidy_leaves_ordinary_text_alone() -> None:
    raw = "Okay with me. The subject: pricing [see attachment] stays open."
    text, edits = x10b.tidy_rewrite(raw)
    assert (text, edits) == (raw, [])
    assert x10b.tidy_rewrite('"quoted reply"') == ("quoted reply", ["quotes"])
