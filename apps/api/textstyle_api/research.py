"""Read-only research artifacts (W3-C workbench backend, W3-E error explorer): list committed
runs, analyses and paired comparisons, serve their summary JSON files unchanged, and two derived
read-only views: score histograms (bin counts aggregated from a run's predictions.parquet, never
the rows) and a cross-run compatibility check (same pair manifest or not).

Only an allowlist of aggregate files is served. `predictions.parquet` (per-pair rows with author
ids) is never served, nor any other file: the allowlist is by exact filename, and the run or
analysis id must be one of the directory names actually present under artifacts/, so a crafted
id (``..``, slashes, encoded separators, symlinks out of the tree) cannot reach another path.
Nothing here contains message text: these files hold counts, metrics and hashes only.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

from .errors import error_responses, not_found

ARTIFACTS_DIR_ENV = "TEXTSTYLE_ARTIFACTS_DIR"
# apps/api/textstyle_api/research.py -> repo root.
_REPO_ROOT = Path(__file__).resolve().parents[3]

RUN_FILES: tuple[str, ...] = (
    "manifest.json",
    "metrics.json",
    "slices.json",
    "curves.json",
    "fusion.json",
    "eval_population.json",
    "timings.json",
    # Summaries written by a study's own script (X23-X26 report.json, the cross-compare check's
    # results.json): metrics, counts, hashes and protocol wording; committed, no message text.
    "report.json",
    "results.json",
)
# Analyses name their summary report.json, or results.json / matrix.json (numbers only, committed).
ANALYSIS_FILES: tuple[str, ...] = ("report.json", "results.json", "matrix.json")
COMPARISON_FILES: tuple[str, ...] = ("comparison.json",)

Kind = Literal["runs", "analyses", "comparisons"]
_ALLOWED: dict[str, tuple[str, ...]] = {
    "runs": RUN_FILES,
    "analyses": ANALYSIS_FILES,
    "comparisons": COMPARISON_FILES,
}
# Manifest fields that decide whether two runs' numbers can be compared directly.
COMPAT_FIELDS: tuple[str, ...] = (
    "pair_manifest_hash",
    "split_manifest_hash",
    "dataset_source",
    "eval_split",
)
HIST_BINS = 40


def default_artifacts_dir() -> Path:
    env = os.environ.get(ARTIFACTS_DIR_ENV)
    return Path(env) if env else _REPO_ROOT / "artifacts"


class ResearchRun(BaseModel):
    run_id: str
    files: list[str]
    experiment_id: str | None = None
    run_category: str | None = None
    dataset_source: str | None = None
    generated_at_utc: str | None = None
    # From eval_population.json (null when the run has none): the evaluated split and its size.
    split: str | None = None
    n_authors: int | None = None
    n_pairs: int | None = None
    # Provenance (manifest.json): two runs are directly comparable only on the same pair manifest.
    pair_manifest_hash: str | None = None
    git_sha: str | None = None
    dirty_tree: bool | None = None


class ResearchRunsResponse(BaseModel):
    root: str
    runs: list[ResearchRun]


class ResearchAnalysis(BaseModel):
    analysis_id: str
    files: list[str]


class ResearchAnalysesResponse(BaseModel):
    root: str
    analyses: list[ResearchAnalysis]


class ResearchComparison(BaseModel):
    comparison_id: str
    files: list[str]
    run_ids: list[str] = []
    n_results: int | None = None


class ResearchComparisonsResponse(BaseModel):
    root: str
    comparisons: list[ResearchComparison]


class CompatCheck(BaseModel):
    field: str
    a: str | None
    b: str | None
    same: bool


class CompatibilityResponse(BaseModel):
    a: str
    b: str
    compatible: bool
    checks: list[CompatCheck]
    warnings: list[str]


class HistogramGroup(BaseModel):
    comparator: str
    messages_per_side: str
    stratum: str
    label: int
    counts: list[int]
    n_pairs: int
    n_authors: int
    n_unscored: int


class ScoreHistogramsResponse(BaseModel):
    run_id: str
    source: str
    split: str | None
    statistic: str
    # Per comparator: bin edges (HIST_BINS + 1) over that comparator's raw scores in this run.
    edges: dict[str, list[float]]
    score_semantics: dict[str, str]
    groups: list[HistogramGroup]


def artifacts_dir(request: Request) -> Path:
    root: Path = request.app.state.artifacts_dir
    return root


Root = Annotated[Path, Depends(artifacts_dir)]

research_router = APIRouter(prefix="/v1/research", tags=["research"])


def _entries(root: Path, kind: Kind) -> dict[str, Path]:
    """Real (non-symlink) directories directly under artifacts/<kind>, by name."""
    base = root / kind
    if not base.is_dir():
        return {}
    return {
        p.name: p
        for p in base.iterdir()
        if p.is_dir() and not p.is_symlink() and not p.name.startswith(".")
    }


def _present(d: Path, allowed: tuple[str, ...]) -> list[str]:
    return [f for f in allowed if (d / f).is_file() and not (d / f).is_symlink()]


def _manifest_field(manifest: dict[str, Any], key: str) -> str | None:
    v = manifest.get(key)
    return v if isinstance(v, str) else None


def _read_json(path: Path) -> dict[str, Any]:
    """A JSON object from a real file, or {} when missing, a symlink, unreadable or not a dict."""
    if path.is_symlink() or not path.is_file():
        return {}
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return loaded if isinstance(loaded, dict) else {}


def _int(v: Any) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) else None


@research_router.get("/runs", response_model=ResearchRunsResponse)
def list_runs(root: Root) -> ResearchRunsResponse:
    runs = []
    for name, d in sorted(_entries(root, "runs").items()):
        files = _present(d, RUN_FILES)
        manifest = _read_json(d / "manifest.json")
        population = _read_json(d / "eval_population.json")
        dirty = manifest.get("dirty_tree")
        runs.append(
            ResearchRun(
                run_id=name,
                files=files,
                experiment_id=_manifest_field(manifest, "experiment_id"),
                run_category=_manifest_field(manifest, "run_category"),
                dataset_source=_manifest_field(manifest, "dataset_source"),
                generated_at_utc=_manifest_field(manifest, "generated_at_utc"),
                split=_manifest_field(population, "split"),
                n_authors=_int(population.get("n_distinct_authors")),
                n_pairs=_int(population.get("n_pairs")),
                pair_manifest_hash=_manifest_field(manifest, "pair_manifest_hash"),
                git_sha=_manifest_field(manifest, "git_sha"),
                dirty_tree=dirty if isinstance(dirty, bool) else None,
            )
        )
    return ResearchRunsResponse(root="artifacts/runs", runs=runs)


@research_router.get("/analyses", response_model=ResearchAnalysesResponse)
def list_analyses(root: Root) -> ResearchAnalysesResponse:
    return ResearchAnalysesResponse(
        root="artifacts/analyses",
        analyses=[
            ResearchAnalysis(analysis_id=name, files=_present(d, ANALYSIS_FILES))
            for name, d in sorted(_entries(root, "analyses").items())
        ],
    )


@research_router.get("/comparisons", response_model=ResearchComparisonsResponse)
def list_comparisons(root: Root) -> ResearchComparisonsResponse:
    """Paired comparisons (artifacts/comparisons/<id>/comparison.json) and the runs they read."""
    out = []
    for name, d in sorted(_entries(root, "comparisons").items()):
        files = _present(d, COMPARISON_FILES)
        body = _read_json(d / "comparison.json") if files else {}
        spec = body.get("spec")
        inputs = spec.get("inputs") if isinstance(spec, dict) else None
        run_ids = [
            str(i["run_id"])
            for i in (inputs if isinstance(inputs, list) else [])
            if isinstance(i, dict) and isinstance(i.get("run_id"), str)
        ]
        results = body.get("results")
        out.append(
            ResearchComparison(
                comparison_id=name,
                files=files,
                run_ids=run_ids,
                n_results=len(results) if isinstance(results, list) else None,
            )
        )
    return ResearchComparisonsResponse(root="artifacts/comparisons", comparisons=out)


def _run_dir(root: Path, run_id: str) -> Path:
    d = _entries(root, "runs").get(run_id)
    if d is None or not d.resolve().is_relative_to((root / "runs").resolve()):
        raise not_found()
    return d


@research_router.get(
    "/compatibility", response_model=CompatibilityResponse, responses=error_responses(404)
)
def compatibility(a: str, b: str, root: Root) -> CompatibilityResponse:
    """Can runs a and b be compared number for number? Only on the same pair manifest (and so
    the same split manifest, dataset and evaluated split). Anything else gets a warning."""
    da, db = _run_dir(root, a), _run_dir(root, b)
    info = []
    for d in (da, db):
        m = _read_json(d / "manifest.json")
        cfg = _read_json(d / "config.json")  # read for eval_split only; never served
        pop = _read_json(d / "eval_population.json")
        split = _manifest_field(cfg, "eval_split") or _manifest_field(pop, "split")
        info.append({**{k: _manifest_field(m, k) for k in COMPAT_FIELDS}, "eval_split": split})
    checks = [
        CompatCheck(field=f, a=info[0][f], b=info[1][f], same=info[0][f] == info[1][f])
        for f in COMPAT_FIELDS
    ]
    warnings = []
    for c in checks:
        if c.a is None or c.b is None:
            warnings.append(f"{c.field} is not recorded for both runs; compatibility unknown")
        elif not c.same:
            warnings.append(f"{c.field} differs: the runs did not score the same pairs")
    compatible = all(c.same and c.a is not None for c in checks)
    return CompatibilityResponse(a=a, b=b, compatible=compatible, checks=checks, warnings=warnings)


@research_router.get(
    "/score-histograms/{run_id}",
    response_model=ScoreHistogramsResponse,
    responses=error_responses(404),
)
def score_histograms(run_id: str, root: Root) -> ScoreHistogramsResponse:
    """Raw-score histograms per comparator x messages per side x stratum x label.

    Aggregated on request from the run's predictions.parquet; only bin counts, pair counts and
    distinct-author counts leave this function (no pair ids, author ids or single scores).
    Scores are each comparator's raw score in its own semantics (uncalibrated)."""
    d = _run_dir(root, run_id)
    path = d / "predictions.parquet"
    if path.is_symlink() or not path.is_file():
        raise not_found()
    import numpy as np
    import pyarrow.parquet as pq  # type: ignore[import-untyped]

    cols = ["comparator", "messages_per_side", "stratum", "label", "raw_score"]
    cols += ["score_semantics", "author_a", "author_b"]
    try:
        table = pq.read_table(path, columns=cols)
    except Exception as exc:  # malformed or old-schema file: not this view's data
        raise not_found() from exc
    data = table.to_pydict()
    n = len(data["comparator"])
    by_comp: dict[str, list[int]] = {}
    for i in range(n):
        by_comp.setdefault(str(data["comparator"][i]), []).append(i)

    edges: dict[str, list[float]] = {}
    semantics: dict[str, str] = {}
    groups: list[HistogramGroup] = []
    for comp, idx in sorted(by_comp.items()):
        raw = np.array([data["raw_score"][i] for i in idx], dtype=float)
        finite = raw[np.isfinite(raw)]
        semantics[comp] = str(data["score_semantics"][idx[0]])
        if finite.size == 0:
            continue
        lo, hi = float(finite.min()), float(finite.max())
        if hi <= lo:
            hi = lo + 1e-9
        e = np.linspace(lo, hi, HIST_BINS + 1)
        edges[comp] = [float(x) for x in e]
        keyed: dict[tuple[str, str, int], list[int]] = {}
        for i in idx:
            mps = data["messages_per_side"][i]
            key = (str(mps), str(data["stratum"][i]), int(data["label"][i]))
            keyed.setdefault(key, []).append(i)
        for (mps, stratum, label), rows in sorted(keyed.items()):
            vals = np.array([data["raw_score"][i] for i in rows], dtype=float)
            ok = vals[np.isfinite(vals)]
            counts, _ = np.histogram(ok, bins=e)
            authors = {data["author_a"][i] for i in rows} | {data["author_b"][i] for i in rows}
            groups.append(
                HistogramGroup(
                    comparator=comp,
                    messages_per_side=mps,
                    stratum=stratum,
                    label=label,
                    counts=[int(c) for c in counts],
                    n_pairs=len(rows),
                    n_authors=len(authors),
                    n_unscored=int(vals.size - ok.size),
                )
            )
    pop = _read_json(d / "eval_population.json")
    return ScoreHistogramsResponse(
        run_id=run_id,
        source=f"artifacts/runs/{run_id}/predictions.parquet",
        split=_manifest_field(pop, "split"),
        statistic="raw score per pair, uncalibrated similarity in each comparator's semantics",
        edges=edges,
        score_semantics=semantics,
        groups=groups,
    )


