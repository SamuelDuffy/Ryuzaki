"""Settings > Methods and validation > Multiple authors: Codex's Phase 06 research results,
read-only (EXPERIMENTAL research diagnostic, never case-facing).

`GET /v1/research/phase06` reads `phase06_followup/results.json` and the Phase 06 row of
`HANDOFF.md` from the forensic research folder: `app.state.forensic_research_dir`, else
RYUZAKI_FORENSIC_RESEARCH_DIR, else `<repo>/experiments/forensic_research` (Codex's lane; it is
not committed to this repository). Every number in the response is a value of that file,
passed through without rounding or derivation; the HANDOFF "Build now" and "Withhold" cells are
passed through as text. An absent or malformed file answers `status: "unavailable"` with a
reason, never a number. Aggregate benchmark figures only: no document, sentence or text.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError

RESEARCH_DIR_ENV = "RYUZAKI_FORENSIC_RESEARCH_DIR"
RESULTS = "phase06_followup/results.json"
HANDOFF = "HANDOFF.md"
_REPO_ROOT = Path(__file__).resolve().parents[3]
_MAX_BYTES = 1_000_000
MODELS: tuple[str, ...] = ("context", "logistic", "style_only", "all_boundary", "no_boundary")

research_phase06_router = APIRouter(prefix="/v1/research", tags=["research"])


class _File(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)


class _Metric(_File):
    transitions: int
    truth_positive: int
    predicted_positive: int
    true_positive: int
    f1: float
    accuracy: float


class _Slice(_File):
    documents: int
    components: int
    metrics: dict[str, _Metric]
    context_minus_logistic_ci95: tuple[float, float]
    context_minus_all_boundary_ci95: tuple[float, float]


class _Results(_File):
    protocol_sha256: str
    archive_sha256: str
    archive_exclusions: dict[str, int]
    cross_partition_components: int
    duplicate_exclusions: dict[str, int]
    split_counts: dict[str, int]
    evaluation: dict[str, _Slice]


class Phase06Metric(BaseModel):
    model: str
    transitions: int
    truth_positive: int
    predicted_positive: int
    true_positive: int
    f1: float
    accuracy: float


class Phase06Slice(BaseModel):
    name: str
    documents: int
    components: int
    metrics: list[Phase06Metric]
    context_minus_logistic_ci95: tuple[float, float]
    context_minus_all_boundary_ci95: tuple[float, float]


class Phase06Gate(BaseModel):
    status: Literal["available", "unavailable"]
    source: str = HANDOFF
    build_now: str | None = None
    withhold: str | None = None


class Phase06Research(BaseModel):
    """Codex's Phase 06 aggregate results as the file states them, or `unavailable`."""

    status: Literal["available", "unavailable"]
    reason: Literal["not_found", "malformed", "too_large"] | None = None
    source: str = RESULTS
    file_sha256: str | None = None
    protocol_sha256: str | None = None
    archive_sha256: str | None = None
    archive_exclusions: dict[str, int] = Field(default_factory=dict)
    cross_partition_components: int | None = None
    duplicate_exclusions: dict[str, int] = Field(default_factory=dict)
    split_counts: dict[str, int] = Field(default_factory=dict)
    slices: list[Phase06Slice] = Field(default_factory=list)
    gate: Phase06Gate


def research_dir(request: Request) -> Path:
    d = getattr(request.app.state, "forensic_research_dir", None)
    if d is None and (env := os.environ.get(RESEARCH_DIR_ENV)):
        d = Path(env)
    return Path(d) if d is not None else _REPO_ROOT / "experiments" / "forensic_research"


def _read(path: Path) -> bytes | None:
    try:
        if path.stat().st_size > _MAX_BYTES:
            raise OverflowError
        return path.read_bytes()
    except (FileNotFoundError, NotADirectoryError, IsADirectoryError, PermissionError):
        return None


def handoff_gate(root: Path) -> Phase06Gate:
    """The Phase 06 row's "Build now" and "Withhold" cells of HANDOFF.md, as written."""
    try:
        raw = _read(root / HANDOFF)
    except OverflowError:
        raw = None
    if raw is None:
        return Phase06Gate(status="unavailable")
    lines = raw.decode("utf-8", errors="replace").splitlines()
    header = next((ln for ln in lines if ln.startswith("|") and "Withhold" in ln), None)
    row = next((ln for ln in lines if ln.startswith("| Phase 06")), None)
    if header is None or row is None:
        return Phase06Gate(status="unavailable")
    names = [c.strip() for c in header.strip().strip("|").split("|")]
    cells = [c.strip() for c in row.strip().strip("|").split("|")]
    build = next((i for i, n in enumerate(names) if n.startswith("Build now")), None)
    hold = next((i for i, n in enumerate(names) if n.startswith("Withhold")), None)
    if build is None or hold is None or len(cells) != len(names):
        return Phase06Gate(status="unavailable")
    return Phase06Gate(status="available", build_now=cells[build], withhold=cells[hold])


def load_phase06(root: Path) -> Phase06Research:
    gate = handoff_gate(root)
    try:
        raw = _read(root / RESULTS)
    except OverflowError:
        return Phase06Research(status="unavailable", reason="too_large", gate=gate)
    if raw is None:
        return Phase06Research(status="unavailable", reason="not_found", gate=gate)
    try:
        data = _Results.model_validate(json.loads(raw))
    except (json.JSONDecodeError, UnicodeDecodeError, ValidationError):
        return Phase06Research(status="unavailable", reason="malformed", gate=gate)
    order = ["pooled", *sorted(k for k in data.evaluation if k != "pooled")]
    slices = [
        Phase06Slice(
            name=name,
            documents=s.documents,
            components=s.components,
            metrics=[
                Phase06Metric(model=m, **s.metrics[m].model_dump())
                for m in MODELS
                if m in s.metrics
            ],
            context_minus_logistic_ci95=s.context_minus_logistic_ci95,
            context_minus_all_boundary_ci95=s.context_minus_all_boundary_ci95,
        )
        for name in order
        if (s := data.evaluation.get(name)) is not None
    ]
    return Phase06Research(
        status="available",
        file_sha256=hashlib.sha256(raw).hexdigest(),
        protocol_sha256=data.protocol_sha256,
        archive_sha256=data.archive_sha256,
        archive_exclusions=data.archive_exclusions,
        cross_partition_components=data.cross_partition_components,
        duplicate_exclusions=data.duplicate_exclusions,
        split_counts=data.split_counts,
        slices=slices,
        gate=gate,
    )


@research_phase06_router.get(
    "/phase06",
    response_model=Phase06Research,
    summary="Codex's Phase 06 boundary research results, read-only (experimental research "
    "diagnostic; unavailable when the file is absent)",
)
def phase06_results(request: Request, response: Response) -> Phase06Research:
    response.headers["Cache-Control"] = "no-store"
    return load_phase06(research_dir(request))
