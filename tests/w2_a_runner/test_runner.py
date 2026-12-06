"""W2-A: benchmark runner + artifact writer + verifier, on the synthetic fixture."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest
from pydantic import ValidationError
from textstyle_core.schemas import Message, Window
from textstyle_eval.artifacts import verify_run, write_checksums
from textstyle_eval.runner import RunConfig, load_run_config, run_benchmark
from textstyle_eval.runner.cache import CachingEncoder

ROOT = Path(__file__).resolve().parents[2]
DATASET = "packages/eval/textstyle_eval/datasets/configs/synthetic_fixture.yaml"


def _config(**kw: Any) -> RunConfig:
    base: dict[str, Any] = {
        "run_name": "t",
        "run_category": "DEMO_FIXTURE",
        "dataset_config": DATASET,
        "comparators": [
            {"id": "M", "kind": "mock"},
            {"id": "E0", "kind": "char_ngram", "params": {"ngram_range": [2, 3]}},
            {"id": "E1", "kind": "stylometry"},
        ],
        "bootstrap": {"n_resamples": 20, "seed": 1},
    }
    base.update(kw)
    return RunConfig.model_validate(base)


@pytest.fixture(scope="module")
def run_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    tmp = tmp_path_factory.mktemp("run")
    res = run_benchmark(_config(), base_dir=ROOT, artifacts_root=tmp, cache_dir=tmp / "cache")
    return res.run_dir


def test_layout_and_verify(run_dir: Path) -> None:
    for name in ("manifest.json", "metrics.json", "curves.json", "slices.json"):
        assert (run_dir / name).exists()
    assert (run_dir / "predictions.parquet").exists()
    assert (run_dir / "checksums.sha256").exists()
    assert verify_run(run_dir) == []


def test_manifest_provenance(run_dir: Path) -> None:
    m = json.loads((run_dir / "manifest.json").read_text())
    assert m["run_category"] == "DEMO_FIXTURE"
    assert m["pair_manifest_hash"] and m["split_manifest_hash"]
    assert m["thresholds_and_selection_split"]["selection_split"] == "val"
    assert m["test_pair_count"] is None  # never touched outside SEALED_TEST
    assert m["preproc_revision"].startswith("textstyle-core-ingest-")


def test_predictions_only_val_and_hashed_authors(run_dir: Path) -> None:
    df = pd.read_parquet(run_dir / "predictions.parquet")
    assert set(df["split"]) == {"val"}
    real_authors = {json.loads(line)["author_id"] for line in _fixture_lines()}
    assert not (set(df["author_a"]) | set(df["author_b"])) & real_authors
    # Positive pairs keep equal hashed authors; negatives differ.
    assert (df.loc[df.label == 1, "author_a"] == df.loc[df.label == 1, "author_b"]).all()
    assert (df.loc[df.label == 0, "author_a"] != df.loc[df.label == 0, "author_b"]).all()


def test_distance_scores_are_oriented(run_dir: Path) -> None:
    df = pd.read_parquet(run_dir / "predictions.parquet")
    e1 = df[df.comparator == "E1"].dropna(subset=["raw_score"])
    assert (e1["score_semantics"] == "uncalibrated_distance").all()
    np.testing.assert_allclose(e1["score"], -e1["raw_score"])


def test_no_message_text_in_artifacts(run_dir: Path) -> None:
    texts = [json.loads(line)["text"] for line in _fixture_lines()]
    blob = b"".join(p.read_bytes() for p in run_dir.rglob("*") if p.is_file())
    assert not [t for t in texts if len(t) > 25 and t.encode() in blob]


def test_insufficient_not_fabricated(run_dir: Path) -> None:
    rows = json.loads((run_dir / "metrics.json").read_text())["records"]
    for r in rows:
        rec = r["record"]
        if rec["result_status"] != "ok":
            assert rec["value"] is None
    # The synthetic val split is tiny: the primary slice must be insufficient, not a number.
    prim = [
        r["record"]
        for r in rows
        if r["key"] == "tpr_at_fpr_0p05" and r["record"]["slice"].endswith("negative_same_topic")
    ]
    assert prim and all(p["result_status"] == "insufficient" for p in prim)


def test_tampered_metric_fails_verification(run_dir: Path, tmp_path: Path) -> None:
    copy = tmp_path / "copy"
    copy.mkdir()
    for p in run_dir.iterdir():
        (copy / p.name).write_bytes(p.read_bytes())
    body = json.loads((copy / "metrics.json").read_text())
    ok = next(r for r in body["records"] if r["record"]["result_status"] == "ok")
    ok["record"]["value"] = 0.999
    (copy / "metrics.json").write_text(json.dumps(body))
    problems = verify_run(copy)
    assert any("checksum" in p for p in problems)
    write_checksums(copy)  # even with fresh checksums the recomputation catches it
    assert any("metrics.json does not match" in p for p in verify_run(copy))


def test_deterministic_rerun(run_dir: Path, tmp_path: Path) -> None:
    res = run_benchmark(_config(), base_dir=ROOT, artifacts_root=tmp_path, cache_dir=tmp_path)
    assert res.run_id == run_dir.name
    for name in ("metrics.json", "curves.json", "slices.json"):
        assert (res.run_dir / name).read_text() == (run_dir / name).read_text()
    a = pd.read_parquet(res.run_dir / "predictions.parquet")
    b = pd.read_parquet(run_dir / "predictions.parquet")
    pd.testing.assert_frame_equal(a, b)
    with pytest.raises(FileExistsError):
        run_benchmark(_config(), base_dir=ROOT, artifacts_root=tmp_path, cache_dir=tmp_path)


def test_test_split_guard() -> None:
    with pytest.raises(ValidationError, match="SEALED_TEST"):
        _config(eval_split="test")
    with pytest.raises(ValidationError, match="test split"):
        _config(run_category="SEALED_TEST", eval_split="val")
    with pytest.raises(ValidationError, match="unique"):
        _config(comparators=[{"id": "A", "kind": "mock"}, {"id": "A", "kind": "mock"}])


def test_committed_smoke_config_loads() -> None:
    cfg = load_run_config(ROOT / "experiments/configs/smoke_synthetic.yaml")
    assert cfg.run_category == "DEMO_FIXTURE"


class _CountingEncoder:
    name = "count"
    revision = "r1"

    def __init__(self) -> None:
        self.calls = 0

    def encode(self, windows: Sequence[Window], messages: Mapping[str, Message]) -> Any:
        self.calls += len(windows)
        return np.ones((len(windows), 3), dtype=np.float32)


def test_embedding_cache_hits_and_persists(tmp_path: Path) -> None:
    msgs = {
        f"m{i}": Message(message_id=f"m{i}", author_id="a", platform="p", text=f"t{i}")
        for i in range(3)
    }
    ws = [
        Window(window_id=f"w{i}", corpus_id="c", message_ids=(f"m{i}",), n_tokens=1)
        for i in range(3)
    ]
    inner = _CountingEncoder()
    enc = CachingEncoder(inner, tmp_path)
    enc.encode(ws, msgs)
    enc.encode(ws, msgs)
    assert inner.calls == 3 and enc.hits == 3
    enc.save()
    inner2 = _CountingEncoder()
    CachingEncoder(inner2, tmp_path).encode(ws, msgs)
    assert inner2.calls == 0
    changed = {**msgs, "m0": Message(message_id="m0", author_id="a", platform="p", text="other")}
    CachingEncoder(inner2, tmp_path).encode(ws[:1], changed)
    assert inner2.calls == 1  # content change invalidates the key


def _fixture_lines() -> list[str]:
    path = ROOT / "tests/fixtures/synthetic_only/messages.jsonl"
    return path.read_text(encoding="utf-8").splitlines()


@pytest.mark.slow
def test_real_encoders_through_runner(tmp_path: Path) -> None:
    """E2 (LUAR) and E3 (STAR) end to end on the synthetic fixture; second run hits the cache."""
    small = {"window_tokens": 32, "min_window_fraction": 0.25}
    cfg = _config(
        run_name="slow",
        comparators=[
            {"id": "E2", "kind": "luar", "params": small},
            {"id": "E3", "kind": "star", "params": small},
        ],
    )
    cache = tmp_path / "cache"
    res = run_benchmark(cfg, base_dir=ROOT, artifacts_root=tmp_path / "a", cache_dir=cache)
    assert verify_run(res.run_dir) == []
    df = pd.read_parquet(res.run_dir / "predictions.parquet")
    assert set(df["comparator"]) == {"E2", "E3"}
    assert df["score"].notna().mean() > 0.9
    assert (df["score_semantics"] == "uncalibrated_similarity").all()
    timings = json.loads((res.run_dir / "timings.json").read_text())["timings"]
    assert all(t["cache"][0]["misses"] > 0 for t in timings.values())
    res2 = run_benchmark(cfg, base_dir=ROOT, artifacts_root=tmp_path / "b", cache_dir=cache)
    t2 = json.loads((res2.run_dir / "timings.json").read_text())["timings"]
    assert all(t["cache"][0]["misses"] == 0 for t in t2.values())
    a = pd.read_parquet(res2.run_dir / "predictions.parquet")
    pd.testing.assert_frame_equal(a, df)


def test_cross_domain_fit_dataset(tmp_path: Path) -> None:
    """Comparators fit on another dataset's train split; pairs come from dataset_config."""
    import yaml

    other = tmp_path / "synthetic_seed7.yaml"
    cfg = yaml.safe_load((ROOT / DATASET).read_text())
    cfg["seed"] = 7
    cfg["source"] = str(ROOT / cfg["source"])
    other.write_text(yaml.safe_dump(cfg))
    run = _config(run_name="xdom", fit_dataset_config=str(other))
    res = run_benchmark(run, base_dir=ROOT, artifacts_root=tmp_path, cache_dir=tmp_path)
    assert verify_run(res.run_dir) == []
    m = json.loads((res.run_dir / "manifest.json").read_text())
    assert m["fit_dataset_source"] == "synthetic_fixture"
    assert m["fit_split_manifest_hash"] != m["split_manifest_hash"]  # different seed
    same = run_benchmark(
        _config(run_name="xdom"), base_dir=ROOT, artifacts_root=tmp_path, cache_dir=tmp_path
    )
    assert same.run_id != res.run_id
    m2 = json.loads((same.run_dir / "manifest.json").read_text())
    assert m2["fit_split_manifest_hash"] == m2["split_manifest_hash"]


