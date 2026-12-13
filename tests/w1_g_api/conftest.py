"""Shared fixtures for the W1-G API tests. All text is synthetic."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from textstyle_api.app import create_app
from textstyle_api.scoring import DEFAULT_PROFILE_ENV
from textstyle_api.settings import CASES_DIR_ENV, Settings


@dataclass
class FakeClock:
    now: datetime = datetime(2026, 1, 1, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, delta: timedelta) -> None:
        self.now += delta


def make_chat(speakers: dict[str, int], words: str = "the soup turned out great today") -> str:
    """TXT chat: each speaker writes `n` synthetic lines."""
    lines = []
    k = 0
    for speaker, n in speakers.items():
        for i in range(n):
            lines.append(f"[2026-01-01 10:{k // 60:02d}:{k % 60:02d}] {speaker}: {words} {i}")
            k += 1
    return "\n".join(lines) + "\n"


Files = dict[str, tuple[str, bytes, str]]


def comparison_files(
    a: str | bytes, b: str | bytes, name_a: str = "a.txt", name_b: str = "b.txt"
) -> Files:
    enc = [x.encode() if isinstance(x, str) else x for x in (a, b)]
    return {
        "file_a": (name_a, enc[0], "text/plain"),
        "file_b": (name_b, enc[1], "text/plain"),
    }


@pytest.fixture(name="make_chat")
def make_chat_fixture() -> Callable[..., str]:
    return make_chat


@pytest.fixture(name="comparison_files")
def comparison_files_fixture() -> Callable[..., Files]:
    return comparison_files


@pytest.fixture(autouse=True)
def _isolated_cases_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Every app built in these tests keeps saved cases under tmp, never in data/cases."""
    monkeypatch.setenv(CASES_DIR_ENV, str(tmp_path / "cases"))
    monkeypatch.setenv(DEFAULT_PROFILE_ENV, "mock")


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def make_client(clock: FakeClock) -> Callable[..., TestClient]:
    def factory(**kwargs: Any) -> TestClient:
        app = create_app(clock=clock, **kwargs)
        return TestClient(app, raise_server_exceptions=False)

    return factory


@pytest.fixture
def client(make_client: Callable[..., TestClient]) -> TestClient:
    return make_client()


@pytest.fixture
def small_settings() -> Settings:
    return Settings(max_file_bytes=1000)


@pytest.fixture
def create_job() -> Callable[[TestClient], str]:
    """POST a sufficient comparison and return its job_id."""

    def go(c: TestClient) -> str:
        chat = make_chat({"Alpha Synth": 48, "Beta Synth": 48})
        r = c.post(
            "/v1/comparisons",
            files=comparison_files(chat, chat),
            data={"speaker_a": "Alpha Synth", "speaker_b": "Beta Synth"},
        )
        assert r.status_code == 201, r.text
        job_id: str = r.json()["job_id"]
        return job_id

    return go
