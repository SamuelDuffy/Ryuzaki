"""Synthetic BT01 interval reconstruction across three segmented clocks."""

import json
from dataclasses import dataclass
from math import isfinite

from scipy.optimize import linprog


@dataclass(frozen=True)
class Reading:
    event_id: str
    segment: str
    native: float
    radius: float = 0.0


@dataclass(frozen=True)
class Anchor:
    reading: Reading
    reference: float
    radius: float


def bounds(anchors, event, holdout_ids=(), *, drift_ppm=0.0, minimum_span=30.0):
    """Bound reference time across every affine map compatible with anchor intervals."""
    selected = [
        anchor
        for anchor in anchors
        if anchor.reading.segment == event.segment
        and anchor.reading.event_id not in {*holdout_ids, event.event_id}
    ]
    ids = [anchor.reading.event_id for anchor in selected]
    if len(ids) != len(set(ids)):
        return {"status": "ambiguous_anchors", "anchors": ids, "interval": None}
    values = [event.native, event.radius, drift_ppm, minimum_span]
    for anchor in selected:
        values.extend(
            [anchor.reading.native, anchor.reading.radius, anchor.reference, anchor.radius]
        )
    if (
        not all(isfinite(value) for value in values)
        or event.radius < 0
        or any(anchor.reading.radius < 0 or anchor.radius < 0 for anchor in selected)
        or not 0 <= drift_ppm < 1_000_000
        or minimum_span <= 0
    ):
        raise ValueError("Invalid clock timing, uncertainty, or drift")
    times = [anchor.reading.native for anchor in selected]
    if len(times) < 2 or (drift_ppm and max(times) - min(times) < minimum_span):
        return {"status": "insufficient_anchors", "anchors": ids, "interval": None}
    origin = min(times)
    matrix = []
    limits = []
    for anchor in selected:
        native = anchor.reading.native - origin
        radius = anchor.reading.radius
        matrix.extend([[1, native - radius], [-1, -(native + radius)]])
        limits.extend([anchor.reference + anchor.radius, -anchor.reference + anchor.radius])
    delta = drift_ppm / 1_000_000
    domain = [(None, None), (1 - delta, 1 + delta)]
    lower = linprog(
        [1, event.native - origin - event.radius], A_ub=matrix, b_ub=limits, bounds=domain
    )
    upper = linprog(
        [-1, -(event.native - origin + event.radius)], A_ub=matrix, b_ub=limits, bounds=domain
    )
    if lower.status == 2 and upper.status == 2:
        return {"status": "inconsistent_anchors", "anchors": ids, "interval": None}
    if not lower.success or not upper.success:
        return {"status": "solver_unavailable", "anchors": ids, "interval": None}
    return {"status": "bounded", "anchors": ids, "interval": [lower.fun, -upper.fun]}


def order(left, right):
    a, b = left["interval"], right["interval"]
    if a is None or b is None:
        return "unavailable"
    if a[1] + 1e-7 < b[0]:
        return "before"
    if b[1] + 1e-7 < a[0]:
        return "after"
    return "ambiguous"


def demo():
    models = {"cctv": (4.0, 1.0004), "alarm": (-11.0, 0.9997), "door": (20.0, 1.0)}

    def reading(source, name, truth):
        offset, slope = models[source]
        return Reading(name, source, round((truth - offset) / slope, 2), 0.005)

    holds = {}
    results = {}
    for source in models:
        anchors = [
            Anchor(reading(source, name, truth), truth + error, 0.04)
            for name, truth, error in (
                ("sync-start", 100.0, 0.02),
                ("sync-end", 300.0, -0.02),
                ("held-out", 185.0, 0.03),
            )
        ]
        holds[source] = bounds(anchors, reading(source, "held-out", 185.0), drift_ppm=850)
        results[source] = bounds(
            anchors,
            reading(source, "case-event", {"cctv": 240.0, "alarm": 240.03, "door": 241.0}[source]),
            holdout_ids=("held-out",),
            drift_ppm=850,
        )
    reset = bounds([], Reading("case-event", "cctv-after-reset", 1.0))
    return {
        "status": "synthetic_proof",
        "held_out_truth_covered": {
            source: row["interval"][0] <= 185.0 <= row["interval"][1]
            for source, row in holds.items()
        },
        "events": results,
        "cctv_vs_alarm": order(results["cctv"], results["alarm"]),
        "cctv_vs_door": order(results["cctv"], results["door"]),
        "unanchored_reset": reset["status"],
    }


if __name__ == "__main__":
    print(json.dumps(demo(), indent=2))
