"""Deterministic, synthetic feature-level checks for roadmap phases 04 and 06."""

import hashlib
import json
from functools import lru_cache
from pathlib import Path

import numpy as np

SHIFT = {
    "stable": (0, 0, 0, 0, 0),
    "schedule": (0, 0, 0, 0, 0),
    "switch": (3, -3, 3, 0, 0),
    "topic": (2, 0, 0, 0, 0),
    "register": (2, 2, 2, 0, 0),
    "format": (0, 0, 0, 0, 4),
}
PROTOCOL_SHA = "090a27160dabb6bdb7db19b767dd95fa707245b7f32caf0c793630c0d4fc332f"


def trace(seed, n, scenario, recurring=False, short=False):
    rng = np.random.default_rng(seed)
    points = rng.normal(size=(n, 5))
    for i in range(1, n):
        points[i] += 0.35 * points[i - 1]
    cut = int(rng.integers(n // 3, 2 * n // 3))
    if recurring:
        cut = n // 3
        end = cut + 1 if short else 2 * n // 3
        points[cut:end] += SHIFT[scenario]
        return points, (cut, end)
    points[cut:] += SHIFT[scenario]
    return points, cut


def scan(points):
    reference = points[:8]
    center = np.median(reference, axis=0)
    scale = np.maximum(np.median(abs(reference - center), axis=0), 0.5)
    values = np.clip((points - center) / scale, -8, 8)
    cuts = range(8, len(values) - 3)
    scores = np.array(
        [
            np.mean(
                abs(np.median(values[c - 4 : c], axis=0) - np.median(values[c : c + 4], axis=0))
            )
            for c in cuts
        ]
    )
    peak = int(np.argmax(scores))
    near = np.flatnonzero(scores >= 0.95 * scores[peak]) + 8
    region = None if any(np.diff(near) != 1) else (int(near[0]), int(near[-1]))
    return float(scores[peak]), cuts[peak], region


def upper_quantile(values, q):
    return float(np.quantile(values, q, method="higher"))


def adjacent(points):
    return np.linalg.norm(np.diff(points, axis=0), axis=1)


def segment(points, penalty=32, minimum=3):
    prefix = np.vstack((np.zeros(points.shape[1]), np.cumsum(points, axis=0)))
    squared = np.r_[0, np.cumsum(np.sum(points**2, axis=1))]
    best = {0: (-penalty, 0, ())}
    for end in range(minimum, len(points) + 1):
        options = []
        for start, (cost, count, boundaries) in best.items():
            if end - start < minimum:
                continue
            delta = prefix[end] - prefix[start]
            loss = squared[end] - squared[start] - delta @ delta / (end - start)
            proposed = (*boundaries, start) if start else boundaries
            options.append((cost + penalty + max(0, loss), count + bool(start), proposed))
        best[end] = min(options, key=lambda item: (round(item[0], 10), *item[1:]))
    return best[len(points)][2]


def match(predicted, truth, tolerance):
    @lru_cache(None)
    def fit(i, j):
        if i == len(predicted) or j == len(truth):
            return 0, 0
        options = [fit(i + 1, j), fit(i, j + 1)]
        distance = abs(predicted[i] - truth[j])
        if distance <= tolerance:
            count, total = fit(i + 1, j + 1)
            options.append((count + 1, total + distance))
        return min(options, key=lambda result: (-result[0], result[1]))

    return fit(0, 0)


def grouping(points, cuts):
    n = len(points)
    spans = list(zip((0, *cuts), (*cuts, n), strict=True))
    centers = [points[start:end].mean(axis=0) for start, end in spans]
    centroids = np.array(centers)
    distances = np.linalg.norm(centroids[:, None] - centroids[None, :], axis=2)
    groups = [(i,) for i in range(len(spans))]
    while len(groups) > 1:
        distance, i, j = min(
            (max(distances[a, b] for a in left for b in right), i, j)
            for i, left in enumerate(groups)
            for j, right in enumerate(groups)
            if i < j
        )
        if distance > 2.25:
            break
        groups[i] += groups.pop(j)
    labels = np.empty(n, dtype=int)
    for label, group in enumerate(groups):
        for i in group:
            start, end = spans[i]
            labels[start:end] = label
    return labels


def group_counts(points, cuts, truth):
    labels = grouping(points, cuts)
    actual = np.zeros(len(points), dtype=int)
    actual[truth[0] : truth[1]] = 1
    i, j = np.triu_indices(len(points), 1)
    same = labels[i] == labels[j]
    expected = actual[i] == actual[j]
    return np.array([(same & expected).sum(), same.sum(), expected.sum(), (~expected).sum()])


def wilson(success, n):
    rate = success / n
    z = 1.95996398454
    scale = 1 + z * z / n
    center = (rate + z * z / (2 * n)) / scale
    margin = z * np.sqrt(rate * (1 - rate) / n + z * z / (4 * n * n)) / scale
    return [float(max(0, center - margin)), float(min(1, center + margin))]


def boundary_summary(rows, tolerance):
    hits = sum(match(pred, truth, tolerance)[0] for pred, truth in rows)
    predicted = sum(len(pred) for pred, _ in rows)
    truth = sum(len(known) for _, known in rows)
    return {
        "matched": hits,
        "predicted": predicted,
        "truth": truth,
        "f1": 2 * hits / (predicted + truth) if predicted + truth else None,
    }


def run_length(n, start):
    null = [trace(seed, n, "stable")[0] for seed in range(1000, 1200)]
    cutoff = upper_quantile([scan(x)[0] for x in null], 0.95)
    adj_cutoff = upper_quantile([max(adjacent(x)) for x in null], 0.95)
    misses = []
    for seed in range(2000, 2200):
        points, truth = trace(seed, n, "switch")
        score, _, region = scan(points)
        if score > cutoff and region:
            misses.append(max(region[0] - truth, truth - region[1], 0))
    pad = int(upper_quantile(misses, 0.9))
    phase04 = {}
    for scenario in SHIFT:
        counts = {"histories": 100, "flags": 0, "estimates": 0, "covered": 0, "within_two": 0}
        widths = []
        errors = []
        for seed in range(start, start + 100):
            points, truth = trace(seed, n, scenario)
            score, cut, region = scan(points)
            if score <= cutoff:
                continue
            counts["flags"] += 1
            if region is None:
                continue
            counts["estimates"] += 1
            if scenario == "switch":
                left = max(8, region[0] - pad)
                right = min(n - 4, region[1] + pad)
                counts["covered"] += left <= truth <= right
                counts["within_two"] += abs(cut - truth) <= 2
                errors.append(abs(cut - truth))
                widths.append(right - left)
        counts["flag_ci95"] = wilson(counts["flags"], 100)
        if scenario == "switch":
            counts["median_width"] = float(np.median(widths)) if widths else None
            counts["median_error"] = float(np.median(errors)) if errors else None
        else:
            del counts["covered"], counts["within_two"]
        phase04[scenario] = counts

    phase06 = {}
    oracle_groups = np.zeros(4, dtype=int)
    estimated_groups = np.zeros(4, dtype=int)
    for scenario in ("stable", "topic", "register", "format", "switch", "short"):
        rows, controls = [], []
        for seed in range(start, start + 100):
            positive = scenario in {"switch", "short"}
            points, truth = trace(
                seed,
                n,
                "switch" if positive else scenario,
                recurring=positive,
                short=scenario == "short",
            )
            truth = truth if positive else ()
            cuts = segment(points)
            rows.append((cuts, truth))
            controls.append((tuple(np.flatnonzero(adjacent(points) > adj_cutoff) + 1), truth))
            if scenario == "switch":
                oracle_groups += group_counts(points, truth, truth)
                estimated_groups += group_counts(points, cuts, truth)
        false_flags = sum(bool(pred) for pred, _ in rows) if not positive else None
        phase06[scenario] = {
            "artifacts": len(rows),
            "false_flags": false_flags,
            "false_flag_ci95": wilson(false_flags, len(rows)) if not positive else None,
            "exact": boundary_summary(rows, 0),
            "tolerant": boundary_summary(rows, 1),
            "adjacent_tolerant": boundary_summary(controls, 1),
        }
    return {
        "cutoff": cutoff,
        "adjacent_cutoff": adj_cutoff,
        "interval_pad": pad,
        "localization_calibration_estimates": len(misses),
        "phase04": phase04,
        "phase06": phase06,
        "recurrence_pair_counts": {
            "fields": ["true_same_pred_same", "pred_same", "true_same", "true_different"],
            "oracle": oracle_groups.tolist(),
            "end_to_end": estimated_groups.tolist(),
        },
    }


def main():
    actual = hashlib.sha256(Path(__file__).with_name("PROTOCOL.md").read_bytes()).hexdigest()
    if actual != PROTOCOL_SHA:
        raise SystemExit("Frozen protocol changed")
    print(
        json.dumps(
            {
                "protocol_sha256": actual,
                "numpy": np.__version__,
                "lengths": {"32": run_length(32, 3000), "64": run_length(64, 3100)},
            },
            indent=2,
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()
