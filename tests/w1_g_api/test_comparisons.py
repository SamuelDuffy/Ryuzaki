"""Comparisons, report, delete, ownership (404-not-owned) and TTL. Synthetic text only."""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from textstyle_api.scoring import ModelProfile
from textstyle_api.settings import Settings
from textstyle_core.schemas import ComparisonReport, ComponentScore, Corpus

CreateJob = Callable[[TestClient], str]
MakeChat = Callable[..., str]
FilesFn = Callable[..., Any]


def test_create_comparison(
    client: TestClient, make_chat: MakeChat, comparison_files: FilesFn
) -> None:
    chat = make_chat({"Alpha Synth": 48, "Beta Synth": 48})
    r = client.post(
        "/v1/comparisons",
        files=comparison_files(chat, chat),
        data={"speaker_a": "Alpha Synth", "speaker_b": "Beta Synth"},
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert r.headers["Location"] == f"/v1/comparisons/{body['job_id']}"
    assert "textstyle_session" in r.cookies
    assert body["status"] == "INCONCLUSIVE"
    assert body["stages_completed"] == ["VALIDATED", "PREPROCESSED", "SCORED", "REPORTED"]
    assert "mock" in body["model_version"]
    assert body["warnings"]


def test_get_status_and_report(client: TestClient, create_job: CreateJob) -> None:
    job_id = create_job(client)
    status = client.get(f"/v1/comparisons/{job_id}")
    assert status.status_code == 200
    assert status.json()["job_id"] == job_id

    r = client.get(f"/v1/comparisons/{job_id}/report")
    assert r.status_code == 200
    body = r.json()
    report = ComparisonReport.model_validate(body["report"])
    assert report.decision == "INCONCLUSIVE"
    assert report.abstention_reason == "no_validated_decision_policy"
    assert report.calibrated_score is None
    assert report.calibration_population is None
    [component] = report.components
    assert component.score_semantics == "uncalibrated_similarity"
    assert "mock" in component.version
    assert component.raw_score is not None and 0.0 <= component.raw_score <= 1.0
    assert "mock" in report.model_versions["scorer"]
    assert report.quality_a.sufficient and report.quality_b.sufficient
    assert body["deletion_deadline"] == status.json()["expires_at"]


def test_insufficient_input_is_inconclusive(
    client: TestClient,
    make_chat: MakeChat,
    comparison_files: FilesFn,
) -> None:
    chat = make_chat({"Alpha Synth": 12, "Beta Synth": 2})
    r = client.post(
        "/v1/comparisons",
        files=comparison_files(chat, chat),
        data={"speaker_a": "Alpha Synth", "speaker_b": "Beta Synth"},
    )
    assert r.status_code == 201
    assert "SCORED" not in r.json()["stages_completed"]
    report = client.get(f"/v1/comparisons/{r.json()['job_id']}/report").json()["report"]
    assert report["decision"] == "INCONCLUSIVE"
    assert report["abstention_reason"] == "insufficient_input"
    assert report["components"] == []
    assert report["quality_b"]["sufficient"] is False


def test_delete_then_404(client: TestClient, create_job: CreateJob) -> None:
    job_id = create_job(client)
    assert client.delete(f"/v1/comparisons/{job_id}").status_code == 204
    assert client.get(f"/v1/comparisons/{job_id}").status_code == 404
    assert client.get(f"/v1/comparisons/{job_id}/report").status_code == 404
    assert client.delete(f"/v1/comparisons/{job_id}").status_code == 404


def test_unknown_job_404(client: TestClient) -> None:
    r = client.get("/v1/comparisons/does-not-exist/report")
    assert r.status_code == 404
    assert r.json()["code"] == "not_found"


@pytest.mark.parametrize(("method", "suffix"), [("GET", ""), ("GET", "/report"), ("DELETE", "")])
def test_not_owned_is_404(
    make_client: Callable[..., TestClient], create_job: CreateJob, method: str, suffix: str
) -> None:
    owner = make_client()
    job_id = create_job(owner)
    # Same app, different session: must look exactly like a missing job.
    intruder = TestClient(owner.app, raise_server_exceptions=False)
    r = intruder.request(method, f"/v1/comparisons/{job_id}{suffix}")
    missing = intruder.request(method, f"/v1/comparisons/no-such-job{suffix}")
    assert r.status_code == 404
    assert {k: v for k, v in r.json().items() if k != "request_id"} == {
        k: v for k, v in missing.json().items() if k != "request_id"
    }
    # The owner still sees it (the intruder's delete did nothing).
    assert owner.get(f"/v1/comparisons/{job_id}").status_code == 200


def test_session_ttl_expiry(client: TestClient, create_job: CreateJob, clock: Any) -> None:
    job_id = create_job(client)
    clock.advance(timedelta(minutes=59))
    assert client.get(f"/v1/comparisons/{job_id}").status_code == 200  # refreshes session
    clock.advance(timedelta(minutes=59))
    # Session still alive (sliding), but the job's own TTL (1h from creation) has passed.
    assert client.get(f"/v1/comparisons/{job_id}").status_code == 404


def test_idle_session_expiry_drops_jobs(
    client: TestClient, create_job: CreateJob, clock: Any
) -> None:
    job_id = create_job(client)
    clock.advance(timedelta(hours=1, seconds=1))
    assert client.get(f"/v1/comparisons/{job_id}").status_code == 404


def test_422_speaker_not_found_does_not_echo(
    client: TestClient,
    make_chat: MakeChat,
    comparison_files: FilesFn,
) -> None:
    chat = make_chat({"Alpha Synth": 48})
    r = client.post(
        "/v1/comparisons",
        files=comparison_files(chat, chat),
        data={"speaker_a": "Alpha Synth", "speaker_b": "Zeta Unknownname"},
    )
    assert r.status_code == 422
    assert r.json()["code"] == "speaker_not_found"
    assert "Zeta" not in r.text


def test_422_unknown_model_profile(
    client: TestClient,
    make_chat: MakeChat,
    comparison_files: FilesFn,
) -> None:
    chat = make_chat({"Alpha Synth": 48})
    r = client.post(
        "/v1/comparisons",
        files=comparison_files(chat, chat),
        data={"speaker_a": "Alpha Synth", "speaker_b": "Alpha Synth", "model_profile": "luar"},
    )
    assert r.status_code == 422
    assert r.json()["code"] == "unknown_model_profile"


def test_422_empty_file(client: TestClient, comparison_files: FilesFn) -> None:
    r = client.post(
        "/v1/comparisons",
        files=comparison_files("", ""),
        data={"speaker_a": "A", "speaker_b": "B"},
    )
    assert r.status_code == 422


def test_415_comparison(client: TestClient, comparison_files: FilesFn) -> None:
    r = client.post(
        "/v1/comparisons",
        files=comparison_files("x", "x", name_b="b.docx"),
        data={"speaker_a": "A", "speaker_b": "B"},
    )
    assert r.status_code == 415


def test_413_comparison(
    make_client: Callable[..., TestClient],
    small_settings: Settings,
    comparison_files: FilesFn,
) -> None:
    c = make_client(settings=small_settings)
    r = c.post(
        "/v1/comparisons",
        files=comparison_files("x", "y" * 1001),
        data={"speaker_a": "A", "speaker_b": "B"},
    )
    assert r.status_code == 413


def test_400_missing_speaker(client: TestClient, comparison_files: FilesFn) -> None:
    r = client.post("/v1/comparisons", files=comparison_files("x", "x"), data={"speaker_a": "A"})
    assert r.status_code == 400
    assert r.json()["details"] == [{"loc": ["body", "speaker_b"], "type": "missing"}]


class _BrokenScorer:
    def score(self, corpus_a: Corpus, corpus_b: Corpus) -> ComponentScore:
        raise RuntimeError("scorer exploded")


def broken_profiles() -> dict[str, ModelProfile]:
    return {
        "mock": ModelProfile(
            model_profile="mock",
            model_version="mock-broken",
            is_mock=True,
            description="test",
            scorer=_BrokenScorer(),
        )
    }


def test_scorer_failure_is_500_error_schema(
    make_client: Callable[..., TestClient], make_chat: MakeChat, comparison_files: FilesFn
) -> None:
    c = make_client(profiles=broken_profiles())
    chat = make_chat({"Alpha Synth": 48})
    r = c.post(
        "/v1/comparisons",
        files=comparison_files(chat, chat),
        data={"speaker_a": "Alpha Synth", "speaker_b": "Alpha Synth"},
    )
    assert r.status_code == 500
    assert r.json()["code"] == "internal_error"
    assert "exploded" not in r.text
