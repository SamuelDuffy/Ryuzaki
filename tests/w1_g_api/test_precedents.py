"""ER01 precedent explorer: bundle rules, search filters, pinpoint citations. Synthetic only."""

from __future__ import annotations

import json
import shutil
import socket
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from textstyle_api.app import create_app
from textstyle_api.precedents import build_bundle
from textstyle_api.settings import Settings

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic_only" / "precedents_fictional"
BASE = "/v1/research/precedents"
IN_2024 = {"decided_from": "2024-01-01", "decided_to": "2024-12-31"}


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_a: object, **_k: object) -> None:
        raise AssertionError("network is disabled in tests")

    monkeypatch.setattr(socket.socket, "connect", refuse)


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    return TestClient(create_app(Settings(cases_dir=tmp_path / "cases"), precedents_dir=FIX))


def _corpus(tmp_path: Path, **license_overrides: str) -> Path:
    dst = tmp_path / "corpus"
    shutil.copytree(FIX, dst)
    m = json.loads((dst / "manifest.json").read_text())
    m["decisions"][0]["license"].update(license_overrides)
    (dst / "manifest.json").write_text(json.dumps(m))
    return dst


def test_bundle_excludes_decision_without_redistribution_permission() -> None:
    b = build_bundle(FIX)
    assert set(b.decisions) == {"fict-2020-fhc-14", "fict-2024-fhc-31", "fict-2024-nca-9"}
    assert [(e.decision_id, e.reason) for e in b.excluded] == [
        ("fict-2024-fhc-55-not-permitted", "redistribution_not_permitted")
    ]
    assert all("kestrelplum" not in t for ps in b.paragraphs.values() for _, t in ps)


def test_unknown_terms_and_incompatible_licence_are_excluded(tmp_path: Path) -> None:
    b = build_bundle(_corpus(tmp_path, redistribution="unknown"))
    assert ("fict-2020-fhc-14", "redistribution_unknown") in {
        (e.decision_id, e.reason) for e in b.excluded
    }
    b = build_bundle(_corpus(tmp_path / "x", license_id="CC-BY-NC-4.0"))
    assert ("fict-2020-fhc-14", "incompatible_license") in {
        (e.decision_id, e.reason) for e in b.excluded
    }


def test_changed_file_fails_its_recorded_hash(tmp_path: Path) -> None:
    dst = _corpus(tmp_path)
    f = dst / "decisions" / "fict-2024-nca-9.json"
    f.write_text(f.read_text().replace("appeal", "appeal "))
    b = build_bundle(dst)
    assert "fict-2024-nca-9" not in b.decisions
    assert ("fict-2024-nca-9", "hash_mismatch") in {(e.decision_id, e.reason) for e in b.excluded}


def test_only_the_decision_matching_both_filters(client: TestClient) -> None:
    r = client.post(
        f"{BASE}/search", json={"query": "reliability", "jurisdiction": "Fictland", **IN_2024}
    )
    assert r.status_code == 200
    body = r.json()
    assert [d["decision_id"] for d in body["results"]] == ["fict-2024-fhc-31"]
    hit = body["results"][0]["hits"][0]
    assert hit["paragraph"] == 3 and hit["pinpoint"] == "[2024] FHC 31 at [3]"
    assert "⟦reliability⟧" in hit["snippet"]
    # Unfiltered, the excluded decision is still absent.
    ids = {
        d["decision_id"]
        for d in client.post(f"{BASE}/search", json={"query": "reliability"}).json()["results"]
    }
    assert ids == {"fict-2020-fhc-14", "fict-2024-fhc-31", "fict-2024-nca-9"}
    assert client.post(f"{BASE}/search", json={"query": "kestrelplum"}).json()["results"] == []


def test_decision_returns_exact_paragraph_and_source_pointer(client: TestClient) -> None:
    d = client.get(f"{BASE}/decisions/fict-2024-fhc-31").json()
    p3 = next(p for p in d["paragraphs"] if p["number"] == 3)
    assert p3["text"].startswith("On reliability") and p3["pinpoint"] == "[2024] FHC 31 at [3]"
    assert d["source"]["local_pointer"] == "decisions/fict-2024-fhc-31.json"
    assert d["license"]["redistribution"] == "permitted"
    assert "admissibility" in d["notice"]
    assert client.get(f"{BASE}/decisions/fict-2024-fhc-55-not-permitted").status_code == 404


def test_collection_lists_exclusion_without_text(client: TestClient) -> None:
    c = client.get(f"{BASE}/collection").json()
    assert (c["n_bundled"], c["n_excluded"]) == (3, 1)
    assert c["jurisdictions"] == ["Fictland", "Northmark"]
    assert "kestrelplum" not in json.dumps(c)


def test_rp04_grammar_and_errors(client: TestClient) -> None:
    def ids(q: str) -> set[str]:
        r = client.post(f"{BASE}/search", json={"query": q})
        assert r.status_code == 200
        return {d["decision_id"] for d in r.json()["results"]}

    assert ids('"similarity score"') == {"fict-2024-fhc-31"}
    assert ids("reliability AND NOT timestamps") == {"fict-2020-fhc-14", "fict-2024-fhc-31"}
    assert ids("timestamps OR probability") == {"fict-2024-nca-9", "fict-2024-fhc-31"}
    assert ids("text:~timest*") == {"fict-2024-nca-9"}
    r = client.post(f"{BASE}/search", json={"query": "(reliability"})
    assert r.status_code == 400 and r.json()["code"] == "invalid_query"
    assert "reliability" not in r.text
    assert client.post(f"{BASE}/search", json={"query": "NOT reliability"}).status_code == 400
    bad = {"query": "x", "decided_from": "2025-01-01", "decided_to": "2024-01-01"}
    assert client.post(f"{BASE}/search", json=bad).status_code == 400


def test_no_corpus_configured(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TEXTSTYLE_PRECEDENTS_DIR", raising=False)
    c = TestClient(create_app(Settings(cases_dir=tmp_path / "cases")))
    assert c.get(f"{BASE}/collection").status_code == 404
