"""Writes the synthetic rule-matching fixture (gap 13). Every event, host, user and marker is
invented; the rules (sigma-profile.yaml, yara-profile.yaml) are written for this fixture only
(no third-party rule pack is committed).

    uv run python tests/fixtures/synthetic_only/rule_match/make_rule_match_fixture.py
"""

from __future__ import annotations

import json
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _event(n: int, image: str, cmd: str, parent: str) -> dict[str, object]:
    return {
        "UtcTime": f"2026-03-01 10:{n:02d}:00.000",
        "EventID": 1,
        "Computer": "synthetic-host-01",
        "ProcessId": 4000 + n,
        "Image": image,
        "CommandLine": cmd,
        "User": "SYNTH\\examiner-fixture",
        "ParentImage": parent,
        "ParentProcessId": 3000 + n,
    }


def main() -> None:
    events = [
        # Known benign match: a synthetic tool launch rule 0 (and the YARA marker) matches.
        _event(
            0,
            "C:\\Synthetic\\synthetic-notepad.exe",
            "synthetic-notepad.exe RYZ-SYNTH-BENIGN readme.txt",
            "C:\\Synthetic\\synthetic-shell.exe",
        ),
        # Near miss for rule 1: "-EncodedSynt" lacks the final "h" the rule requires.
        _event(
            1,
            "C:\\Synthetic\\synthetic-runner.exe",
            "synthetic-runner.exe -EncodedSynt RYZ-SYNTH-PAYLOAD",
            "C:\\Synthetic\\synthetic-shell.exe",
        ),
        # In rule 4's selection, but its filter excludes it (`not filter`).
        _event(
            2,
            "C:\\Synthetic\\synthetic-updater.exe",
            "synthetic-updater.exe --check",
            "C:\\Synthetic\\synthetic-service.exe",
        ),
        # Matches rule 4 (`1 of sel_* and not filter`), case-insensitively.
        _event(
            3,
            "C:\\Synthetic\\SYNTHETIC-UPDATER.EXE",
            "synthetic-updater.exe --install",
            "C:\\Synthetic\\synthetic-shell.exe",
        ),
    ]
    lines = [json.dumps(e, sort_keys=True) for e in events]
    (HERE / "E1-process-events.jsonl").write_text("\n".join(lines) + "\n\n")
    big = [
        json.dumps(_event(i, "C:\\Synthetic\\synthetic-loop.exe", f"loop {i}", "x"), sort_keys=True)
        for i in range(40)
    ]
    (HERE / "E3-process-events-large.jsonl").write_text("\n".join(big) + "\n")
    (HERE / "E2-notes.txt").write_text(
        "Synthetic notes for the rule fixture.\n"
        "Marker line: RYZ-SYNTH-BENIGN appears here once.\n"
        "Near miss line: RYZ-NEAP is one byte away from the near-miss rule.\n"
        "Second marker: ryz-synth-benign (lowercase; the YARA rule is nocase).\n"
    )


if __name__ == "__main__":
    main()