def test_paired_comparison_artifact(run_dir: Path, tmp_path: Path) -> None:
    from textstyle_eval.artifacts.compare import verify_comparison, write_comparison

    runs_root = tmp_path / "runs"
    runs_root.mkdir()
    local = runs_root / run_dir.name
    local.mkdir()
    for p in run_dir.iterdir():
        (local / p.name).write_bytes(p.read_bytes())
    out = write_comparison([local], [("E0", "E1"), ("E0", "E0")], tmp_path, n_resamples=20)
    assert verify_comparison(out, runs_root) == []
    body = json.loads((out / "comparison.json").read_text())
    same = [r for r in body["results"] if r["a"] == r["b"] and r["record"]["value"] is not None]
    assert same and all(r["record"]["value"] == 0.0 for r in same)  # A - A == 0
    assert {r["verdict"] for r in body["results"]} <= {
        "A_better",
        "B_better",
        "inconclusive",
        "insufficient",
        "no_ci",
    }
    # Tampering with a result is caught by recomputation even after re-checksumming.
    body["results"][0]["record"]["warnings"] = ["edited"]
    (out / "comparison.json").write_text(json.dumps(body))
    write_checksums(out)
    assert any("does not match" in p for p in verify_comparison(out, runs_root))


def test_comparison_rejects_different_pairs(run_dir: Path, tmp_path: Path) -> None:
    import yaml
    from textstyle_eval.artifacts.compare import write_comparison

    other_cfg = tmp_path / "seed7.yaml"
    cfg = yaml.safe_load((ROOT / DATASET).read_text())
    cfg["seed"], cfg["source"] = 7, str(ROOT / cfg["source"])
    other_cfg.write_text(yaml.safe_dump(cfg))
    other = run_benchmark(
        _config(run_name="other", dataset_config=str(other_cfg)),
        base_dir=ROOT,
        artifacts_root=tmp_path,
        cache_dir=tmp_path,
    )
    with pytest.raises(ValueError, match="pair manifest"):
        write_comparison([run_dir, other.run_dir], [("E0", "E1")], tmp_path)


