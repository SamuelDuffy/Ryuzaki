"""Score a caller-supplied PAN 2025 ZIP without extracting or saving texts."""

import argparse
import hashlib
import io
import json
import re
from pathlib import Path, PurePosixPath
from zipfile import ZipFile

import numpy as np

from experiments.forensic_research.style.benchmark import boundary_summary, segment


class AlignmentError(ValueError):
    """Sentence units cannot be paired with truth safely."""


def read_problem(archive, path):
    with archive.open(str(path)) as stream:
        raw = stream.read().decode("utf-8-sig")
    lines = [line.rstrip("\r\n") for line in io.StringIO(raw, newline="")]
    if not lines or any(not line.strip() for line in lines):
        raise AlignmentError("Empty sentence unit")
    truth_path = path.with_name("truth-" + path.stem + ".json")
    truth = json.loads(archive.read(str(truth_path)))
    changes = truth.get("changes")
    if (
        not isinstance(changes, list)
        or len(changes) != len(lines) - 1
        or any(type(value) is not int or value not in (0, 1) for value in changes)
    ):
        raise AlignmentError("Truth must have one binary label for every adjacent sentence pair")
    return lines, tuple(i + 1 for i, value in enumerate(changes) if value)


def vector(line):
    words = re.findall(r"\b\w+\b", line)
    function = {"a", "an", "the", "in", "on", "at", "of", "and", "but", "i", "you"}
    return [
        sum(word.lower() in function for word in words) / max(1, len(words)),
        sum(char in ".,!?;:" for char in line) / len(line),
        sum(char.isupper() for char in line) / len(line),
        sum(ord(char) > 127 for char in line) / len(line),
        sum(map(len, words)) / max(1, len(words)),
    ]


def pilot(archive):
    names = archive.namelist()
    if len(names) != len(set(names)):
        raise ValueError("Duplicate archive member")
    slices = {}
    for name in sorted(names):
        path = PurePosixPath(name)
        parents = {token for part in path.parts[:-1] for token in re.split(r"[-_]", part.lower())}
        if "train" not in parents or not re.fullmatch(r"problem-.+\.txt", path.name):
            continue
        key = str(path.parent)
        entry = slices.setdefault(key, {"rows": [], "short": 0, "unaligned": 0, "transitions": 0})
        try:
            lines, truth = read_problem(archive, path)
        except AlignmentError:
            entry["unaligned"] += 1
            continue
        if len(lines) < 3:
            entry["short"] += 1
            continue
        entry["transitions"] += len(lines) - 1
        matrix = np.array([vector(line) for line in lines])
        matrix = (matrix - np.array([0.2, 0.03, 0.03, 0, 5])) / np.array(
            [0.15, 0.04, 0.05, 0.05, 2]
        )
        entry["rows"].append((segment(matrix), truth))
    if not slices:
        raise ValueError("No PAN training problems found")
    output = []
    for key, entry in sorted(slices.items()):
        rows = entry["rows"]
        exact = boundary_summary(rows, 0)
        positives = exact["truth"]
        transitions = entry["transitions"]
        output.append(
            {
                "training_subtask": key,
                "eligible": len(rows),
                "short": entry["short"],
                "unaligned": entry["unaligned"],
                "exact": exact,
                "no_boundary_control": boundary_summary([((), truth) for _, truth in rows], 0),
                "all_boundary_control": {
                    "matched": positives,
                    "predicted": transitions,
                    "truth": positives,
                    "f1": 2 * positives / (positives + transitions) if transitions else None,
                },
                "boundary_free": sum(not truth for _, truth in rows),
                "false_flags": sum(bool(cuts) and not truth for cuts, truth in rows),
            }
        )
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    path = parser.parse_args().archive
    with ZipFile(path) as source:
        results = pilot(source)
    print(
        json.dumps(
            {"archive_sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "slices": results},
            indent=2,
        )
    )
