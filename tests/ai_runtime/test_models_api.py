"""Settings > Models: GET /v1/settings/models (AI-RT), read-only, against the fake runtime."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from ryuzaki_api.app import create_app
from ryuzaki_api.model_runtime.fake_server import FakeRuntime
from ryuzaki_api.model_runtime.install import fetch
from ryuzaki_api.model_runtime.registry import weights_path
from ryuzaki_api.settings import Settings
from ryuzaki_core.schemas.local_model import ModelRegistry

from .test_model_runtime import REV, good_downloader, make_entry


@pytest.fixture
def make_client() -> Callable[..., TestClient]:
    def factory(settings: Settings) -> TestClient:
        return TestClient(create_app(settings=settings), raise_server_exceptions=False)

    return factory


def _settings(tmp_path: Path, **kw: object) -> Settings:
    entry = make_entry()
    reg = tmp_path / "registry.json"
    reg.write_text(ModelRegistry(models=(entry,)).model_dump_json())
    return Settings(
        cases_dir=tmp_path / "cases",
        model_registry_path=reg,
        models_dir=tmp_path / "models",
        **kw,  # type: ignore[arg-type]
    )


def test_models_status_unconfigured(make_client: Callable[..., TestClient], tmp_path: Path) -> None:
    c = make_client(settings=_settings(tmp_path, investigation_model_endpoint=None))
    r = c.get("/v1/settings/models")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["schema_version"] == "model-status-v1"
    assert body["registry_valid"] is True
    assert body["registry_source"] == "service"
    assert body["runtime"] == {
        "configured": False,
        "endpoint_loopback": None,
        "kind": None,
        "version": None,
        "healthy": None,
        "deployment": "workstation",
        "prompt_cache_shared": True,
    }
    [m] = body["models"]
    assert m["revision"] == REV
    assert m["install_state"] == "missing"
    assert m["evaluation_status"] == "unevaluated"
    assert m["selected"] is False
    assert m["availability"] == "not_selected"
    assert len(m["turn_on"]) == 3
    assert REV in m["turn_on"][2]


def test_models_status_available_through_fake_runtime(
    make_client: Callable[..., TestClient], tmp_path: Path
) -> None:
    entry = make_entry()
    fetch(entry, tmp_path / "models", good_downloader)
    with FakeRuntime(
        kind="llama_cpp",
        served_name=entry.served_name,
        model_path=str(weights_path(tmp_path / "models", entry)),
        version="b4242",
    ) as fake:
        s = _settings(
            tmp_path,
            investigation_model_endpoint=fake.url,
            investigation_model_revision=REV,
            model_deployment="agency_server",
        )
        r = make_client(settings=s).get("/v1/settings/models")
        assert r.status_code == 200, r.text
        assert fake.url not in r.text  # the endpoint is never returned
        assert "127.0.0.1:" not in r.text.replace("http://127.0.0.1:<port>", "")
        body = r.json()
        assert body["runtime"]["kind"] == "llama_cpp"
        assert body["runtime"]["version"] == "b4242"
        assert body["runtime"]["prompt_cache_shared"] is False
        [m] = body["models"]
        assert (m["install_state"], m["selected"], m["availability"]) == (
            "installed",
            True,
            "available",
        )
        fake.model_path = "/elsewhere/other.gguf"
        [m] = make_client(settings=s).get("/v1/settings/models").json()["models"]
        assert m["availability"] == "pin_mismatch"
        url = fake.url
    s = _settings(tmp_path, investigation_model_endpoint=url, investigation_model_revision=REV)
    [m] = make_client(settings=s).get("/v1/settings/models").json()["models"]
    assert m["availability"] == "runtime_unavailable"


def test_models_status_with_bad_registry(
    make_client: Callable[..., TestClient], tmp_path: Path
) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text('{"models": [{"model_id": "x"}]}')
    c = make_client(settings=Settings(cases_dir=tmp_path / "c", model_registry_path=bad))
    body = c.get("/v1/settings/models").json()
    assert body["registry_valid"] is False
    assert body["models"] == []
