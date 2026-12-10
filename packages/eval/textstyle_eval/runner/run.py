"""Run a benchmark: dataset -> within-split pairs -> comparators -> artifacts/runs/<run_id>/.

Artifacts hold IDs, hashed author IDs, scores and metrics only. No message text.
predictions.parquet is local/restricted (gitignored by artifacts/runs/*/predictions*).
"""

from __future__ import annotations

import hashlib
import platform
import subprocess
import sys
import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pandas as pd
import yaml
from textstyle_core.features import REGISTRY_VERSION
from textstyle_core.ingest import PARSER_VERSION
from textstyle_core.schemas import Message, RunManifest

from textstyle_eval.artifacts.compute import (
    METRIC_DEFINITION_VERSION,
    PREDICTION_COLUMNS,
    PRIMARY,
    UNIT_PREDICTION_COLUMNS,
    compute_all,
)
from textstyle_eval.artifacts.io import sha256_file, write_checksums, write_json
from textstyle_eval.datasets.build import make_adapter
from textstyle_eval.pairs import SAMPLER_VERSION, PairRecord, materialize_pair

from .comparators import BuiltComparator, build_comparator
from .config import RunConfig

ARTIFACT_SCHEMA = "1"


@dataclass(frozen=True)
class RunResult:
    run_id: str
    run_dir: Path


def hash_author(author_id: str, salt: str) -> str:
    """Pseudonymous author ID for artifacts; equality is preserved within one run."""
    return hashlib.sha256(f"{salt}\x1f{author_id}".encode()).hexdigest()[:16]


