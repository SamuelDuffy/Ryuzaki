"""ER08 research diagnostic: Codex's accommodation pilot results (Methods and validation).

`GET /v1/research/accommodation` reads Codex's `results.json` (the exploratory Wiki Talk pilot,
`experiments/forensic_research/accommodation/`) and returns its numbers unchanged, with the
file it read, that file's SHA-256, the measure definitions and the unmet HANDOFF gate. No number
is computed or stored here. The file is Codex's and is not part of this repository's release:
when it is absent or does not have the expected shape the route answers `unavailable` with the
reason, never a placeholder.

The file comes from `app.state.er08_results_path`, else RYUZAKI_ER08_RESULTS, else the
checkout's `experiments/forensic_research/accommodation/results.json`.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from ryuzaki_core.schemas.accommodation import ALTERNATIVES, NOT_CLAIMED

from .settings import _REPO_ROOT

RESULTS_ENV = "RYUZAKI_ER08_RESULTS"
DEFAULT_RESULTS = Path("experiments/forensic_research/accommodation/results.json")
MAX_BYTES = 64_000

GATE = (
    "Withhold causal influence, identity and general accommodation claims. Collect a larger, "
    "fresh independently verified set with explicit conversation links, matching and lead/lag "
    "placebo tests. Make the dyad and thread dependence part of the frozen inference plan."
)
"""HANDOFF.md, ER08, "Withhold and next evidence" (text only)."""
BUILD_NOW = "Matched-window selection, source review and coverage accounting."
MEASURES: dict[str, str] = {
    "all": "Pronouns, initial capitals, terminal exclamation, log length",
    "without_length": "Excluding length",
    "punctuation": "Terminal exclamation only",
}
"""The pilot's predeclared feature views (its RESULTS.md table)."""
QUANTITY = (
    "Change from the early to the late window in the focal account's profile match to the "
    "partner minus its match to the matched third-party control, averaged over dyads."
)

research_accommodation_router = APIRouter(prefix="/v1/research", tags=["research"])


class _Strict(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class PilotMeasure(_Strict):
    mean_contrast: float
    bootstrap_ci95: tuple[float, float]
    two_sided_time_shuffle_tail: float = Field(ge=0, le=1)


class PilotResults(_Strict):
    """The shape of Codex's results.json (extra keys are refused, so a changed file is noticed)."""

    archive_rows: int = Field(ge=0)
    candidate_dyads: int = Field(ge=0)
    four_replies_and_minimum_gap: int = Field(ge=0)
    disjoint_dyads: int = Field(ge=0)
    status: str = Field(max_length=40)
    median_gap_days: float | None = None
    measures: dict[str, PilotMeasure] | None = None


class MeasureRow(_Strict):
    view: str
    definition: str
    mean_contrast: float
    bootstrap_ci95: tuple[float, float]
    two_sided_time_shuffle_tail: float


class AccommodationResearchResponse(_Strict):
    status: Literal["ok", "unavailable"]
    reason: str | None = None
    source: str
    """The file read, relative to the checkout when it is inside it, else its file name."""
    source_sha256: str | None = None
    results: PilotResults | None = None
    rows: list[MeasureRow] = []
    quantity: str = QUANTITY
    population: str = (
        "Cornell Wiki Talk public archive (seen), recurring account pairs with explicit replies; "
        "account identifiers are observations, not verified people."
    )
    gate: str = GATE
    build_now: str = BUILD_NOW
    alternatives: list[str] = list(ALTERNATIVES)
    not_claimed: list[str] = list(NOT_CLAIMED)


def _path(request: Request) -> Path:
    p = getattr(request.app.state, "er08_results_path", None)
    if p is None and (env := os.environ.get(RESULTS_ENV)):
        p = env
    return Path(p) if p else _REPO_ROOT / DEFAULT_RESULTS


def _shown(p: Path) -> str:
    try:
        return p.resolve().relative_to(_REPO_ROOT.resolve()).as_posix()
    except ValueError:
        return p.name


@research_accommodation_router.get(
    "/accommodation",
    response_model=AccommodationResearchResponse,
    summary="ER08 accommodation pilot results (Codex), read-only research diagnostic",
)
def accommodation_research(request: Request, response: Response) -> AccommodationResearchResponse:
    response.headers["Cache-Control"] = "no-store"
    p = _path(request)
    shown = _shown(p)
    if not p.is_file():
        return AccommodationResearchResponse(
            status="unavailable", reason="The pilot's results file is not present.", source=shown
        )
    data = p.read_bytes()[: MAX_BYTES + 1]
    if len(data) > MAX_BYTES:
        return AccommodationResearchResponse(
            status="unavailable", reason="The results file is larger than expected.", source=shown
        )
    digest = hashlib.sha256(data).hexdigest()
    try:
        results = PilotResults.model_validate_json(data)
    except ValidationError:
        return AccommodationResearchResponse(
            status="unavailable",
            reason="The results file does not have the expected shape.",
            source=shown,
            source_sha256=digest,
        )
    rows = [
        MeasureRow(
            view=view,
            definition=MEASURES.get(view, view),
            mean_contrast=m.mean_contrast,
            bootstrap_ci95=m.bootstrap_ci95,
            two_sided_time_shuffle_tail=m.two_sided_time_shuffle_tail,
        )
        for view, m in (results.measures or {}).items()
    ]
    return AccommodationResearchResponse(
        status="ok", source=shown, source_sha256=digest, results=results, rows=rows
    )
