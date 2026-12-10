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
    assert set(post) == {"201", "400", "404", "413", "415", "422", "500"}
    assert "ComparisonReport" in spec["components"]["schemas"]


def test_rules_route_serves_profile_rules_and_404s_for_mock(
    make_client: Callable[..., TestClient],
) -> None:
    from textstyle_api.scoring import MockScorer, ModelProfile
    from textstyle_core.schemas import ComparisonReport

    class _Pipe:
        def __call__(self, *a: object, **k: object) -> ComparisonReport:
            raise AssertionError("not called")

        def rules(self) -> dict[str, object]:
            return {
                "irc": {
                    "calibration_population": "synthetic irc",
                    "min_known": 10,
                    "min_questioned": 5,
                    "max_known_used": 25,
                    "max_questioned_used": 25,
                    "bands": [],
                }
            }

    real = ModelProfile("real", "v1", False, "synthetic", MockScorer(), pipeline=_Pipe())
    client = make_client(profiles={"real": real})
    r = client.get("/v1/models/real/rules")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["registers"]["irc"]["min_known"] == 10
    assert "irc" not in body["unsupported_registers"] and "essay" in body["unsupported_registers"]
    assert make_client().get("/v1/models/mock/rules").status_code == 404
    assert client.get("/v1/models/nope/rules").status_code == 404
