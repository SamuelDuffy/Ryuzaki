"""ER06: declared acquisition inputs, their ranking, storage, audit and concurrency.

The case is the Harbour Dispatch demo; the matrix is the ER04 two-hypothesis fixture
(`hypotheses_timestamp/matrix.json`, without its sources) and the inputs are the synthetic
ER06 fixtures (`acquisitions/`). Every number in a plan is the examiner's declaration and the
ranking is computed from it alone.
"""

from __future__ import annotations

import copy
import importlib.util
import json
import logging
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from fastapi.testclient import TestClient
from textstyle_api.audit import AuditLog
from textstyle_api.settings import Settings

from .conftest import FakeClock

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "tests" / "fixtures" / "synthetic_only"
MATRIX: dict[str, Any] = json.loads(
    (FIX / "hypotheses_timestamp" / "matrix.json").read_text(encoding="utf-8")
)["matrix"]
TWO: dict[str, Any] = json.loads(
    (FIX / "acquisitions" / "two_hypotheses.json").read_text(encoding="utf-8")
)
SENSITIVE: dict[str, Any] = json.loads(
    (FIX / "acquisitions" / "prior_sensitive.json").read_text(encoding="utf-8")
)


def _script(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


SEED = _script("seed_demo_case")


@pytest.fixture
def app(
    make_client: Callable[..., TestClient], tmp_path: Path, clock: FakeClock
) -> Callable[[], TestClient]:
    def factory() -> TestClient:
        return make_client(
            settings=Settings(cases_dir=tmp_path / "store"),
            audit=AuditLog(clock, tmp_path / "audit.jsonl"),
        )

    return factory


@pytest.fixture
def cc(app: Callable[[], TestClient]) -> TestClient:
    return app()


@pytest.fixture
def case_id(cc: TestClient) -> str:
    cid: str = SEED.seed_case(cc)
    return cid


def _matrix(c: TestClient, case_id: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    if body is None:
        body = copy.deepcopy(MATRIX)
        for entry in body["observations"] + body["tests"]:
            entry["sources"] = []
    r = c.post(f"/v1/cases/{case_id}/hypotheses", json=body)
    assert r.status_code == 201, r.text
    out: dict[str, Any] = r.json()
    return out


def _put(
    c: TestClient, case_id: str, mid: str, inputs: dict[str, Any], base: int | None = None
) -> Any:
    return c.put(
        f"/v1/cases/{case_id}/acquisitions/{mid}", json={"base_revision": base, "inputs": inputs}
    )


def _texts(inputs: dict[str, Any]) -> list[str]:
    out = [inputs["cost_unit"]]
    for c in inputs["candidates"]:
        out += [c["statement"]] + [o["label"] for o in c["outcomes"]]
    return out


def test_distinguishing_candidate_ranks_first_and_survives_reopen(
    app: Callable[[], TestClient], cc: TestClient, case_id: str
) -> None:
    m = _matrix(cc, case_id)
    mid = m["matrix"]["matrix_id"]
    r = _put(cc, case_id, mid, TWO["inputs"])
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    saved = r.json()
    assert saved["revision"] == 1
    assert saved["plan"]["observation_class"] == "examiner_assertion"
    assert saved["plan"]["matrix_revision"] == m["revision"] == saved["matrix_revision_now"]

    out = app().get(f"/v1/cases/{case_id}/acquisitions").json()
    assert out["observation_class"] == "derived_measurement"
    assert out["basis_note"] == (
        "These numbers come from your declared probabilities, not from evidence."
    )
    assert "examiner's decision" in out["decision_note"]
    [plan] = out["plans"]
    rk = plan["ranking"]
    assert rk["status"] == "ready" and rk["observation_class"] == "derived_measurement"
    assert rk["basis"] == "declared_probabilities"
    assert rk["dependency_scoring"] == "not_available"
    assert rk["formula"] and len(rk["assumptions"]) >= 5
    ranked = [(c["candidate_id"], c["rank"], c["stability"]) for c in rk["candidates"]]
    assert ranked == [("A1", 1, "stable"), ("A2", 2, "stable"), ("A3", None, "not_assessed")]


def test_changed_priors_change_the_ranking(cc: TestClient, case_id: str) -> None:
    m = _matrix(cc, case_id, {**SENSITIVE["matrix"]})
    mid = m["matrix"]["matrix_id"]
    inputs = copy.deepcopy(SENSITIVE["inputs"])
    first = _put(cc, case_id, mid, inputs).json()
    for p, v in zip(inputs["priors"], SENSITIVE["priors_favour_h2"], strict=True):
        p["probability"] = v
    second = _put(cc, case_id, mid, inputs, base=1).json()
    assert second["revision"] == 2

    def order(x: dict[str, Any]) -> list[str]:
        return [c["candidate_id"] for c in x["ranking"]["candidates"]]

    assert order(first) == ["A1", "A2"] and order(second) == ["A2", "A1"]


def test_save_is_audited_with_counts_and_hash_only(
    cc: TestClient, case_id: str, caplog: pytest.LogCaptureFixture, tmp_path: Path
) -> None:
    caplog.set_level(logging.DEBUG)
    mid = _matrix(cc, case_id)["matrix"]["matrix_id"]
    assert _put(cc, case_id, mid, TWO["inputs"]).status_code == 200
    assert cc.delete(f"/v1/cases/{case_id}/acquisitions/{mid}?base_revision=1").status_code == 204
    events = cc.get(f"/v1/cases/{case_id}/history").json()["events"]
    saved, deleted = (
        [e for e in events if e["event"] == name]
        for name in ("acquisitions_saved", "acquisitions_deleted")
    )
    assert len(saved) == len(deleted) == 1
    ev = saved[0]
    assert ev["matrix_id"] == mid
    assert (ev["plan_revision"], ev["n_hypotheses"], ev["n_candidates"], ev["n_authorized"]) == (
        1,
        2,
        3,
        2,
    )
    trail = (tmp_path / "audit.jsonl").read_text(encoding="utf-8")
    assert "plan_sha256" in trail
    for text in _texts(TWO["inputs"]):
        assert text not in trail
        assert text not in caplog.text
    assert cc.get(f"/v1/cases/{case_id}/acquisitions").json()["plans"] == []


def test_stale_or_missing_base_revision_is_refused(cc: TestClient, case_id: str) -> None:
    mid = _matrix(cc, case_id)["matrix"]["matrix_id"]
    assert _put(cc, case_id, mid, TWO["inputs"], base=1).status_code == 409  # no plan yet
    assert _put(cc, case_id, mid, TWO["inputs"]).status_code == 200
    again = _put(cc, case_id, mid, TWO["inputs"])  # another tab, also "new"
    assert again.status_code == 409 and again.json()["code"] == "acquisitions_conflict"
    assert _put(cc, case_id, mid, TWO["inputs"], base=1).status_code == 200
    stale = cc.delete(f"/v1/cases/{case_id}/acquisitions/{mid}?base_revision=1")
    assert stale.status_code == 409


@pytest.mark.parametrize(
    ("patch", "needle"),
    [
        (lambda d: d["priors"].pop(), "each hypothesis of the matrix"),
        (lambda d: d["candidates"][0].update(test_id="T9"), "unknown test T9"),
        (lambda d: d["priors"][0].update(probability=0.9), "priors do not sum to 1"),
        (
            lambda d: d["candidates"][1]["outcomes"][0]["likelihoods"][0].update(probability=0.5),
            "A2: the outcome probabilities under H1 do not sum to 1",
        ),
    ],
)
def test_unusable_inputs_are_refused_by_id(
    cc: TestClient, case_id: str, patch: Any, needle: str
) -> None:
    mid = _matrix(cc, case_id)["matrix"]["matrix_id"]
    inputs = copy.deepcopy(TWO["inputs"])
    patch(inputs)
    r = _put(cc, case_id, mid, inputs)
    assert r.status_code == 422, r.text
    body = r.json()
    assert body["code"] == "invalid_acquisitions" and needle in body["message"]
    for text in _texts(TWO["inputs"]):
        assert text not in r.text


def test_unknown_matrix_is_not_found(cc: TestClient, case_id: str) -> None:
    assert _put(cc, case_id, "f" * 32, TWO["inputs"]).status_code == 404


def test_changed_hypotheses_make_the_ranking_inconclusive(cc: TestClient, case_id: str) -> None:
    m = _matrix(cc, case_id)
    mid = m["matrix"]["matrix_id"]
    assert _put(cc, case_id, mid, TWO["inputs"]).status_code == 200
    body = copy.deepcopy(MATRIX)
    body["hypotheses"].append({"hypothesis_id": "H3", "statement": "Both clocks drifted."})
    for entry in body["observations"] + body["tests"]:
        entry["sources"] = []
    r = cc.put(f"/v1/cases/{case_id}/hypotheses/{mid}", json={"base_revision": 1, "matrix": body})
    assert r.status_code == 200, r.text
    [plan] = cc.get(f"/v1/cases/{case_id}/acquisitions").json()["plans"]
    assert plan["matrix_revision_now"] == 2 and plan["plan"]["matrix_revision"] == 1
    rk = plan["ranking"]
    assert rk["status"] == "inconclusive" and rk["reasons"] == ["hypotheses_changed"]
    assert all(c["rank"] is None for c in rk["candidates"])
    # Deleting the matrix leaves the plan listed as inconclusive, never ranked.
    assert cc.delete(f"/v1/cases/{case_id}/hypotheses/{mid}?base_revision=2").status_code == 204
    [plan] = cc.get(f"/v1/cases/{case_id}/acquisitions").json()["plans"]
    assert plan["matrix_revision_now"] is None
    assert "matrix_deleted" in plan["ranking"]["reasons"]


def test_deleting_the_case_removes_its_acquisitions(
    cc: TestClient, case_id: str, tmp_path: Path
) -> None:
    mid = _matrix(cc, case_id)["matrix"]["matrix_id"]
    assert _put(cc, case_id, mid, TWO["inputs"]).status_code == 200
    assert list((tmp_path / "store").rglob("acquisitions.json"))
    assert cc.delete(f"/v1/cases/{case_id}").status_code == 204
    assert not list((tmp_path / "store").rglob("acquisitions.json"))
