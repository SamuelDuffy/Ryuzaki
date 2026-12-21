"""Phase 07 evidence-channel fusion benchmark (research only): Codex's aggregate results, as read.

`GET /v1/research/fusion-benchmark` serves the aggregate `results.json` of the exploratory Wiki
Talk ablation (experiments/forensic_research/fusion_wiki/, Codex's lane, read-only). Every number
in the response is copied from that file unchanged and the file's SHA-256 is returned with it;
nothing is estimated, rounded or filled in. A field the file lacks is null. Without the file, or
with a file that is not the expected shape, the route answers status "unavailable" with a reason.

The release gate (HANDOFF.md, Phase 07) is stated with each check that the file can decide; a
check the file cannot decide is null, never assumed. The gate is not met by this study, and the
case workspace never receives a fused score, likelihood ratio or threshold from it.

The file path comes from `app.state.fusion_results_path`, else RYUZAKI_FUSION_RESULTS, else the
repository's experiments/forensic_research/fusion_wiki/results.json.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel

FUSION_RESULTS_ENV = "RYUZAKI_FUSION_RESULTS"
_REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_RESULTS = _REPO_ROOT / "experiments" / "forensic_research" / "fusion_wiki" / "results.json"
SOURCE_NAME = "experiments/forensic_research/fusion_wiki/results.json"

PRIMARY_BASELINE = "lexical"
PRIMARY_CANDIDATE = "lexical_fusion"
FALSE_DECISION_LIMIT = 0.05
COVERAGE_DECLINE_LIMIT = 0.05

GATE_TEXT = (
    "Fused LRs and thresholds stay withheld until a fresh, verified writer cohort at realistic "
    "text lengths, against a strong frozen textual comparator, shows a positive paired Cllr "
    "improvement with interval support, upper 95% bounds of at most 5% for both false "
    "SUPPORTS and false INCONSISTENT, and no shortcut or material coverage failure."
)

ArmRole = Literal["baseline", "candidate", "ablation", "control"]
# The arms the protocol defines (fusion_wiki/PROTOCOL.md): which channels feed each, and its role.
ARMS: tuple[tuple[str, str, tuple[str, ...], ArmRole, str], ...] = (
    ("lexical", "Lexical only", ("lexical",), "baseline", "Fixed character n-gram cosine."),
    (
        "lexical_fusion",
        "Lexical + temporal + reply",
        ("lexical", "temporal", "reply"),
        "candidate",
        "Primary contrast against lexical only.",
    ),
    ("lexical_time", "Lexical + temporal", ("lexical", "temporal"), "ablation", "Time ablation."),
    ("lexical_reply", "Lexical + reply", ("lexical", "reply"), "ablation", "Reply ablation."),
    (
        "metadata_only",
        "Metadata only",
        ("temporal", "reply"),
        "control",
        "Shortcut control: no text.",
    ),
    (
        "availability_only",
        "Reply availability only",
        ("reply availability",),
        "control",
        "Shortcut control: whether a reply exists.",
    ),
    (
        "permuted_metadata",
        "Lexical + permuted metadata",
        ("lexical", "temporal (permuted)", "reply (permuted)"),
        "control",
        "Metadata swapped within blocks.",
    ),
)

fusion_router = APIRouter(prefix="/v1/research", tags=["research"])


class FusionArm(BaseModel):
    arm_id: str
    label: str
    channels: list[str]
    role: ArmRole
    note: str
    in_file: bool
    cllr: float | None = None
    auc: float | None = None
    coverage: float | None = None
    false_supports: float | None = None
    false_inconsistent: float | None = None
    delta_cllr: float | None = None
    """Paired change in Cllr against lexical only (negative is an improvement)."""
    delta_cllr_interval: list[float] | None = None
    """Paired 95% percentile interval over evaluation blocks, as the file states it."""


class FusionPartition(BaseModel):
    name: Literal["train", "calibration", "evaluation"]
    blocks: int | None = None
    distinct_accounts: int | None = None


class GateCheck(BaseModel):
    check_id: str
    requirement: str
    met: bool | None
    """None: the file cannot decide it."""
    basis: str


class FusionGate(BaseModel):
    text: str
    met: bool
    checks: list[GateCheck]


class FusionBenchmark(BaseModel):
    status: Literal["ok", "unavailable"]
    reason: str | None = None
    source_file: str = SOURCE_NAME
    source_sha256: str | None = None
    study_status: str | None = None
    archive_sha256: str | None = None
    archive_rows: int | None = None
    eligible_threads: int | None = None
    matched_blocks: int | None = None
    partitions: list[FusionPartition] = []
    arms: list[FusionArm] = []
    primary_baseline: str = PRIMARY_BASELINE
    primary_candidate: str = PRIMARY_CANDIDATE
    channel_availability: str | None = None
    """None: the file reports no per-channel availability counts."""
    gate: FusionGate


def _results_path(request: Request) -> Path:
    p = getattr(request.app.state, "fusion_results_path", None)
    if p is None and (env := os.environ.get(FUSION_RESULTS_ENV)):
        p = env
    return Path(p) if p else DEFAULT_RESULTS


def _num(v: Any) -> float | None:
    if isinstance(v, bool) or not isinstance(v, int | float) or not math.isfinite(v):
        return None
    return float(v)


def _int(v: Any) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def _interval(v: Any) -> list[float] | None:
    if isinstance(v, list) and len(v) == 2:
        lo, hi = _num(v[0]), _num(v[1])
        if lo is not None and hi is not None:
            return [lo, hi]
    return None


def _arm(
    arm_id: str, label: str, channels: tuple[str, ...], role: ArmRole, note: str, raw: Any
) -> FusionArm:
    r = raw if isinstance(raw, dict) else {}
    return FusionArm(
        arm_id=arm_id,
        label=label,
        channels=list(channels),
        role=role,
        note=note,
        in_file=isinstance(raw, dict),
        cllr=_num(r.get("cllr")),
        auc=_num(r.get("auc")),
        coverage=_num(r.get("coverage")),
        false_supports=_num(r.get("false_supports")),
        false_inconsistent=_num(r.get("false_inconsistent")),
        delta_cllr=_num(r.get("delta_cllr")),
        delta_cllr_interval=_interval(r.get("paired_95_interval")),
    )


def _false_check(check_id: str, name: str, rate: float | None) -> GateCheck:
    req = f"Upper 95% bound of {name} at most 5%"
    if rate is None:
        return GateCheck(check_id=check_id, requirement=req, met=None, basis="Not in the file.")
    if rate > FALSE_DECISION_LIMIT:
        return GateCheck(
            check_id=check_id,
            requirement=req,
            met=False,
            basis="The point rate in the file is already above 5%, so its upper bound is too.",
        )
    return GateCheck(
        check_id=check_id,
        requirement=req,
        met=None,
        basis="The file reports the point rate only, not its upper bound.",
    )


def gate(study_status: str | None, arms: dict[str, FusionArm]) -> FusionGate:
    """The HANDOFF Phase 07 gate, each check decided from the file or left undecided."""
    base, cand = arms.get(PRIMARY_BASELINE), arms.get(PRIMARY_CANDIDATE)
    checks: list[GateCheck] = []
    ci = cand.delta_cllr_interval if cand else None
    checks.append(
        GateCheck(
            check_id="paired_cllr_gain",
            requirement="Paired candidate-minus-baseline Cllr with an upper 95% bound below 0",
            met=None if ci is None else ci[1] < 0,
            basis="Not in the file."
            if ci is None
            else "The upper bound of the paired interval in the file is "
            + ("below 0." if ci[1] < 0 else "not below 0: the interval does not support a gain."),
        )
    )
    checks.append(
        _false_check("false_supports", "false SUPPORTS", cand.false_supports if cand else None)
    )
    checks.append(
        _false_check(
            "false_inconsistent", "false INCONSISTENT", cand.false_inconsistent if cand else None
        )
    )
    cov = (
        None
        if not base or not cand or base.coverage is None or cand.coverage is None
        else base.coverage - cand.coverage <= COVERAGE_DECLINE_LIMIT
    )
    checks.append(
        GateCheck(
            check_id="coverage",
            requirement="Coverage declines by at most 5 percentage points against lexical only",
            met=cov,
            basis="Not in the file."
            if cov is None
            else "Compares the two coverage values in the file.",
        )
    )
    checks.append(
        GateCheck(
            check_id="shortcut_controls",
            requirement="No shortcut failure in the metadata, availability and permuted controls",
            met=None,
            basis="The file reports the controls; no frozen rule decides them. Review below.",
        )
    )
    if study_status is None:
        fresh, why = None, "The file states no study status."
    elif "seen" in study_status:
        fresh, why = False, f"The file's status is {study_status}: a previously examined archive."
    else:
        fresh, why = None, f"The file's status is {study_status}; the cohort needs verifying."
    checks.append(
        GateCheck(
            check_id="fresh_cohort",
            requirement="A fresh, independently verified writer cohort",
            met=fresh,
            basis=why,
        )
    )
    return FusionGate(text=GATE_TEXT, met=all(c.met is True for c in checks), checks=checks)


def _unavailable(reason: str) -> FusionBenchmark:
    return FusionBenchmark(
        status="unavailable", reason=reason, gate=FusionGate(text=GATE_TEXT, met=False, checks=[])
    )


def read_benchmark(path: Path) -> FusionBenchmark:
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return _unavailable("The fusion results file is not on this machine.")
    except OSError:
        return _unavailable("The fusion results file cannot be read.")
    try:
        doc = json.loads(data)
    except (ValueError, UnicodeDecodeError):
        return _unavailable("The fusion results file is not valid JSON.")
    results = doc.get("results") if isinstance(doc, dict) else None
    if not isinstance(results, dict) or not isinstance(results.get(PRIMARY_BASELINE), dict):
        return _unavailable("The fusion results file has no lexical baseline results.")
    arms = {a[0]: _arm(*a, results.get(a[0])) for a in ARMS}
    blocks = doc.get("train_cal_eval_blocks")
    accounts = doc.get("train_cal_eval_distinct_accounts")
    names: tuple[Literal["train", "calibration", "evaluation"], ...] = (
        "train",
        "calibration",
        "evaluation",
    )
    partitions = [
        FusionPartition(
            name=n,
            blocks=_int(blocks[i]) if isinstance(blocks, list) and len(blocks) == 3 else None,
            distinct_accounts=_int(accounts[i])
            if isinstance(accounts, list) and len(accounts) == 3
            else None,
        )
        for i, n in enumerate(names)
    ]
    study = doc.get("status") if isinstance(doc.get("status"), str) else None
    return FusionBenchmark(
        status="ok",
        source_sha256=hashlib.sha256(data).hexdigest(),
        study_status=study,
        archive_sha256=doc.get("archive_sha256")
        if isinstance(doc.get("archive_sha256"), str)
        else None,
        archive_rows=_int(doc.get("archive_rows")),
        eligible_threads=_int(doc.get("eligible_threads")),
        matched_blocks=_int(doc.get("matched_blocks")),
        partitions=partitions,
        arms=[arms[a[0]] for a in ARMS],
        channel_availability=None,
        gate=gate(study, arms),
    )


@fusion_router.get(
    "/fusion-benchmark",
    response_model=FusionBenchmark,
    summary="Phase 07 evidence-channel fusion benchmark (aggregate research results, read-only)",
)
def fusion_benchmark(request: Request, response: Response) -> FusionBenchmark:
    response.headers["Cache-Control"] = "no-store"
    return read_benchmark(_results_path(request))
