"""ER09: the evidence dependency graph (sources, derivatives, duplicates, shared inputs).

The case is Harbour Dispatch (E1-E6) plus harbour_mixed (E7-E10), seeded through the API.
Duplicates and derivatives are added on top: E11 is E7's exact bytes, E12 and E13 are
synthetic unsupported files the examiner declares derived from E7. Expected values come from
the fixtures, never from the API. Synthetic only.
"""

from __future__ import annotations

import importlib.util
import json
import logging
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from fastapi.testclient import TestClient
from textstyle_api import dependencies
from textstyle_api.audit import AuditLog
from textstyle_api.settings import Settings

from .conftest import FakeClock

ROOT = Path(__file__).resolve().parents[2]
DEMO = ROOT / "tests" / "fixtures" / "synthetic_only" / "harbour_demo"
MIXED = ROOT / "tests" / "fixtures" / "synthetic_only" / "harbour_mixed"
MX: dict[str, Any] = json.loads((MIXED / "expected.json").read_text(encoding="utf-8"))
HD: dict[str, Any] = json.loads((DEMO / "expected.json").read_text(encoding="utf-8"))
E7_BYTES = (MIXED / MX["exhibits"]["E7"]["filename"]).read_bytes()


def _script(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


SEED = _script("seed_demo_case")


@pytest.fixture
def cc(make_client: Callable[..., TestClient], tmp_path: Path, clock: FakeClock) -> TestClient:
    return make_client(
        settings=Settings(cases_dir=tmp_path / "store"),
        audit=AuditLog(clock, tmp_path / "audit.jsonl"),
    )


@pytest.fixture
def no_store(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pin the derivative store to absent, whichever build this is."""
    monkeypatch.setattr(dependencies, "stored_derivatives", lambda _s, _c: None)


@pytest.fixture
def case_id(cc: TestClient, no_store: None) -> str:
    cid: str = SEED.seed_case(cc)
    SEED.seed_mixed(cc, cid)
    return cid


def _add(c: TestClient, case_id: str, file_id: str, raw: bytes, **data: str) -> None:
    files = {"file": (f"{file_id}.bin", raw, "application/octet-stream")}
    r = c.post(f"/v1/cases/{case_id}/exhibits", files=files, data={"file_id": file_id, **data})
    assert r.status_code == 201, r.text


def _graph(c: TestClient, case_id: str) -> dict[str, Any]:
    r = c.get(f"/v1/cases/{case_id}/dependencies")
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    out: dict[str, Any] = r.json()
    return out


def _whole(g: dict[str, Any], file_id: str) -> dict[str, Any]:
    node = next(n for n in g["result"]["payload"]["nodes"] if n["node_id"] == file_id)
    ref: dict[str, Any] = node["ref"]
    return ref


def _declare(
    c: TestClient,
    case_id: str,
    derived: dict[str, Any],
    source: dict[str, Any],
    kind: str = "preview",
    basis: str = "acquisition_record",
) -> Any:
    return c.post(
        f"/v1/cases/{case_id}/dependencies/declarations",
        json={"derived": derived, "source": source, "derived_kind": kind, "basis": basis},
    )


def _counts(g: dict[str, Any]) -> dict[str, tuple[int, int]]:
    return {
        x["basis"]: (x["n_exhibits"], x["n_distinct_sources"])
        for x in g["result"]["payload"]["source_counts"]
    }


def _nodes(g: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {n["node_id"]: n for n in g["result"]["payload"]["nodes"]}


def _relations(g: dict[str, Any], kind: str) -> list[dict[str, Any]]:
    return [r for r in g["result"]["payload"]["relations"] if r["kind"] == kind]


# -- the graph of the seeded case -------------------------------------------------------------


def test_seeded_case_has_one_source_per_exhibit_and_reuse_edges(
    cc: TestClient, case_id: str
) -> None:
    g = _graph(cc, case_id)
    res = g["result"]
    assert res["feature"] == "evidence_dependencies"
    assert res["observation_class"] == "derived_measurement"
    assert res["snapshot_id"] == g["snapshot"]["snapshot_id"]
    assert res["status"] == "ready", res["reasons"]
    p = res["payload"]
    assert p["derivative_store"] == "not_installed" and p["reuse_status"] == "searched"
    ids = [f"E{i}" for i in range(1, 11)]
    assert [n["node_id"] for n in p["nodes"]] == ids
    assert all(n["sources"] == [n["node_id"]] for n in p["nodes"])
    assert _counts(g) == {"computed_only": (10, 10), "computed_and_declared": (10, 10)}
    assert not _relations(g, "duplicate_of") and not _relations(g, "derived_from")

    # Every exhibit pair the fixture plants an exact copy across is a shares_content edge.
    exact: set[tuple[str, str]] = set()
    for occ in HD["reuse"]["passages"].values():
        files = sorted({f for f, _a, how in occ if how == "exact"}, key=lambda f: int(f[1:]))
        exact |= {(a, b) for i, a in enumerate(files) for b in files[i + 1 :]}
    shares = {(r["from_node"], r["to_node"]): r for r in _relations(g, "shares_content")}
    assert exact and exact <= set(shares)
    for r in shares.values():
        assert r["basis"]["method"] == "text_reuse"
        assert r["basis"]["observation_class"] == "algorithmic_candidate"
        assert r["basis"]["method_version"]
    assert all(shares[k]["content"]["n_exact"] >= 1 for k in exact)


def test_two_derivatives_of_one_exhibit_count_once_and_unrelated_stays_separate(
    cc: TestClient, case_id: str
) -> None:
    _add(cc, case_id, "E11", E7_BYTES, reader="image_png")  # identical bytes
    _add(cc, case_id, "E12", b"synthetic preview of E7\n", reader="unsupported")
    _add(cc, case_id, "E13", b"synthetic redaction of E7\n", reader="unsupported")
    g = _graph(cc, case_id)
    dup = _relations(g, "duplicate_of")
    assert [(r["from_node"], r["to_node"]) for r in dup] == [("E11", "E7")]
    assert dup[0]["basis"] == {
        "kind": "computed",
        "observation_class": "observed_fact",
        "method": "identical_sha256",
        "method_version": "sha256-v1",
        "declaration_id": None,
        "declared_basis": None,
        "audit_seq": None,
    }
    assert _counts(g)["computed_only"] == (13, 12)

    e7 = _whole(g, "E7")
    for fid, kind in (("E12", "preview"), ("E13", "redacted")):
        r = _declare(cc, case_id, _whole(g, fid), e7, kind)
        assert r.status_code == 201, r.text
        assert r.json()["state"] == "active" and r.json()["derived_kind"] == kind

    g = _graph(cc, case_id)
    nodes = _nodes(g)
    # Both derivatives (and the duplicate) resolve to the one upstream source.
    assert {s for f in ("E12", "E13") for s in nodes[f]["sources"]} == {"E7"}
    assert nodes["E11"]["sources"] == ["E7"] and nodes["E11"]["sources_computed"] == ["E7"]
    assert nodes["E12"]["sources_computed"] == ["E12"]  # without the declaration
    # The unrelated exhibit stays its own source.
    assert nodes["E9"]["sources"] == ["E9"] and nodes["E8"]["sources"] == ["E8"]
    assert _counts(g) == {"computed_only": (13, 12), "computed_and_declared": (13, 10)}
    declared = [r for r in _relations(g, "derived_from") if r["basis"]["kind"] != "computed"]
    assert {(r["from_node"], r["to_node"], r["derived_kind"]) for r in declared} == {
        ("E12", "E7", "preview"),
        ("E13", "E7", "redacted"),
    }
    assert all(r["basis"]["observation_class"] == "examiner_assertion" for r in declared)
    assert all(r["basis"]["declared_basis"] == "acquisition_record" for r in declared)
    counts = g["result"]["payload"]["source_counts"]
    assert counts[1]["n_declarations_used"] == 2
    assert counts[1]["relations_used"] == ["derived_from", "duplicate_of"]


def test_declaration_refs_are_checked(
    cc: TestClient, case_id: str, make_client: Callable[..., TestClient]
) -> None:
    _add(cc, case_id, "E11", b"synthetic copy\n", reader="unsupported")
    g = _graph(cc, case_id)
    e7, e11 = _whole(g, "E7"), _whole(g, "E11")

    other = SEED.seed_case(cc, "Other case (synthetic)")  # reuses the same labels
    foreign = _whole(_graph(cc, other), "E1")
    r = _declare(cc, case_id, e11, foreign)
    assert (r.status_code, r.json()["code"]) == (422, "ref_other_case")
    r = _declare(cc, case_id, e7, e7)
    assert (r.status_code, r.json()["code"]) == (422, "self_dependency")
    stale = {**e7, "file_sha256": "0" * 64}
    r = _declare(cc, case_id, e11, stale)
    assert (r.status_code, r.json()["code"]) == (409, "revision_incompatible")
    r = _declare(cc, case_id, e11, {**e7, "locator": {"kind": "image", "region": None}})
    assert r.status_code == 400  # whole exhibits only (request validation)

    assert _declare(cc, case_id, e11, e7).status_code == 201
    r = _declare(cc, case_id, e11, e7)
    assert (r.status_code, r.json()["code"]) == (409, "already_declared")
    _add(cc, case_id, "E12", b"synthetic second copy\n", reader="unsupported")
    e12 = _whole(_graph(cc, case_id), "E12")
    assert _declare(cc, case_id, e12, e11).status_code == 201
    r = _declare(cc, case_id, e7, e12)  # E7 <- E11 <- E12 already
    assert (r.status_code, r.json()["code"]) == (422, "dependency_cycle")
    # Identical bytes are already one source: declaring either from the other is a cycle.
    _add(cc, case_id, "E13", E7_BYTES, reader="image_png")
    r = _declare(cc, case_id, _whole(_graph(cc, case_id), "E13"), e7)
    assert (r.status_code, r.json()["code"]) == (422, "dependency_cycle")


def test_stale_and_withdrawn_declarations_stop_counting(cc: TestClient, case_id: str) -> None:
    _add(cc, case_id, "E11", b"synthetic preview\n", reader="unsupported")
    g = _graph(cc, case_id)
    d = _declare(cc, case_id, _whole(g, "E11"), _whole(g, "E7")).json()
    assert _counts(_graph(cc, case_id))["computed_and_declared"] == (11, 10)

    r = cc.delete(f"/v1/cases/{case_id}/dependencies/declarations/{d['declaration_id']}")
    assert r.status_code == 204
    g = _graph(cc, case_id)
    assert _counts(g)["computed_and_declared"] == (11, 11)
    assert g["result"]["payload"]["declarations"] == []
    r = cc.delete(f"/v1/cases/{case_id}/dependencies/declarations/{d['declaration_id']}")
    assert (r.status_code, r.json()["code"]) == (404, "declaration_not_found")

    d = _declare(cc, case_id, _whole(g, "E11"), _whole(g, "E7")).json()
    assert cc.delete(f"/v1/cases/{case_id}/files/E11").status_code == 204
    g = _graph(cc, case_id)
    (x,) = g["result"]["payload"]["declarations"]
    assert (x["state"], x["stale_reason"]) == ("stale", "source_deleted")
    assert not [r for r in _relations(g, "derived_from") if r["basis"]["kind"] != "computed"]
    cov = {c["name"]: c["count"] for c in g["result"]["coverage"]}
    assert (cov["declarations_active"], cov["declarations_stale"]) == (0, 1)

    events = [e["event"] for e in cc.get(f"/v1/cases/{case_id}/history").json()["events"]]
    assert events.count("dependency_declared") == 2
    assert events.count("dependency_withdrawn") == 1


def test_stored_derivatives_resolve_to_their_exhibit(
    cc: TestClient, case_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    g = _graph(cc, case_id)
    e7 = _whole(g, "E7")

    def fake(_store: Any, _case: str) -> list[dependencies.StoredDerivative]:
        def one(i: int, kind: str, status: str = "approved") -> dependencies.StoredDerivative:
            return dependencies.StoredDerivative(
                f"{i:032x}",
                kind,
                f"{i:064x}",
                "E7",
                e7["file_sha256"],
                e7["parse_revision"],
                status,
            )

        return [one(1, "text_ocr"), one(2, "preview"), one(3, "text_ocr", "revoked")]

    monkeypatch.setattr(dependencies, "stored_derivatives", fake)
    g = _graph(cc, case_id)
    p = g["result"]["payload"]
    assert p["derivative_store"] == "available"
    derived = [n for n in p["nodes"] if n["kind"] == "derivative"]
    assert [n["node_id"] for n in derived] == [f"E7:d:{1:032x}", f"E7:d:{2:032x}"]
    assert {s for n in derived for s in n["sources"]} == {"E7"}  # one upstream source
    assert all(n["ref"]["derivative"] is not None for n in derived)
    assert all(n["ref"]["locator"] == {"kind": "image", "region": None} for n in derived)
    rel = [r for r in _relations(g, "derived_from") if r["basis"]["method"] == "derivative_store"]
    assert len(rel) == 2 and all(r["to_node"] == "E7" for r in rel)
    assert _counts(g)["computed_only"] == (10, 10)  # derivatives are not extra exhibits


def test_comparisons_show_shared_inputs(cc: TestClient, case_id: str) -> None:
    _add(cc, case_id, "E11", b"synthetic copy of E1\n", reader="unsupported")
    g = _graph(cc, case_id)
    _declare(cc, case_id, _whole(g, "E11"), _whole(g, "E1"), "copy")
    store = cc.app.state.cases  # type: ignore[attr-defined]
    for job, q, known in (("job-a", "E11", ["E1", "E2"]), ("job-b", "E3", ["E4"])):
        store.add_comparison(
            case_id,
            {
                "job_id": job,
                "time": "2026-03-13T02:00:00+00:00",
                "questioned": {"file_id": q, "account": "synthetic"},
                "known": [{"file_id": k, "account": "synthetic"} for k in known],
                "decision": "INCONCLUSIVE",
            },
        )
    g = _graph(cc, case_id)
    a = {x["analysis_id"]: x for x in g["result"]["payload"]["analyses"]}
    assert a["job-a"]["shared_sources"] == ["E1"] and a["job-a"]["n_distinct_sources"] == 2
    assert a["job-b"]["shared_sources"] == [] and a["job-b"]["n_distinct_sources"] == 2
    inputs = {(r["from_node"], r["to_node"], r["side"]) for r in _relations(g, "input_to")}
    assert ("E11", "C:job-a", "questioned") in inputs and ("E2", "C:job-a", "known") in inputs
    assert "synthetic" not in json.dumps(g)  # account names never leave the case


def test_export_carries_the_graph_and_its_counts(cc: TestClient, case_id: str) -> None:
    g = _graph(cc, case_id)
    rid = g["result"]["result_id"]
    r = cc.post(
        f"/v1/cases/{case_id}/exports",
        json={
            "snapshot_id": g["snapshot"]["snapshot_id"],
            "items": [{"kind": "dependencies", "result_id": rid}],
        },
    )
    assert r.status_code == 200, r.text
    (item,) = r.json()["document"]["items"]
    assert (item["kind"], item["status"]) == ("dependencies", "available")
    assert item["observation_class"] == "derived_measurement"
    assert item["result"]["result_id"] == rid
    assert len(item["result"]["payload"]["source_counts"]) == 2

    r = cc.post(
        f"/v1/cases/{case_id}/exports",
        json={"items": [{"kind": "dependencies", "result_id": "0" * 32}]},
    )
    (item,) = r.json()["document"]["items"]
    assert (item["status"], item["reason"]) == ("unavailable", "result_changed")


def test_no_names_or_text_in_graph_logs_or_trail(
    cc: TestClient, case_id: str, caplog: pytest.LogCaptureFixture, tmp_path: Path
) -> None:
    caplog.set_level(logging.DEBUG)
    _add(cc, case_id, "E11", b"synthetic preview\n", reader="unsupported")
    g = _graph(cc, case_id)
    _declare(cc, case_id, _whole(g, "E11"), _whole(g, "E7"))
    body = json.dumps(_graph(cc, case_id))
    trail = (tmp_path / "audit.jsonl").read_text(encoding="utf-8")
    names = [x["filename"] for x in (*HD["exhibits"].values(), *MX["exhibits"].values())]
    for name in names:
        assert name not in body and name not in caplog.text and name not in trail
    for occ in HD["reuse"]["passages"].values():
        for _f, account, _how in occ:
            assert account not in body