def _unit(v: Any) -> Any:
    return v / np.linalg.norm(v)


def test_snorm_matches_hand_computation() -> None:
    from textstyle_core.encoders import MockEncoder
    from textstyle_core.encoders.pooling import pool
    from textstyle_core.schemas import Corpus
    from textstyle_core.scoring import EmbeddingCosineScorer
    from textstyle_eval.runner.comparators import SNormScorer, _windower

    msgs = [Message.model_validate_json(line) for line in _fixture_lines()]

    def corpus(author: str, slot: Any = "A", n: int = 12) -> Corpus:
        ms = tuple(m for m in msgs if m.author_id == author)[:n]
        return Corpus(
            corpus_id=f"{author}{slot}",
            author_slot=slot,
            messages=ms,
            source_dataset="synthetic_fixture",
        )

    inner = EmbeddingCosineScorer(MockEncoder(), _windower({"window_tokens": 32}))
    cohort = [corpus(f"p{i:02d}") for i in range(10, 20)]
    a, b = corpus("p01"), corpus("p02", "B")
    for top_k in (None, 3):
        sn = SNormScorer(inner, cohort, top_k)
        got = sn.score(a, b).raw_score
        va = _unit(pool(inner._embed(a), "mean"))
        vb = _unit(pool(inner._embed(b), "mean"))
        coh = np.stack([_unit(pool(inner._embed(c), "mean")) for c in cohort])
        s = float(va @ vb)

        def stats(v: Any, coh: Any = coh, top_k: int | None = top_k) -> tuple[float, float]:
            sims = coh @ v
            if top_k:
                sims = np.sort(sims)[-top_k:]
            return float(sims.mean()), float(sims.std())

        (ma, sa), (mb, sb) = stats(va), stats(vb)
        assert got == pytest.approx(0.5 * ((s - ma) / sa + (s - mb) / sb), rel=1e-4)
    with pytest.raises(ValueError, match="at least 5"):
        SNormScorer(inner, cohort[:3], None)


