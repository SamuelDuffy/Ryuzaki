"""Read-only research artifacts (W3-E error explorer): list committed runs and analyses, serve
their summary JSON files unchanged.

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
)
ANALYSIS_FILES: tuple[str, ...] = ("report.json",)

Kind = Literal["runs", "analyses"]
_ALLOWED: dict[str, tuple[str, ...]] = {"runs": RUN_FILES, "analyses": ANALYSIS_FILES}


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


class ResearchRunsResponse(BaseModel):
    root: str
    runs: list[ResearchRun]


class ResearchAnalysis(BaseModel):
    analysis_id: str
    files: list[str]


class ResearchAnalysesResponse(BaseModel):
    root: str
    analyses: list[ResearchAnalysis]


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


@research_router.get("/runs", response_model=ResearchRunsResponse)
def list_runs(root: Root) -> ResearchRunsResponse:
    runs = []
    for name, d in sorted(_entries(root, "runs").items()):
        files = _present(d, RUN_FILES)
        manifest: dict[str, Any] = {}
        if "manifest.json" in files:
            try:
                loaded = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
                manifest = loaded if isinstance(loaded, dict) else {}
            except (OSError, ValueError):
                manifest = {}
        runs.append(
            ResearchRun(
                run_id=name,
                files=files,
                experiment_id=_manifest_field(manifest, "experiment_id"),
                run_category=_manifest_field(manifest, "run_category"),
                dataset_source=_manifest_field(manifest, "dataset_source"),
                generated_at_utc=_manifest_field(manifest, "generated_at_utc"),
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
    "/analyses/{analysis_id}/{filename}", response_class=FileResponse, responses=_FILE_RESPONSES
)
def get_analysis_file(analysis_id: str, filename: str, root: Root) -> FileResponse:
    """One allowlisted JSON file of an analysis, unchanged. 404 for anything else."""
    return _serve(root, "analyses", analysis_id, filename)
