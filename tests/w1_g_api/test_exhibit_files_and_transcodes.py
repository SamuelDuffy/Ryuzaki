"""Full-site review leftovers: exhibit file names on the manifest (`exhibit-files-v1`) and the
intake `transcode_of` declarations in Sources and derivatives.

Fixture: tests/fixtures/synthetic_only/video_timing (eight synthetic MP4 exhibits, three
declared as transcodes at intake). Every expected value comes from its expected.json.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from ryuzaki_api.audit import AuditLog
from ryuzaki_api.settings import Settings
from ryuzaki_core.schemas.artifacts import CaseManifest
from ryuzaki_core.schemas.exhibit_files import NamedCaseManifest

from .conftest import FakeClock

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic_only" / "video_timing"
EXP: dict[str, Any] = json.loads((FIX / "expected.json").read_text(encoding="utf-8"))
EXHIBITS: list[dict[str, Any]] = EXP["exhibits"]
LINKS = [(x["file_id"], x["declaration"]["transcode_of"]) for x in EXHIBITS if x["declaration"]]


@pytest.fixture
def cc(make_client: Callable[..., TestClient], tmp_path: Path, clock: FakeClock) -> TestClient:
    return make_client(
        settings=Settings(cases_dir=tmp_path / "store"),
        audit=AuditLog(clock, tmp_path / "audit.jsonl"),
    )


@pytest.fixture
def case_id(cc: TestClient) -> str:
    r = cc.post("/v1/cases", json={"name": "Transcodes (synthetic)"})
    assert r.status_code == 201, r.text
    cid: str = r.json()["case_id"]
    for x in EXHIBITS:
        data: dict[str, str] = {"file_id": x["file_id"], "reader": "mp4_timing"}
        if x["declaration"] is not None:
            data["declaration"] = json.dumps(x["declaration"])
        r = cc.post(
            f"/v1/cases/{cid}/exhibits",
            files={"file": (x["filename"], (FIX / x["filename"]).read_bytes(), "video/mp4")},
            data=data,
        )
        assert r.status_code == 201, r.text
    return cid


def _manifest(cc: TestClient, cid: str) -> dict[str, Any]:
    r = cc.get(f"/v1/cases/{cid}/manifest")
    assert r.status_code == 200
    body: dict[str, Any] = r.json()
    return body


def _graph(cc: TestClient, cid: str) -> dict[str, Any]:
    r = cc.get(f"/v1/cases/{cid}/dependencies")
    assert r.status_code == 200
    body: dict[str, Any] = r.json()["result"]
    return body


# -- exhibit file names -----------------------------------------------------------------------


def test_manifest_names_every_exhibit_by_its_file(cc: TestClient, case_id: str) -> None:
    m = _manifest(cc, case_id)
    assert m["schema_version"] == "manifest-v1"
    assert m["exhibit_files"]["schema_version"] == "exhibit-files-v1"
    assert m["exhibit_files"]["files"] == [
        {"file_id": x["file_id"], "filename": x["filename"]} for x in EXHIBITS
    ]
    # Additive: the manifest-v1 reading is unchanged, and the names follow its exhibits.
    v1 = CaseManifest.model_validate({k: v for k, v in m.items() if k != "exhibit_files"})
    assert NamedCaseManifest.model_validate(m).exhibits == v1.exhibits


def test_names_must_follow_the_exhibits(cc: TestClient, case_id: str) -> None:
    m = _manifest(cc, case_id)
    m["exhibit_files"]["files"] = m["exhibit_files"]["files"][::-1]
    with pytest.raises(ValueError, match="in order"):
        NamedCaseManifest.model_validate(m)


def test_review_session_blinds_the_names(cc: TestClient, case_id: str) -> None:
    stages = [
        {"label": "Originals", "file_ids": ["E1"]},
        {"label": "Copies", "file_ids": ["E2"], "context": ["exhibit_filenames"]},
    ]
    r = cc.post(f"/v1/cases/{case_id}/review-sessions", json={"stages": stages})
    assert r.status_code == 201, r.text
    m = _manifest(cc, case_id)
    assert m["exhibit_files"]["files"] == [{"file_id": "E1", "filename": "E1.mp4"}]
    assert not any(x["filename"] in json.dumps(m) for x in EXHIBITS)


# -- transcode declarations in Sources and derivatives -----------------------------------------


def test_transcodes_are_declared_derived_from_links(cc: TestClient, case_id: str) -> None:
    g = _graph(cc, case_id)
    p = g["payload"]
    rels = [r for r in p["relations"] if r["kind"] == "derived_from"]
    assert sorted((r["from_node"], r["to_node"]) for r in rels) == sorted(LINKS)
    for r in rels:
        assert r["derived_kind"] == "copy"
        b = r["basis"]
        assert (b["kind"], b["observation_class"], b["declared_basis"]) == (
            "examiner_declared",
            "examiner_assertion",
            "other",
        )
        assert b["declaration_id"] and b["method"] is None
    # Not withdrawable declarations of the dependencies route: they belong to the exhibit.
    assert p["declarations"] == []
    shas = {json.dumps(x["source"]) for x in _manifest(cc, case_id)["exhibits"]}
    assert len(shas) == len(EXHIBITS)
    computed, declared = p["source_counts"]
    n = len({(FIX / x["filename"]).read_bytes() for x in EXHIBITS})
    assert computed["n_distinct_sources"] == n and computed["n_declarations_used"] == 0
    roots = {o for _, o in LINKS}
    assert declared["n_declarations_used"] == len(LINKS)
    assert declared["n_distinct_sources"] == n - len({d for d, _ in LINKS} - roots)
    nodes = {x["node_id"]: x for x in p["nodes"]}
    for d, o in LINKS:
        assert nodes[d]["sources"] == [o] and nodes[d]["sources_computed"] == [d]
    assert g["feature_revision"] == "dependencies-2"


def test_a_transcode_link_cannot_be_declared_again_or_reversed(
    cc: TestClient, case_id: str
) -> None:
    m = {x["source"]["file_id"]: x["source"] for x in _manifest(cc, case_id)["exhibits"]}

    def ref(fid: str) -> dict[str, Any]:
        s = m[fid]
        return {
            "case_id": case_id,
            "file_id": fid,
            "file_sha256": s["file_sha256"],
            "parse_revision": s["parse_revision"],
            "locator": {"kind": "whole"},
        }

    d, o = LINKS[0]
    body = {"derived_kind": "copy", "basis": "case_documents"}
    r = cc.post(
        f"/v1/cases/{case_id}/dependencies/declarations",
        json={"derived": ref(d), "source": ref(o), **body},
    )
    assert r.status_code == 409 and r.json()["code"] == "already_declared"
    linked = {f for pair in LINKS for f in pair}
    other = next(x["file_id"] for x in EXHIBITS if x["file_id"] not in linked)
    r = cc.post(
        f"/v1/cases/{case_id}/dependencies/declarations",
        json={"derived": ref(o), "source": ref(other), **body},
    )
    assert r.status_code == 201, r.text
    r = cc.post(
        f"/v1/cases/{case_id}/dependencies/declarations",
        json={"derived": ref(other), "source": ref(d), **body},
    )
    assert r.status_code == 422 and r.json()["code"] == "dependency_cycle"


def test_case_list_counts_every_exhibit_not_only_message_files(
    cc: TestClient, case_id: str
) -> None:
    [summary] = [c for c in cc.get("/v1/cases").json()["cases"] if c["case_id"] == case_id]
    assert summary["n_exhibits"] == len(EXHIBITS)
    assert summary["n_files"] == 0  # no message file: every exhibit here is a video
