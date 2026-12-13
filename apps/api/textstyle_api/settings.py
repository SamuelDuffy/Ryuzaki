"""Runtime settings and the injectable clock."""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from textstyle_core.quality import QualityConfig

Clock = Callable[[], datetime]

API_VERSION = "0.1.0"
CASES_DIR_ENV = "TEXTSTYLE_CASES_DIR"
# apps/api/textstyle_api/settings.py -> repo root; data/ is gitignored (CLAUDE.md rule 4).
_REPO_ROOT = Path(__file__).resolve().parents[3]


def default_cases_dir() -> Path:
    env = os.environ.get(CASES_DIR_ENV)
    return Path(env) if env else _REPO_ROOT / "data" / "cases"


def default_code_version() -> str:
    """The build id recorded with every comparison (and compared by a manifest replay)."""
    return os.environ.get("TEXTSTYLE_BUILD_COMMIT") or f"textstyle-api {API_VERSION}"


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

    @property
    def max_request_bytes(self) -> int:
        # Two files plus multipart framing and small form fields.
        return 2 * self.max_file_bytes + 64 * 1024
