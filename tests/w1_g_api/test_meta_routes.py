"""Health, models, demo examples, request IDs, error schema, OpenAPI export."""

from __future__ import annotations

from collections.abc import Callable

from fastapi.testclient import TestClient
from textstyle_api.openapi_export import SPEC_PATH, render_spec


def test_health_live(client: TestClient) -> None:
    r = client.get("/v1/health/live")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_health_ready(client: TestClient) -> None:
    r = client.get("/v1/health/ready")
    assert r.status_code == 200
    assert r.json() == {"status": "ready"}


def test_health_ready_503_without_models(make_client: Callable[..., TestClient]) -> None:
    r = make_client(profiles={}).get("/v1/health/ready")
    assert r.status_code == 503
    assert r.json()["code"] == "unavailable"


def test_models_are_labelled_mock(client: TestClient) -> None:
    r = client.get("/v1/models")
    assert r.status_code == 200
    [model] = r.json()["models"]
    assert model["is_mock"] is True
    assert "mock" in model["model_version"]
    assert model["calibrated"] is False
    assert model["calibration_population"] is None
    assert model["score_semantics"] == "uncalibrated_similarity"


def test_demo_examples_round_trip(client: TestClient) -> None:
    r = client.get("/v1/demo/examples")
    assert r.status_code == 200
    examples = r.json()["examples"]
    assert {e["example_id"] for e in examples} == {
        "same-persona-cross-topic",
        "different-persona-cross-topic",
        "insufficient-input",
    }
    reasons = {}
    for e in examples:
        assert e["run_category"] == "DEMO_FIXTURE"
        files = {
            k: (e[k]["filename"], e[k]["content"].encode(), e[k]["media_type"])
            for k in ("file_a", "file_b")
        }
        data = {
            "speaker_a": e["speaker_a"],
            "speaker_b": e["speaker_b"],
            "model_profile": e["model_profile"],
        }
        created = client.post("/v1/comparisons", files=files, data=data)
        assert created.status_code == 201, created.text
        report = client.get(f"/v1/comparisons/{created.json()['job_id']}/report").json()
        reasons[e["example_id"]] = report["report"]["abstention_reason"]
    assert reasons == {
        "same-persona-cross-topic": "no_validated_decision_policy",
        "different-persona-cross-topic": "no_validated_decision_policy",
        "insufficient-input": "insufficient_input",
    }


def test_request_id_echoed_or_generated(client: TestClient) -> None:
    r = client.get("/v1/health/live", headers={"X-Request-ID": "abc-123"})
    assert r.headers["X-Request-ID"] == "abc-123"
    generated = client.get("/v1/health/live").headers["X-Request-ID"]
    assert len(generated) == 32
    bad = client.get("/v1/health/live", headers={"X-Request-ID": "no spaces allowed!"})
    assert bad.headers["X-Request-ID"] != "no spaces allowed!"


def test_error_body_carries_request_id(client: TestClient) -> None:
    r = client.get("/v1/nope", headers={"X-Request-ID": "rid-1"})
    assert r.status_code == 404
    assert r.json() == {"code": "not_found", "message": "Not found.", "request_id": "rid-1"}


def test_committed_openapi_matches_app() -> None:
    assert SPEC_PATH.read_text(encoding="utf-8") == render_spec(), (
        "apps/api/openapi.json is stale: run `uv run python -m textstyle_api.openapi_export`"
    )


def test_openapi_documents_error_schema_not_default_422() -> None:
    import json

    spec = json.loads(render_spec())
    assert "HTTPValidationError" not in spec["components"]["schemas"]
    post = spec["paths"]["/v1/comparisons"]["post"]["responses"]
    assert set(post) == {"201", "400", "413", "415", "422", "500"}
    assert "ComparisonReport" in spec["components"]["schemas"]