def test_asymmetric_slices_end_to_end(tmp_path: Path) -> None:
    import yaml

    cfg = yaml.safe_load((ROOT / DATASET).read_text())
    cfg["source"] = str(ROOT / cfg["source"])
    cfg["pairs"]["questioned_sizes"] = [1, 2]
    p = tmp_path / "asym.yaml"
    p.write_text(yaml.safe_dump(cfg))
    res = run_benchmark(
        _config(
            run_name="asym", dataset_config=str(p), comparators=[{"id": "E1", "kind": "stylometry"}]
        ),
        base_dir=ROOT,
        artifacts_root=tmp_path,
        cache_dir=tmp_path,
    )
    assert verify_run(res.run_dir) == []
    names = {s["slice"] for s in json.loads((res.run_dir / "slices.json").read_text())["slices"]}
    assert {"mps=3vs1|neg=all", "mps=3vs2|neg=all", "mps=10vs1|neg=all", "mps=3|neg=all"} <= names
    df = pd.read_parquet(res.run_dir / "predictions.parquet")
    allslice = json.loads((res.run_dir / "slices.json").read_text())["slices"]
    n_all = next(s["n_pairs"] for s in allslice if s["slice"] == "mps=all|neg=all")
    assert n_all == int(df["questioned_size"].isna().sum())  # "all" pools symmetric pairs only


def test_sealed_run_writes_a_verifiable_manifest(tmp_path: Path) -> None:
    cfg = _config(
        run_category="SEALED_TEST",
        eval_split="test",
        comparators=[{"id": "M", "kind": "mock"}],
    )
    res = run_benchmark(cfg, base_dir=ROOT, artifacts_root=tmp_path, cache_dir=tmp_path / "c")
    m = json.loads((res.run_dir / "manifest.json").read_text())
    assert m["run_category"] == "SEALED_TEST"
    assert m["thresholds_and_selection_split"]["selection_split"] == "none"
    assert m["test_pair_count"] and m["test_pair_count"] > 0
    assert verify_run(res.run_dir) == []


def test_verify_without_predictions_is_partial(run_dir: Path, tmp_path: Path) -> None:
    import shutil

    from textstyle_eval.artifacts.verify import verify_without_predictions

    copy = tmp_path / "copy"
    shutil.copytree(run_dir, copy)
    (copy / "predictions.parquet").unlink()
    problems, digest = verify_without_predictions(copy)
    assert problems == [] and digest is not None and len(digest) == 64
    (copy / "metrics.json").write_text((copy / "metrics.json").read_text() + " ")
    problems, _ = verify_without_predictions(copy)
    assert any("metrics.json" in p for p in problems)  # tampering still caught
