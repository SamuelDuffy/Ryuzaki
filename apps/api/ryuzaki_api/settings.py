"""Runtime settings and the injectable clock."""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

from ryuzaki_core.quality import QualityConfig

from .model_runtime.registry import default_models_dir, default_registry_path

Clock = Callable[[], datetime]

API_VERSION = "0.1.0"
CASES_DIR_ENV = "RYUZAKI_CASES_DIR"
# apps/api/ryuzaki_api/settings.py -> repo root; data/ is gitignored (CLAUDE.md rule 4).
_REPO_ROOT = Path(__file__).resolve().parents[3]


def default_cases_dir() -> Path:
    env = os.environ.get(CASES_DIR_ENV)
    return Path(env) if env else _REPO_ROOT / "data" / "cases"


RADIO_REFERENCE_DIR_ENV = "RYUZAKI_RADIO_REFERENCE_DIR"
_SYNTHETIC_RADIO_REFERENCE = (
    _REPO_ROOT
    / "tests"
    / "fixtures"
    / "synthetic_only"
    / "radio_reference"
    / "reference"
    / "harbour-synthetic-v1"
)


def default_radio_reference_dir() -> Path:
    """The offline tower and BSSID reference (gap 10): `RYUZAKI_RADIO_REFERENCE_DIR`, else an
    imported reference in data/reference/radio/ (gitignored, written by
    scripts/import_radio_reference.py), else the synthetic fixture. Every lookup names the
    reference it read, including whether it is synthetic."""
    env = os.environ.get(RADIO_REFERENCE_DIR_ENV)
    if env:
        return Path(env)
    imported = _REPO_ROOT / "data" / "reference" / "radio"
    return imported if (imported / "reference.json").is_file() else _SYNTHETIC_RADIO_REFERENCE


MODEL_ENDPOINT_ENV = "RYUZAKI_MODEL_ENDPOINT"
MODEL_REVISION_ENV = "RYUZAKI_MODEL_REVISION"
MODEL_DEPLOYMENT_ENV = "RYUZAKI_MODEL_DEPLOYMENT"


def _deployment(value: str | None) -> Literal["workstation", "agency_server"]:
    if value in (None, "", "workstation"):
        return "workstation"
    if value == "agency_server":
        return "agency_server"
    raise ValueError(f"{MODEL_DEPLOYMENT_ENV} must be workstation or agency_server")


BUILD_COMMIT_ENV = "RYUZAKI_BUILD_COMMIT"
UNPINNED_BUILD_PREFIX = "textstyle-api "
"""The fallback build id (`textstyle-api <API version>`) names a release, not the code: any
checkout with the same version constants reports it."""


def default_code_version() -> str:
    """The build id recorded with every comparison (and compared by a manifest replay)."""
    return os.environ.get(BUILD_COMMIT_ENV) or f"{UNPINNED_BUILD_PREFIX}{API_VERSION}"


def build_is_pinned(build_id: str) -> bool:
    """Whether a build id pins the code (RYUZAKI_BUILD_COMMIT was set), not just the version."""
    return not build_id.startswith(UNPINNED_BUILD_PREFIX)


def utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class Settings:
    max_file_bytes: int = 2 * 1024 * 1024
    session_ttl: timedelta = timedelta(hours=1)
    job_ttl: timedelta = timedelta(hours=1)
    cookie_secure: bool = False  # True behind HTTPS; False so local http dev works.
    # Browser origins allowed to call the API with the session cookie (CORS, credentials on).
    cors_origins: tuple[str, ...] = ("http://localhost:3000",)
    # Quality-gate thresholds. Core defaults (20 messages, 256 tokens, 2 windows) are provisional
    # placeholders; validation (W3-A runs 3-7, X11) shows >= 5 questioned messages is usable,
    # including short SMS/IRC lines, and the luar pipeline enforces the calibrated known/questioned
    # ranges itself. So the API blocks only below the validated 5-message minimum (2026-11-25).
    # Only the validated message minimum blocks; token/window counts stay as visible warnings
    # (5 short SMS lines fill no 128-token quality window, yet validation shows they are usable).
    quality: QualityConfig = field(
        default_factory=lambda: QualityConfig(
            min_messages=5,
            min_tokens=0,
            min_windows=1,
            blocking_warnings=frozenset({"very_few_messages"}),
        )
    )

    # Saved cases (F3): uploaded bytes and case metadata on this machine, deleted at the deadline.
    cases_dir: Path = field(default_factory=default_cases_dir)
    case_retention_days: int = 30
    max_case_retention_days: int = 365
    max_case_files: int = 100
    # Intake queue (RP02). Chat and text files keep `max_file_bytes`; an image, PDF, media or
    # unsupported file may be up to `max_artifact_bytes`. A batch is bounded in items and in
    # declared bytes, a case holds a few open batches, and an idle batch is abandoned (its
    # staged bytes purged) after `intake_idle_abandon`.
    max_artifact_bytes: int = 25 * 1024 * 1024
    intake_max_items: int = 100
    intake_max_open_batches: int = 3
    intake_max_batch_bytes: int = 200 * 1024 * 1024
    intake_idle_abandon: timedelta = timedelta(hours=24)
    # One background worker thread per app probes and commits stored items. Tests set False
    # and drive `IntakeRunner.step()` themselves.
    intake_worker: bool = True
    # Investigation jobs (AI-1): a local model agent is off unless a loopback endpoint and a
    # pinned model revision are set; the deterministic baseline needs neither.
    investigation_model_endpoint: str | None = field(
        default_factory=lambda: os.environ.get(MODEL_ENDPOINT_ENV) or None
    )
    investigation_model_revision: str | None = field(
        default_factory=lambda: os.environ.get(MODEL_REVISION_ENV) or None
    )
    # Local model runtime (AI-RT): the registry of pinned models, the folder of verified
    # installs, and the deployment boundary (`workstation` or `agency_server`).
    model_registry_path: Path = field(default_factory=default_registry_path)
    models_dir: Path = field(default_factory=default_models_dir)
    model_deployment: Literal["workstation", "agency_server"] = field(
        default_factory=lambda: _deployment(os.environ.get(MODEL_DEPLOYMENT_ENV))
    )

    # Offline tower and BSSID reference (gap 10): one folder, never fetched online.
    radio_reference_dir: Path = field(default_factory=default_radio_reference_dir)

    @property
    def max_request_bytes(self) -> int:
        # Two files plus multipart framing and small form fields.
        return 2 * self.max_file_bytes + 64 * 1024
