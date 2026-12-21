"""Phase 10 enrollment checks: the port in ryuzaki_core.cross_platform against the research
lane's own `validate` (experiments/forensic_research/cross_platform/enrollment.py, Codex).

The research code is not on main. The parity cases run when it is present, under
`experiments/forensic_research` in this checkout or at `$RYUZAKI_RESEARCH_DIR`; the checks of
the port alone always run. The research `validate` stops at its first failure; the port lists
every problem, so parity is: the research code raises exactly when the port finds a problem,
and its message names the first problem the port lists. The research planning number (150 per
truth and direction cell) is compared with its `planning()` output. Synthetic rows only.
"""

from __future__ import annotations

import importlib.util
import os
from dataclasses import fields
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from ryuzaki_core import cross_platform as core
from ryuzaki_core.schemas.cross_platform import EnrollmentSpecimen

ROOT = Path(__file__).resolve().parents[1]
_DIR = Path(os.environ.get("RYUZAKI_RESEARCH_DIR", ROOT / "experiments" / "forensic_research"))
_SRC = _DIR / "cross_platform" / "enrollment.py"

# The research module's message for each problem the port reports.
MESSAGE = {
    "consent_not_declared": "verification",
    "linkage_not_declared": "verification",
    "previously_scored_in_final": "previously scored",
    "insufficient_messages": "enough eligible messages",
    "group_crosses_splits": "crosses splits",
}


def _research() -> ModuleType | None:
    if not _SRC.is_file():
        return None
    spec = importlib.util.spec_from_file_location("codex_cross_platform_enrollment", _SRC)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _row(n: int = 0, **changes: Any) -> dict[str, Any]:
    row = {
        "author_key": "a",
        "platform": "discord",
        "writing_register": "chat",
        "date": "2000-01-01",
        "consent_declared": True,
        "linkage_declared": True,
        "previously_scored": False,
        "split": "dev",
        "thread_group": "x",
        "source_family": "s",
        "copy_family": "c",
        "n_messages": 10,
    }
    return {**row, "specimen_id": f"{n:032x}", "added_seq": n, **changes}


# The research lane's own test cases (test_enrollment.py), plus one per remaining rule.
CASES: list[list[dict[str, Any]]] = [
    [_row(0)],
    [_row(0), _row(1, platform="telegram", split="final")],
    [_row(0, linkage_declared=False)],
    [_row(0, consent_declared=False)],
    [_row(0, split="final", previously_scored=True)],
    [_row(0, split="dev", previously_scored=True)],
    [_row(0), _row(1, author_key="b", platform="telegram", split="final", source_family="new")],
    [_row(0, n_messages=9)],
    [
        _row(0),
        _row(
            1,
            author_key="b",
            platform="telegram",
            thread_group="y",
            source_family="t",
            copy_family="d",
        ),
    ],
    [_row(0), _row(1, author_key="b", thread_group="y", source_family="t", split="cal")],
]


def _specimens(rows: list[dict[str, Any]]) -> list[EnrollmentSpecimen]:
    return [EnrollmentSpecimen.model_validate(r) for r in rows]


def test_port_rules() -> None:
    got = [core.specimen_problems(_specimens(rows)) for rows in CASES]
    firsts = [next((p[0] for p in g.values() if p), None) for g in got]
    assert firsts == [
        None,
        "group_crosses_splits",
        "linkage_not_declared",
        "consent_not_declared",
        "previously_scored_in_final",
        None,
        "group_crosses_splits",
        "insufficient_messages",
        None,
        "group_crosses_splits",
    ]
    assert core.PLANNING_FLOOR == 150 and core.MINIMUM_MESSAGES == 10


@pytest.mark.skipif(_research() is None, reason="research code not in this checkout")
def test_parity_with_research_validate() -> None:
    mod = _research()
    assert mod is not None
    names = [f.name for f in fields(mod.Specimen)]
    for rows in CASES:
        research_rows = [
            mod.Specimen(
                **{
                    k: r[k]
                    for k in names
                    if k not in ("consent_verified", "identity_verified", "register")
                },
                register=r["writing_register"],
                consent_verified=r["consent_declared"],
                identity_verified=r["linkage_declared"],
            )
            for r in rows
        ]
        port = core.specimen_problems(_specimens(rows), mod_minimum(mod))
        first = next((p[0] for p in port.values() if p), None)
        try:
            mod.validate(research_rows, ("discord", "telegram"))
        except ValueError as e:
            assert first is not None, (rows, str(e))
            assert MESSAGE[first] in str(e), (first, str(e))
        else:
            assert first is None, (rows, port)
    plan = mod.planning()
    assert plan["proposed_floor_per_direction_and_truth_cell"] == core.PLANNING_FLOOR


def mod_minimum(mod: ModuleType) -> int:
    """The research `validate` default for `minimum_messages`."""
    default: int = mod.validate.__defaults__[0]
    assert default == core.MINIMUM_MESSAGES
    return default
