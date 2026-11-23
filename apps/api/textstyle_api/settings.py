"""Runtime settings and the injectable clock."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from textstyle_core.quality import QualityConfig

Clock = Callable[[], datetime]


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
    # Quality-gate thresholds. Core defaults are provisional, not validation-selected.
    quality: QualityConfig = field(default_factory=QualityConfig)

    @property
    def max_request_bytes(self) -> int:
        # Two files plus multipart framing and small form fields.
        return 2 * self.max_file_bytes + 64 * 1024
