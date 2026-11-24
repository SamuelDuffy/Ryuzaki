"""Verify a run directory: checksums, schemas, and recomputed metrics/curves/slices."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pandas as pd
from textstyle_core.schemas import MetricRecord, RunManifest

from .compute import LEGACY_PREDICTION_COLUMNS, PREDICTION_COLUMNS, compute_all
from .io import canonical_json, check_checksums, sha256_file

FORBIDDEN_COLUMNS = ("text", "content", "message", "message_text")


def _load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def verify_run(run_dir: Path) -> list[str]:
    """Return a list of problems; empty means the run verifies."""
    problems = check_checksums(run_dir)
    manifest = RunManifest.model_validate(_load(run_dir / "manifest.json"))
    cfg = _load(run_dir / "config.json")
    preds_path = run_dir / "predictions.parquet"
    preds = pd.read_parquet(preds_path)

    if list(preds.columns) not in (list(PREDICTION_COLUMNS), list(LEGACY_PREDICTION_COLUMNS)):
        problems.append(f"unexpected prediction columns {list(preds.columns)}")
    if any(c in preds.columns for c in FORBIDDEN_COLUMNS):
        problems.append("predictions contain a text-like column")
    if manifest.run_category != "SEALED_TEST" and (preds["split"] == "test").any():
        problems.append("non-sealed run contains test-split predictions")

    stored = _load(run_dir / "metrics.json")
    for row in stored["records"]:
        MetricRecord.model_validate(row["record"])

    bs = cfg["bootstrap"]
    metrics, curves, slices = compute_all(
        preds,
        max_fprs=cfg["max_fprs"],
        n_resamples=bs["n_resamples"],
        seed=bs["seed"],
        ci_level=bs["ci_level"],
        source_hash=sha256_file(preds_path),
    )
    for name, key, fresh in (
        ("metrics.json", "records", metrics),
        ("curves.json", "curves", curves),
        ("slices.json", "slices", slices),
    ):
        on_disk = _load(run_dir / name)[key]
        if canonical_json(on_disk) != canonical_json(json.loads(canonical_json(fresh))):
            problems.append(f"{name} does not match values recomputed from predictions")
    return problems
