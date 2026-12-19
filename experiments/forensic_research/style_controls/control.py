"""Paired controls for known nuisance directions in the synthetic style benchmark."""

import hashlib
import json
from pathlib import Path

import numpy as np

from experiments.forensic_research.style.benchmark import scan, trace, upper_quantile, wilson

PROTOCOL_SHA = "575c05fad49b5e22868448e1aeb103ba9db1a8061359d55b29c2c9e6b9c73003"
VIEWS = ("full", "reduced", "contrast")
SCENARIOS = (
    "stable",
    "schedule",
    "topic",
    "register",
    "format",
    "switch",
    "aligned_switch",
    "asymmetric_register",
)


def project(points, view):
    if view == "full":
        return points
    if view == "reduced":
        return points[:, (1, 2, 3)]
    if view == "contrast":
        return np.column_stack(((points[:, 1] - points[:, 2]) / np.sqrt(2), points[:, 3]))
    raise ValueError(f"Unknown view {view}")


def scenario_trace(seed, length, scenario):
    if scenario == "aligned_switch":
        return trace(seed, length, "register")
    if scenario == "asymmetric_register":
        points, cut = trace(seed, length, "stable")
        points[cut:] += (0, 2.5, 1.5, 0, 0)
        return points, cut
    return trace(seed, length, scenario)


def run(length, calibration_start, final_start):
    null = [
        trace(seed, length, "stable")[0]
        for seed in range(calibration_start, calibration_start + 200)
    ]
    cutoffs = {
        view: upper_quantile([scan(project(points, view))[0] for points in null], 0.95)
        for view in VIEWS
    }
    result = {}
    for scenario in SCENARIOS:
        by_view = {view: [] for view in VIEWS}
        for seed in range(final_start, final_start + 100):
            points, cut = scenario_trace(seed, length, scenario)
            for view in VIEWS:
                score, at, region = scan(project(points, view))
                flag = score > cutoffs[view]
                by_view[view].append(
                    (
                        flag,
                        flag and region is None,
                        flag and region is not None and abs(at - cut) <= 2,
                    )
                )
        full_flags = np.array([flag for flag, _, _ in by_view["full"]])
        result[scenario] = {}
        for view, rows in by_view.items():
            flags, abstentions, within_two = map(sum, zip(*rows, strict=True))
            view_flags = np.array([flag for flag, _, _ in rows])
            result[scenario][view] = {
                "total": len(rows),
                "flags": flags,
                "flag_ci95": wilson(flags, len(rows)),
                "localization_abstentions_among_flags": abstentions,
                "within_two_all": within_two if "switch" in scenario else None,
                "lost_vs_full": int(np.count_nonzero(full_flags & ~view_flags)),
                "gained_vs_full": int(np.count_nonzero(view_flags & ~full_flags)),
            }
    return {"cutoffs": cutoffs, "scenarios": result}


def main():
    digest = hashlib.sha256(Path(__file__).with_name("PROTOCOL.md").read_bytes()).hexdigest()
    if digest != PROTOCOL_SHA:
        raise SystemExit("Frozen protocol changed")
    print(
        json.dumps(
            {
                "protocol_sha256": digest,
                "numpy": np.__version__,
                "32": run(32, 12000, 13000),
                "64": run(64, 12200, 13100),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
