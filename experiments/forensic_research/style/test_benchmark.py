import io
import json
from zipfile import ZipFile

import numpy as np
import pytest

from experiments.forensic_research.style.benchmark import grouping, match, scan, segment, trace
from experiments.forensic_research.style.pan_pilot import pilot


def test_segmentation_oracle_and_recurrence():
    points = np.repeat([[0, 0], [6, 6], [0, 0]], 5, axis=0)
    assert segment(points) == (5, 10)
    assert grouping(points, (5, 10)).tolist() == [0] * 5 + [1] * 5 + [0] * 5
    assert segment(np.zeros((12, 2))) == ()


def test_boundary_match():
    assert match((9, 11), (10,), 1) == (1, 1)
    assert match((9, 10), (10,), 1) == (1, 0)


def test_schedule_is_not_text_and_cut_is_recoverable():
    same, _ = trace(43, 32, "stable")
    timed, _ = trace(43, 32, "schedule")
    assert scan(same) == scan(timed)
    points = np.zeros((32, 5))
    points[14:, :3] = 5
    assert scan(points)[1:] == (13, (13, 15))


@pytest.mark.parametrize("changes", [[0, 1], [0], [True, 1]])
def test_pan_alignment(changes):
    memory = io.BytesIO()
    with ZipFile(memory, "w") as archive:
        archive.writestr("easy/train/problem-1.txt", "First.\r\nSecond.\r\nThird.\r\n")
        archive.writestr("easy/train/truth-problem-1.json", json.dumps({"changes": changes}))
        archive.writestr("easy/test/problem-2.txt", "Never inspect me.")
    with ZipFile(memory) as archive:
        if type(changes[0]) is int and changes == [0, 1]:
            result = pilot(archive)[0]
            assert result["exact"]["truth"] == 1
            assert result["all_boundary_control"] == {
                "matched": 1,
                "predicted": 2,
                "truth": 1,
                "f1": 2 / 3,
            }
        else:
            assert pilot(archive)[0]["unaligned"] == 1
