"""ER05: method-failure retrieval over the synthetic corpus, and the shared rights/hash checks."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from textstyle_api.app import create_app
from textstyle_core.reference_corpus import CorpusError, check_rights, load_corpus
from textstyle_core.schemas.reference_corpus import Independence

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic_only" / "failure_corpus"
SHORT = ["message_length:short", "topic_control:same_topic"]


def _client(directory: Path | None) -> TestClient:
    app = create_app()
    app.state.failure_corpus_dir = directory
    return TestClient(app)


def _ids(body: dict) -> dict[str, str]:  # type: ignore[type-arg]
    return {r["record"]["record_id"]: r["record"]["independence"]["label"] for r in body["results"]}


def test_seeded_condition_finds_independent_and_labels_reused() -> None:
    r = _client(FIXTURE).get("/v1/research/failures/search", params={"condition": SHORT})
    assert r.status_code == 200
    got = _ids(r.json())
    assert got["syn-f-002"] == "independent_replication"
    assert got["syn-f-003"] == "reused_data"
    assert got["syn-f-001"] == "original_study"


def test_irrelevant_condition_filtered_out_and_counted() -> None:
    body = _client(FIXTURE).get("/v1/research/failures/search", params={"condition": SHORT}).json()
    assert "syn-f-004" not in _ids(body)  # long, cross-topic
    assert body["excluded_condition_mismatch"] == 1
    long = _client(FIXTURE).get(
        "/v1/research/failures/search", params={"condition": "message_length:long"}
    )
    assert list(_ids(long.json())) == ["syn-f-004"]


def test_independence_filter_and_text_query() -> None:
    c = _client(FIXTURE)
    body = c.get(
        "/v1/research/failures/search",
        params={"condition": SHORT, "independence": "independent_replication"},
    ).json()
    assert list(_ids(body)) == ["syn-f-002"]
    body = c.get("/v1/research/failures/search", params={"q": "replicated"}).json()
    assert list(_ids(body)) == ["syn-f-002"]


def test_unverified_rights_record_never_served() -> None:
    c = _client(FIXTURE)
    body = c.get("/v1/research/failures/search").json()
    assert "syn-f-005" not in _ids(body)
    assert c.get("/v1/research/failures/records/syn-f-005").status_code == 404
    info = c.get("/v1/research/failures/corpus").json()
    assert info["n_records"] == 4 and info["n_rejected"] == 1 and info["synthetic"] is True


def test_every_result_resolves_to_source_passage() -> None:
    c = _client(FIXTURE)
    for res in c.get("/v1/research/failures/search").json()["results"]:
        rid = res["record"]["record_id"]
        detail = c.get(f"/v1/research/failures/records/{rid}").json()
        assert detail["record"]["passages"] and detail["source_citation"]
        assert detail["record"]["passages"][0]["text"]


def test_unavailable_without_corpus() -> None:
    body = _client(None).get("/v1/research/failures/search").json()
    assert body["status"] == "unavailable" and body["results"] == []


def test_hash_mismatch_refuses_corpus(tmp_path: Path) -> None:
    shutil.copytree(FIXTURE, tmp_path / "c")
    rec = tmp_path / "c" / "records.json"
    rec.write_text(rec.read_text() + " ")
    with pytest.raises(CorpusError):
        load_corpus(tmp_path / "c", "method_failures")
    assert _client(tmp_path / "c").get("/v1/research/failures/search").json()["status"] == (
        "unavailable"
    )


def test_wrong_kind_and_missing_source(tmp_path: Path) -> None:
    with pytest.raises(CorpusError):
        load_corpus(FIXTURE, "precedents")
    m = load_corpus(FIXTURE, "method_failures").manifest
    assert check_rights(m, "nope") == "source not in manifest"
    assert check_rights(m, "syn-src-d") == "source rights not verified"
    assert check_rights(m, "syn-src-a") is None


def test_independence_label_must_match_flags() -> None:
    with pytest.raises(ValueError):
        Independence(
            label="independent_replication",
            original_study_id="x",
            shares_data=True,
            shares_investigators=False,
            basis="b",
        )
    assert json.loads((FIXTURE / "manifest.json").read_text())["synthetic"] is True
