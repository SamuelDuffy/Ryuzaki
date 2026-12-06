"""W3-E research endpoints: list runs/analyses, serve allowlisted JSON only, refuse traversal.

All files are written into a temporary artifacts tree; the numbers are synthetic test data.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from textstyle_api.app import create_app
from textstyle_api.research import RUN_FILES


@pytest.fixture(name="tree")
def tree_fixture(tmp_path: Path) -> Path:
    root = tmp_path / "artifacts"
    run = root / "runs" / "syn_run-0001"
    run.mkdir(parents=True)
    (run / "manifest.json").write_text(
        json.dumps({"experiment_id": "syn_run", "run_category": "EXPLORE", "dataset_source": 3})
    )
    (run / "metrics.json").write_text(json.dumps({"records": []}))
    (run / "slices.json").write_text(json.dumps({"slices": []}))
    (run / "predictions.parquet").write_bytes(b"PAR1-synthetic")
    (run / "config.json").write_text("{}")
    (root / "runs" / "empty_run").mkdir()
    an = root / "analyses" / "w3e_failures-syn-1"
    an.mkdir(parents=True)
    (an / "report.json").write_text(json.dumps({"register": "syn"}))
    (an / "notes.txt").write_text("x")
    # A secret outside the tree, and a symlinked run pointing at it.
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "metrics.json").write_text(json.dumps({"secret": True}))
    (root / "runs" / "linked").symlink_to(outside, target_is_directory=True)
    (run / "timings.json").symlink_to(outside / "metrics.json")
    return root


@pytest.fixture(name="client")
def client_fixture(tree: Path) -> TestClient:
    return TestClient(create_app(artifacts_dir=tree))


def test_lists_runs_with_present_allowlisted_files(client: TestClient) -> None:
    r = client.get("/v1/research/runs")
    assert r.status_code == 200
    body = r.json()
    assert body["root"] == "artifacts/runs"
    runs = {x["run_id"]: x for x in body["runs"]}
    assert set(runs) == {"syn_run-0001", "empty_run"}  # symlinked dir is not listed
    syn = runs["syn_run-0001"]
    assert syn["files"] == ["manifest.json", "metrics.json", "slices.json"]
    assert syn["experiment_id"] == "syn_run"
    assert syn["run_category"] == "EXPLORE"
    assert syn["dataset_source"] is None  # non-string manifest value is dropped
    assert runs["empty_run"]["files"] == []


def test_lists_analyses(client: TestClient) -> None:
    body = client.get("/v1/research/analyses").json()
    assert body["analyses"] == [{"analysis_id": "w3e_failures-syn-1", "files": ["report.json"]}]


def test_serves_allowlisted_file_unchanged(client: TestClient) -> None:
    r = client.get("/v1/research/runs/syn_run-0001/metrics.json")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/json")
    assert r.json() == {"records": []}
    r = client.get("/v1/research/analyses/w3e_failures-syn-1/report.json")
    assert r.json() == {"register": "syn"}


@pytest.mark.parametrize(
    "filename", ["predictions.parquet", "config.json", "checksums.sha256", "METRICS.JSON"]
)
def test_non_allowlisted_run_files_are_404(client: TestClient, filename: str) -> None:
    r = client.get(f"/v1/research/runs/syn_run-0001/{filename}")
    assert r.status_code == 404
    assert r.json()["code"] == "not_found"


def test_predictions_never_allowlisted() -> None:
    assert not any("prediction" in f for f in RUN_FILES)


def test_non_allowlisted_analysis_file_is_404(client: TestClient) -> None:
    assert client.get("/v1/research/analyses/w3e_failures-syn-1/notes.txt").status_code == 404


@pytest.mark.parametrize(
    "path",
    [
        "/v1/research/runs/../../../outside/metrics.json",
        "/v1/research/runs/..%2F..%2Foutside/metrics.json",
        "/v1/research/runs/%2E%2E/metrics.json",
        "/v1/research/runs/..%5Coutside/metrics.json",
        "/v1/research/runs/linked/metrics.json",
        "/v1/research/runs/syn_run-0001/timings.json",  # symlinked file out of the tree
        "/v1/research/runs/syn_run-0001/..%2F..%2F..%2Foutside%2Fmetrics.json",
        "/v1/research/runs/missing/metrics.json",
        "/v1/research/runs/./metrics.json",
        "/v1/research/analyses/..%2Fruns%2Fsyn_run-0001/report.json",
        "/v1/research/runs/%00/metrics.json",
    ],
)
def test_traversal_attempts_never_leave_the_tree(client: TestClient, path: str) -> None:
    r = client.get(path)
    assert r.status_code == 404
    assert "secret" not in r.text


def test_missing_artifacts_dir_lists_nothing(tmp_path: Path) -> None:
    c = TestClient(create_app(artifacts_dir=tmp_path / "nope"))
    assert c.get("/v1/research/runs").json()["runs"] == []
    assert c.get("/v1/research/analyses").json()["analyses"] == []


def test_committed_runs_have_no_prediction_files_served() -> None:
    """Against the real committed tree: every listed file is on the allowlist."""
    c = TestClient(create_app())
    for run in c.get("/v1/research/runs").json()["runs"]:
        assert set(run["files"]) <= set(RUN_FILES)


# ---------- W3-C: registry fields, comparisons, compatibility, score histograms ----------
def _write_run(root: Path, run_id: str, pm: str, split: str = "val") -> Path:
    d = root / "runs" / run_id
    d.mkdir(parents=True)
    (d / "manifest.json").write_text(
        json.dumps(
            {
                "pair_manifest_hash": pm,
                "split_manifest_hash": "s1",
                "dataset_source": "syn",
                "git_sha": "abc",
                "dirty_tree": False,
            }
        )
    )
    (d / "config.json").write_text(json.dumps({"eval_split": split}))
    (d / "eval_population.json").write_text(
        json.dumps({"split": split, "n_distinct_authors": 4, "n_pairs": 6})
    )
    return d


def _write_predictions(d: Path) -> None:
    import pyarrow as pa  # type: ignore[import-untyped]
    import pyarrow.parquet as pq  # type: ignore[import-untyped]

    rows = {
        "comparator": ["E2"] * 6,
        "pair_id": [f"p{i}" for i in range(6)],
        "messages_per_side": [10] * 6,
        "stratum": ["positive_same_topic"] * 3 + ["negative_same_topic"] * 3,
        "label": [1, 1, 1, 0, 0, 0],
        "author_a": ["a1", "a2", "a3", "a1", "a2", "a3"],
        "author_b": ["a1", "a2", "a3", "a4", "a4", "a1"],
        "raw_score": [0.9, 0.8, None, 0.1, 0.2, 0.3],
        "score_semantics": ["uncalibrated_similarity"] * 6,
    }
    pq.write_table(pa.table(rows), d / "predictions.parquet")


@pytest.fixture(name="w3c")
def w3c_fixture(tmp_path: Path) -> TestClient:
    root = tmp_path / "artifacts"
    d = _write_run(root, "syn_a-1", "pm1")
    _write_predictions(d)
    _write_run(root, "syn_b-1", "pm1")
    _write_run(root, "syn_c-1", "pm2", split="test")
    cmp_dir = root / "comparisons" / "cmp-syn"
    cmp_dir.mkdir(parents=True)
    (cmp_dir / "comparison.json").write_text(
        json.dumps({"spec": {"inputs": [{"run_id": "syn_a-1"}]}, "results": [{}, {}]})
    )
    (cmp_dir / "notes.txt").write_text("x")
    return TestClient(create_app(artifacts_dir=root))


def test_registry_carries_split_sizes_and_provenance(w3c: TestClient) -> None:
    runs = {r["run_id"]: r for r in w3c.get("/v1/research/runs").json()["runs"]}
    a = runs["syn_a-1"]
    assert (a["split"], a["n_authors"], a["n_pairs"]) == ("val", 4, 6)
    assert (a["pair_manifest_hash"], a["git_sha"], a["dirty_tree"]) == ("pm1", "abc", False)


def test_lists_and_serves_comparisons_only_allowlisted(w3c: TestClient) -> None:
    body = w3c.get("/v1/research/comparisons").json()
    assert body["comparisons"] == [
        {
            "comparison_id": "cmp-syn",
            "files": ["comparison.json"],
            "run_ids": ["syn_a-1"],
            "n_results": 2,
        }
    ]
    assert w3c.get("/v1/research/comparisons/cmp-syn/comparison.json").status_code == 200
    assert w3c.get("/v1/research/comparisons/cmp-syn/notes.txt").status_code == 404
    assert w3c.get("/v1/research/comparisons/..%2Fruns/comparison.json").status_code == 404


def test_compatibility_same_pair_manifest(w3c: TestClient) -> None:
    r = w3c.get("/v1/research/compatibility", params={"a": "syn_a-1", "b": "syn_b-1"}).json()
    assert r["compatible"] is True
    assert r["warnings"] == []


def test_compatibility_warns_on_different_pairs_and_split(w3c: TestClient) -> None:
    r = w3c.get("/v1/research/compatibility", params={"a": "syn_a-1", "b": "syn_c-1"}).json()
    assert r["compatible"] is False
    fields = {c["field"] for c in r["checks"] if not c["same"]}
    assert fields == {"pair_manifest_hash", "eval_split"}
    assert len(r["warnings"]) == 2


def test_compatibility_unknown_run_is_404(w3c: TestClient) -> None:
    r = w3c.get("/v1/research/compatibility", params={"a": "syn_a-1", "b": "../x"})
    assert r.status_code == 404


def test_score_histograms_are_counts_only(w3c: TestClient) -> None:
    r = w3c.get("/v1/research/score-histograms/syn_a-1")
    assert r.status_code == 200
    body = r.json()
    assert body["source"] == "artifacts/runs/syn_a-1/predictions.parquet"
    assert len(body["edges"]["E2"]) == 41
    groups = {(g["stratum"], g["label"]): g for g in body["groups"]}
    pos = groups[("positive_same_topic", 1)]
    neg = groups[("negative_same_topic", 0)]
    assert (pos["n_pairs"], pos["n_unscored"], sum(pos["counts"])) == (3, 1, 2)
    assert (neg["n_pairs"], neg["n_authors"], sum(neg["counts"])) == (3, 4, 3)
    # No ids or single scores leave the endpoint.
    assert "a1" not in r.text and "p0" not in r.text and "0.9," not in r.text


def test_score_histograms_missing_predictions_is_404(w3c: TestClient) -> None:
    assert w3c.get("/v1/research/score-histograms/syn_b-1").status_code == 404
    assert w3c.get("/v1/research/score-histograms/nope").status_code == 404