def _git(base: Path, *args: str) -> str | None:
    try:
        out = subprocess.run(
            ["git", *args], cwd=base, capture_output=True, text=True, check=True, timeout=10
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip()


def _dirty_tree(base: Path) -> bool | None:
    """Uncommitted changes outside artifacts/. Run outputs are not code: counting them made
    every run "dirty" (found in W5, 2026-11-29). None when git is unavailable."""
    status = _git(base, "status", "--porcelain", "--", ".", ":(exclude)artifacts")
    return None if status is None else bool(status)


def _torch_version() -> str | None:
    mod = sys.modules.get("torch")
    return str(getattr(mod, "__version__", None)) if mod else None


def _build_dataset(path: Path, base_dir: Path) -> tuple[Any, Any]:
    cfg = yaml.safe_load(path.read_text(encoding="utf-8"))
    adapter = make_adapter(cfg, base_dir)
    adapter.build_corpora(cfg, int(cfg["seed"]))
    return adapter, adapter.build_result


def _score_pairs(
    comparator_id: str,
    comp: BuiltComparator,
    records: list[PairRecord],
    data: tuple[dict[str, Message], str],
    hashing: tuple[str, Mapping[str, str]],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """One comparator over the evaluated pairs -> (prediction rows, timing summary). Authors are
    salted hashes; split units (one person's several addresses) add unit_a / unit_b."""
    by_id, dataset_id = data
    salt, units = hashing
    rows: list[dict[str, Any]] = []
    lat: list[float] = []
    for rec in records:
        pair = materialize_pair(rec, by_id, dataset_id)
        t0 = time.perf_counter()
        cs = comp.scorer.score(pair.corpus_a, pair.corpus_b)
        lat.append((time.perf_counter() - t0) * 1000.0)
        raw = cs.raw_score
        oriented = None if raw is None else (-raw if "distance" in cs.score_semantics else raw)
        unit_cols = (
            {
                "unit_a": hash_author(units.get(rec.author_a, rec.author_a), salt),
                "unit_b": hash_author(units.get(rec.author_b, rec.author_b), salt),
            }
            if units
            else {}
        )
        rows.append(
            {
                "comparator": comparator_id,
                "pair_id": rec.pair_id,
                "split": rec.split,
                "stratum": rec.stratum,
                "difficulty": rec.difficulty,
                "messages_per_side": rec.messages_per_side,
                "questioned_size": rec.questioned_size,
                "label": rec.label,
                "author_a": hash_author(rec.author_a, salt),
                "author_b": hash_author(rec.author_b, salt),
                "raw_score": raw,
                "score": oriented,
                "score_semantics": cs.score_semantics,
                **unit_cols,
            }
        )
    for enc in comp.caches:
        enc.save()
    s = pd.Series(lat, dtype=float)
    timing = {
        "n_pairs": len(lat),
        "p50_ms": float(s.quantile(0.5)) if len(s) else None,
        "p95_ms": float(s.quantile(0.95)) if len(s) else None,
        "cache": [{"hits": e.hits, "misses": e.misses} for e in comp.caches],
        "procedure": "wall-clock per pair score() call on this host; includes windowing",
    }
    return rows, timing


def _threshold_note(config: RunConfig) -> dict[str, str]:
    """A sealed run selects nothing: its TPR-at-FPR values are read off the ROC curve of the
    test split (threshold-free); deployable thresholds come from a frozen profile fitted on
    validation (W4-A). Other runs keep their oracle-threshold description."""
    if config.run_category == "SEALED_TEST":
        return {
            "selection_split": "none",
            "note": "no threshold selected in this run; TPR-at-FPR metrics are read off the ROC "
            "curve of the test split; deployable thresholds come from the frozen profile "
            "(fitted on validation)",
        }
    return {
        "selection_split": config.eval_split,
        "note": "oracle thresholds on the evaluated split; no deployable threshold",
    }


def run_benchmark(
    config: RunConfig,
    *,
    base_dir: Path,
    artifacts_root: Path,
    cache_dir: Path,
) -> RunResult:
    adapter, built = _build_dataset(base_dir / config.dataset_config, base_dir)
    seed = built.split_manifest.seed
    pm, sm = built.pair_manifest, built.split_manifest
    if config.fit_dataset_config is not None:
        fit_adapter, fit_built = _build_dataset(base_dir / config.fit_dataset_config, base_dir)
    else:
        fit_adapter, fit_built = adapter, built

    cfg_hash = hashlib.sha256(config.model_dump_json().encode()).hexdigest()
    # Same-dataset runs keep the original ID scheme (pair manifest hash), so earlier runs
    # stay reproducible; cross-domain runs also hash the fit dataset's split manifest.
    data_hash = (
        pm.manifest_hash
        if config.fit_dataset_config is None
        else hashlib.sha256(
            (pm.manifest_hash + fit_built.split_manifest.manifest_hash).encode()
        ).hexdigest()
    )
    run_id = f"{config.run_name}-{cfg_hash[:8]}-{data_hash[:8]}"
    run_dir = artifacts_root / "runs" / run_id
    if run_dir.exists():
        raise FileExistsError(f"run {run_id} already exists; runs are immutable")

    by_id = {m.message_id: m for m in built.messages}
    train = [m for m in fit_built.messages if m.split == "train"]
    records = [r for r in pm.pairs if r.split == config.eval_split]
    salt = pm.manifest_hash
    # split units (one person's several addresses): carried as unit_a/unit_b so counts,
    # bootstrap and the fusion half split treat a person as one unit. None -> no columns.
    units = sm.split_units or {}

    rows: list[dict[str, Any]] = []
    timings: dict[str, Any] = {}
    revisions: dict[str, str] = {}
    for ccfg in config.comparators:
        comp = build_comparator(ccfg, train, fit_adapter.dataset_id, cache_dir)
        revisions.update(comp.revisions)
        revisions[ccfg.id] = comp.version
        comp_rows, timings[ccfg.id] = _score_pairs(
            ccfg.id, comp, records, (by_id, adapter.dataset_id), (salt, units)
        )
        rows += comp_rows

    run_dir.mkdir(parents=True)
    preds = pd.DataFrame(
        rows, columns=list(UNIT_PREDICTION_COLUMNS if units else PREDICTION_COLUMNS)
    )
    preds_path = run_dir / "predictions.parquet"
    preds.to_parquet(preds_path, index=False)
    pred_hash = sha256_file(preds_path)

    bs = config.bootstrap
    metrics, curves, slices = compute_all(
        preds,
        max_fprs=config.max_fprs,
        n_resamples=bs.n_resamples,
        seed=bs.seed,
        ci_level=bs.ci_level,
        source_hash=pred_hash,
    )
    header = {"artifact_schema_version": ARTIFACT_SCHEMA, "run_id": run_id}
    write_json(run_dir / "metrics.json", {**header, "primary": PRIMARY, "records": metrics})
    write_json(run_dir / "curves.json", {**header, "curves": curves})
    write_json(run_dir / "slices.json", {**header, "slices": slices})
    write_json(run_dir / "timings.json", {**header, "timings": timings})
    write_json(run_dir / "config.json", config.model_dump(mode="json"))

    eval_authors = {a for r in records for a in (r.author_a, r.author_b)}
    n_pos = sum(1 for r in records if r.label == 1)
    git_sha = _git(base_dir, "rev-parse", "HEAD")
    lock = base_dir / "uv.lock"
    manifest = RunManifest(
        run_id=run_id,
        run_category=config.run_category,
        experiment_id=config.run_name,
        hypothesis_id=config.hypothesis_id,
        generated_at_utc=datetime.now(UTC),
        git_sha=git_sha,
        dirty_tree=_dirty_tree(base_dir),
        python_version=platform.python_version(),
        torch_version=_torch_version(),
        hardware_summary=f"{platform.system()} {platform.machine()}",
        dataset_source=adapter.dataset_id,
        fit_dataset_source=fit_adapter.dataset_id,
        fit_split_manifest_hash=fit_built.split_manifest.manifest_hash,
        dataset_version=adapter.dataset_version,
        source_rights_decision_id=adapter.source_rights_decision_id,
        raw_data_hash_or_approved_fingerprint=sm.input_fingerprint or None,
        author_assignment_hash=sm.manifest_hash,
        pair_sampler_version=SAMPLER_VERSION,
        pair_manifest_hash=pm.manifest_hash,
        split_manifest_hash=sm.manifest_hash,
        group_bootstrap_config={
            "method": "author-grouped vertex bootstrap",
            "n_resamples": bs.n_resamples,
            "seed": bs.seed,
            "ci_level": bs.ci_level,
        },
        seed=seed,
        training_author_count=len(sm.authors.get("train", ())),
        val_author_count=len(sm.authors.get("val", ())),
        test_author_count=len(sm.authors.get("test", ())),
        test_pair_count=sum(1 for r in pm.pairs if r.split == "test")
        if config.run_category == "SEALED_TEST"
        else None,
        preproc_revision=PARSER_VERSION,
        feature_revision=f"registry-{REGISTRY_VERSION}",
        encoder_revision_and_weight_hash=revisions,
        thresholds_and_selection_split=_threshold_note(config),
        positive_prevalence=n_pos / len(records) if records else None,
        inference_timing_procedure=timings and next(iter(timings.values()))["procedure"],
        metric_definition_version=METRIC_DEFINITION_VERSION,
        code_artifact_hash=git_sha,
        dependency_lock_hash=sha256_file(lock) if lock.exists() else None,
    )
    write_json(run_dir / "manifest.json", manifest.model_dump(mode="json"))
    write_json(
        run_dir / "eval_population.json",
        {
            **header,
            "split": config.eval_split,
            "n_pairs": len(records),
            "n_distinct_authors": len(eval_authors),
            "pair_manifest_shortfalls": dict(pm.shortfalls),
        },
    )
    write_checksums(run_dir)
    return RunResult(run_id, run_dir)
