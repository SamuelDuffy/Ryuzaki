"""Synthetic paired calibration, evaluation and planted-shortcut smoke test."""

import json

import numpy as np
from sklearn.linear_model import LogisticRegression


def cohort(rng, size, broken_shortcut=False):
    labels = np.tile([0, 1], (size, 1))
    direction = labels * 2 - 1
    lexical = direction * 0.75 + rng.normal(size=labels.shape)
    orthography = direction * 0.4 + rng.normal(size=labels.shape)
    temporal = rng.normal(size=labels.shape)
    conversation = direction * 1.2 + rng.normal(size=labels.shape)
    shortcut = -direction if broken_shortcut else direction
    features = np.stack((lexical, orthography, temporal, conversation, shortcut), axis=-1)
    return labels.flatten(), features.reshape(-1, 5)


def predict(train, calibration, test, columns):
    y_train, x_train = train
    y_cal, x_cal = calibration
    _, x_test = test
    model = LogisticRegression().fit(x_train[:, columns], y_train)
    cal_scores = model.decision_function(x_cal[:, columns]).reshape(-1, 1)
    calibrator = LogisticRegression().fit(cal_scores, y_cal)
    test_scores = model.decision_function(x_test[:, columns]).reshape(-1, 1)
    # Calibration classes are balanced by construction, so the prior log odds is zero.
    return calibrator.decision_function(cal_scores), calibrator.decision_function(test_scores)


def losses(labels, ln_lr):
    return np.logaddexp(0, (1 - 2 * labels) * ln_lr) / np.log(2)


def decisions(labels, ln_lr, calibration_lr):
    boundary = np.quantile(np.abs(calibration_lr), 0.2)
    return {
        "coverage": float(np.mean(np.abs(ln_lr) >= boundary)),
        "false_supports": float(np.mean(ln_lr[labels == 0] >= boundary)),
        "false_inconsistent": float(np.mean(ln_lr[labels == 1] <= -boundary)),
    }


def run(seed=13):
    rng = np.random.default_rng(seed)
    # Each row group is a separate synthetic author component with both labels.
    train = cohort(rng, 500)
    calibration = cohort(rng, 300)
    test = cohort(rng, 400, broken_shortcut=True)
    labels, _ = test
    baseline_cal, baseline = predict(train, calibration, test, [0])
    fused_cal, fused = predict(train, calibration, test, [0, 1, 2, 3])
    _, shortcut = predict(train, calibration, test, [4])
    _, shuffled = predict(train, calibration, test, [2])
    baseline_loss = losses(labels, baseline)
    delta_by_component = (losses(labels, fused) - baseline_loss).reshape(-1, 2).mean(axis=1)
    draws = rng.integers(0, len(delta_by_component), size=(1000, len(delta_by_component)))
    lo, hi = np.quantile(delta_by_component[draws].mean(axis=1), [0.025, 0.975])
    return {
        "status": "synthetic_smoke",
        "components": len(delta_by_component),
        "delta_cllr": float(delta_by_component.mean()),
        "paired_interval": [float(lo), float(hi)],
        "baseline": decisions(labels, baseline, baseline_cal),
        "fused": decisions(labels, fused, fused_cal),
        "shortcut_cllr": float(losses(labels, shortcut).mean()),
        "noise_cllr": float(losses(labels, shuffled).mean()),
        "shortcut_veto": bool(losses(labels, shortcut).mean() > 1),
    }


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
