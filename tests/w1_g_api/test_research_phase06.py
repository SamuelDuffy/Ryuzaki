"""Settings > Methods and validation > Multiple authors: Codex's Phase 06 results read-only.
Every number passes through from the file; an absent or malformed file is `unavailable` with
no number. Uses a fictional fixture (tests/fixtures/synthetic_only/forensic_research_fictional)
and, when present in this checkout, a parity check against Codex's own results.json."""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from ryuzaki_api.research_phase06 import RESEARCH_DIR_ENV, load_phase06

ROOT = Path(__file__).resolve().parents[2]
FICTIONAL = ROOT / "tests" / "fixtures" / "synthetic_only" / "forensic_research_fictional"
CODEX = ROOT / "experiments" / "forensic_research"


def _client(make_client: Callable[..., TestClient], d: Path) -> TestClient:
    c = make_client()
    c.app.state.forensic_research_dir = d  # type: ignore[attr-defined]
    return c


def _read(c: TestClient) -> dict[str, Any]:
    r = c.get("/v1/research/phase06")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    body: dict[str, Any] = r.json()
    return body


def _numbers(x: Any) -> list[float]:
    if isinstance(x, bool):
        return []
    if isinstance(x, int | float):
        return [x]
    if isinstance(x, dict):
        return [n for v in x.values() for n in _numbers(v)]
    if isinstance(x, list | tuple):
        return [n for v in x for n in _numbers(v)]
    return []


def test_available_passes_every_value_through(make_client: Callable[..., TestClient]) -> None:
    body = _read(_client(make_client, FICTIONAL))
    raw = json.loads((FICTIONAL / "phase06_followup" / "results.json").read_text("utf-8"))
    assert body["status"] == "available" and body["reason"] is None
    assert body["source"] == "phase06_followup/results.json"
    assert [s["name"] for s in body["slices"]] == ["pooled", "easy", "hard", "medium"]
    for s in body["slices"]:
        src = raw["evaluation"][s["name"]]
        assert (s["documents"], s["components"]) == (src["documents"], src["components"])
        assert s["context_minus_logistic_ci95"] == src["context_minus_logistic_ci95"]
        assert s["context_minus_all_boundary_ci95"] == src["context_minus_all_boundary_ci95"]
        for m in s["metrics"]:
            assert {k: v for k, v in m.items() if k != "model"} == src["metrics"][m["model"]]
    assert body["duplicate_exclusions"] == raw["duplicate_exclusions"]
    assert body["split_counts"] == raw["split_counts"]
    assert body["cross_partition_components"] == raw["cross_partition_components"]
    # No number in the response that is not in the file (no derived precision or recall).
    assert set(_numbers(body)) <= set(_numbers(raw))
    gate = body["gate"]
    assert gate["status"] == "available" and gate["withhold"].startswith("Fictional withhold")
    assert gate["build_now"].startswith("Fictional build-now")


def test_absent_file_is_unavailable_with_no_numbers(
    make_client: Callable[..., TestClient], tmp_path: Path
) -> None:
    body = _read(_client(make_client, tmp_path / "missing"))
    assert body["status"] == "unavailable" and body["reason"] == "not_found"
    assert body["slices"] == [] and body["split_counts"] == {}
    assert body["cross_partition_components"] is None
    assert body["gate"]["status"] == "unavailable" and body["gate"]["withhold"] is None
    assert _numbers({k: v for k, v in body.items()}) == []


def test_malformed_file_is_unavailable(
    make_client: Callable[..., TestClient], tmp_path: Path
) -> None:
    shutil.copytree(FICTIONAL, tmp_path / "r")
    (tmp_path / "r" / "phase06_followup" / "results.json").write_text('{"evaluation": 1}')
    body = _read(_client(make_client, tmp_path / "r"))
    assert body["status"] == "unavailable" and body["reason"] == "malformed"
    assert body["gate"]["status"] == "available"  # the gate is still shown beside it


def test_env_var_names_the_folder(
    make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(RESEARCH_DIR_ENV, str(FICTIONAL))
    assert _read(make_client())["status"] == "available"


@pytest.mark.skipif(
    not (CODEX / "phase06_followup" / "results.json").is_file(),
    reason="Codex's research folder is not in this checkout (it is not committed).",
)
def test_parity_with_codex_results_file() -> None:
    raw = json.loads((CODEX / "phase06_followup" / "results.json").read_text("utf-8"))
    out = load_phase06(CODEX)
    assert out.status == "available"
    pooled = next(s for s in out.slices if s.name == "pooled")
    ctx = next(m for m in pooled.metrics if m.model == "context")
    assert ctx.f1 == raw["evaluation"]["pooled"]["metrics"]["context"]["f1"]
    assert (
        list(pooled.context_minus_logistic_ci95)
        == (raw["evaluation"]["pooled"]["context_minus_logistic_ci95"])
    )
    assert out.duplicate_exclusions == raw["duplicate_exclusions"]