def _serve(root: Path, kind: Kind, entry_id: str, filename: str) -> FileResponse:
    allowed = _ALLOWED[kind]
    if filename not in allowed:
        raise not_found()
    entry = _entries(root, kind).get(entry_id)
    if entry is None:
        raise not_found()
    path = entry / filename
    if path.is_symlink() or not path.is_file():
        raise not_found()
    # Belt and braces: the resolved file must sit inside the resolved artifacts/<kind> tree.
    base = (root / kind).resolve()
    if not path.resolve().is_relative_to(base):
        raise not_found()
    return FileResponse(path, media_type="application/json")


_FILE_RESPONSES: dict[int | str, dict[str, Any]] = {
    200: {"content": {"application/json": {"schema": {"type": "object"}}}},
    **error_responses(404),
}


@research_router.get(
    "/runs/{run_id}/{filename}", response_class=FileResponse, responses=_FILE_RESPONSES
)
def get_run_file(run_id: str, filename: str, root: Root) -> FileResponse:
    """One allowlisted JSON file of a run, unchanged. 404 for anything else."""
    return _serve(root, "runs", run_id, filename)


@research_router.get(
    "/comparisons/{comparison_id}/{filename}",
    response_class=FileResponse,
    responses=_FILE_RESPONSES,
)
def get_comparison_file(comparison_id: str, filename: str, root: Root) -> FileResponse:
    """comparison.json of a paired comparison, unchanged. 404 for anything else."""
    return _serve(root, "comparisons", comparison_id, filename)


@research_router.get(
    "/analyses/{analysis_id}/{filename}", response_class=FileResponse, responses=_FILE_RESPONSES
)
def get_analysis_file(analysis_id: str, filename: str, root: Root) -> FileResponse:
    """One allowlisted JSON file of an analysis, unchanged. 404 for anything else."""
    return _serve(root, "analyses", analysis_id, filename)
