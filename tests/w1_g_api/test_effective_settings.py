"""Settings: GET /v1/settings/effective (read-only) and the case list's exhibit count."""

from __future__ import annotations

from collections.abc import Callable

from fastapi.testclient import TestClient
from ryuzaki_api.settings import Settings


def test_effective_settings_report_what_applies(make_client: Callable[..., TestClient]) -> None:
    c = make_client(settings=Settings(case_retention_days=21, max_case_retention_days=90))
    assert c.post("/v1/cases", json={"name": "Synthetic"}).status_code == 201
    r = c.get("/v1/settings/effective")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["schema_version"] == "effective-settings-v1"
    assert body["retention"]["default_days"] == 21
    assert body["retention"]["max_days"] == 90
    assert body["storage"]["cases_dir_source"] == "environment"
    assert body["storage"]["n_cases"] == 1
    assert body["storage"]["stored_bytes"] > 0
    dep = body["deployment"]
    assert dep["validated_profile_loaded"] is False  # the test app loads the mock only
    assert dep["n_model_profiles"] == 1
    tools = {t["tool_id"]: t for t in body["tools"]}
    assert tools["scoring_profile"]["available"] is False
    assert tools["local_assistant"]["available"] is False
    assert all(t["controlled_by"] and t["when_absent"] for t in tools.values())
    # No endpoint URL or secret is returned for a configured tool.
    assert "http" not in r.text


def test_case_summary_counts_every_exhibit(client: TestClient) -> None:
    case_id = client.post("/v1/cases", json={"name": "Synthetic"}).json()["case_id"]
    [summary] = client.get("/v1/cases").json()["cases"]
    assert summary["case_id"] == case_id
    assert summary["n_exhibits"] == 0
    assert summary["n_files"] == 0
