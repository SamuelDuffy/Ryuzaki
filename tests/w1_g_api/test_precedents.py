"""ER01 precedent explorer: bundle rules, search filters, pinpoint citations. Synthetic only."""

from __future__ import annotations

import hashlib
import json
import shutil
import socket
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from textstyle_api.app import create_app
from textstyle_api.precedents import Bundle, build_bundle
from textstyle_api.settings import Settings
from textstyle_core.reference_corpus import CorpusError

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


def _corpus(tmp_path: Path, mutate: Callable[[dict[str, Any]], None]) -> Path:
    dst = tmp_path / "corpus"
    shutil.copytree(FIX, dst)
    m = json.loads((dst / "manifest.json").read_text())
    mutate(m)
    (dst / "manifest.json").write_text(json.dumps(m))
    return dst


def _reasons(b: Bundle) -> set[tuple[str, str]]:
    return {(e.decision_id, e.reason) for e in b.excluded}


def test_bundle_excludes_decision_without_redistribution_permission() -> None:
    b = build_bundle(FIX)
    assert set(b.decisions) == {"fict-2020-fhc-14", "fict-2024-fhc-31", "fict-2024-nca-9"}
    assert _reasons(b) == {("fict-2024-fhc-55-not-permitted", "rights_not_verified")}
    assert all("kestrelplum" not in t for ps in b.paragraphs.values() for _, t in ps)


def test_excerpt_only_rights_and_incompatible_licence_are_excluded(tmp_path: Path) -> None:
    def excerpt(m: dict[str, Any]) -> None:
        m["sources"][0]["rights"]["stored_form"] = "excerpt"

    b = build_bundle(_corpus(tmp_path, excerpt))
    assert ("fict-2020-fhc-14", "stored_form_not_full_text") in _reasons(b)

    dst = tmp_path / "lic"
    shutil.copytree(FIX, dst)
    recs = json.loads((dst / "records.json").read_text())
    recs[0]["license_id"] = "CC-BY-NC-4.0"
    raw = (json.dumps(recs)).encode()
    (dst / "records.json").write_bytes(raw)
    m = json.loads((dst / "manifest.json").read_text())
    m["records_sha256"] = hashlib.sha256(raw).hexdigest()
    (dst / "manifest.json").write_text(json.dumps(m))
    assert ("fict-2020-fhc-14", "incompatible_license") in _reasons(build_bundle(dst))


def test_changed_records_file_refuses_the_corpus(tmp_path: Path) -> None:
    dst = _corpus(tmp_path, lambda m: None)
    f = dst / "records.json"
    f.write_text(f.read_text().replace("appeal", "appeal "))
    with pytest.raises(CorpusError):
        build_bundle(dst)
    c = TestClient(create_app(Settings(cases_dir=tmp_path / "cases"), precedents_dir=dst))
    assert c.get(f"{BASE}/collection").status_code == 422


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
    assert d["source"]["local_pointer"] == "originals/fict-2024-fhc-31.txt"
    assert d["license"]["rights_status"] == "verified"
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
