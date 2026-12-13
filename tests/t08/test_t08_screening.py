"""T08 screening evaluation: design rules, frozen thresholds and a synthetic end-to-end smoke run.

Synthetic data only: author IDs, topics, threads and scores are generated here. No text exists.
"""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest
import textstyle_eval.t08_screening as t8
from textstyle_core.decision import DecisionPolicy
from textstyle_eval.artifacts.io import check_checksums

REPO = Path(__file__).resolve().parents[2]
CONFIG = REPO / "experiments/configs/t08_screening_forum.yaml"
PROFILE = "artifacts/models/profile-luar-1668bbdc.json"


def _cfg() -> dict[str, Any]:
    return t8.load_config(CONFIG)


def _thresholds() -> t8.FrozenThresholds:
    th = _cfg()["thresholds"]
    keys = (
        "support_log10_lr",
        "inconsistent_log10_lr",
        "min_questioned_messages",
        "population",
        "bundle_sha256",
        "profile_json_sha256",
    )
    return t8.load_frozen_thresholds(
        REPO / th["profile_json"], th["register"], {k: th[k] for k in keys}
    )


# ------------------------------------------------------------------ synthetic world


def _meta(seed: int = 0) -> tuple[pd.DataFrame, set[str]]:
    """Topics with 110, 40 and 34 eligible-size authors, a few short authors, a few excluded
    ones, and a minority of messages in a second topic."""
    rng = np.random.default_rng(seed)
    rows = []
    sizes = {"alpha": 110, "beta": 40, "gamma": 34}
    excluded: set[str] = set()
    t0 = 1_483_228_800  # 2017-01-01 UTC
    for topic, n in sizes.items():
        for i in range(n + 6):
            author = f"syn_{topic}_{i:03d}"
            n_msgs = 55 if i < n else 12  # the last 6 are too short
            if i in (0, 1) and topic == "alpha":
                excluded.add(author)
            ts = np.sort(rng.integers(t0, t0 + 365 * 86400, n_msgs))
            for j in range(n_msgs):
                rows.append(
                    (author, topic, f"{topic}_c{rng.integers(0, 3000)}", f"{author}_m{j}", ts[j])
                )
            rows.append((author, "other", "other_c0", f"{author}_x", ts[0]))
    meta = pd.DataFrame(rows, columns=list(t8.META_COLUMNS))
    return meta, excluded


def _scores(design: pd.DataFrame, seed: int = 1) -> pd.DataFrame:
    """Synthetic log10 LR: latent author vectors, noisy windows, a fixed linear map of cosine.
    Not a calibrator; it only exercises the pipeline."""
    rng = np.random.default_rng(seed)
    authors = sorted(set(design.query_author) | set(design.candidate_author))
    z = {a: rng.normal(size=16) for a in authors}
    pairs = design[["cell", "query_author", "candidate_author"]].drop_duplicates()
    out = []
    for cell, q, c in pairs.itertuples(index=False):
        u = z[q] + rng.normal(scale=0.9, size=16)
        v = z[c] + rng.normal(scale=0.9, size=16)
        cos = float(u @ v / np.linalg.norm(u) / np.linalg.norm(v))
        out.append((cell, q, c, 3.0 * (cos - 0.3)))
    return pd.DataFrame(out, columns=["cell", "query_author", "candidate_author", "log10_lr"])


def _design(cfg: dict[str, Any]) -> pd.DataFrame:
    meta, excluded = _meta()
    parts = []
    for cell in cfg["cells"]:
        cohort, _ = t8.select_cohort(
            meta,
            known_messages=cell["known_messages"],
            questioned_messages=cell["questioned_messages"],
            min_messages=cfg["dataset"]["audit"]["min_messages"],
            excluded_authors=excluded,
        )
        d, _ = t8.build_design(cohort, seed=cfg["design_seed"])
        parts.append(d.assign(cell=cell["name"]))
    return pd.concat(parts, ignore_index=True)


def _smoke(tmp: Path) -> Path:
    cfg = _cfg()
    design = _design(cfg)
    scores = _scores(design)
    scores.loc[scores.index[3], "log10_lr"] = np.nan  # one comparison without a score
    return t8.run(
        tmp,
        config=cfg,
        design=design,
        pair_scores=scores,
        thresholds=_thresholds(),
        provenance={"data": "synthetic smoke (tests/t08)", "synthetic": True},
    )


# ------------------------------------------------------------------ tests


def test_config_thresholds_match_the_frozen_profile() -> None:
    th = _thresholds()
    assert th.register == "forum"
    assert th.support_log10_lr > th.inconsistent_log10_lr
    with pytest.raises(ValueError, match="frozen threshold mismatch"):
        t8.load_frozen_thresholds(REPO / PROFILE, "forum", {"support_log10_lr": 0.5})


def test_config_is_research_only_and_frozen(tmp_path: Path) -> None:
    cfg = _cfg()
    assert cfg["run_category"] == "RESEARCH"
    assert tuple(cfg["k_values"]) == (5, 10, 25, 50, 100)
    bad = CONFIG.read_text().replace("run_category: RESEARCH", "run_category: VALIDATE")
    (tmp_path / "c.yaml").write_text(bad)
    with pytest.raises(ValueError, match="RESEARCH"):
        t8.load_config(tmp_path / "c.yaml")


def test_decide_matches_decision_policy() -> None:
    th = _thresholds()
    pol = DecisionPolicy(
        th.support_log10_lr, th.inconsistent_log10_lr, th.min_questioned_messages, 1, 0.05, 0.05, ""
    )
    for v in np.linspace(-3, 3, 241):
        for q in (1, 5, 25):
            assert t8.decide(float(v), q, th) == pol.decide(float(v), q, 25)[0]
    assert t8.decide(float("nan"), 25, th) == "INCONCLUSIVE"


def test_select_cohort_rules() -> None:
    meta, excluded = _meta()
    cohort, counts = t8.select_cohort(
        meta, known_messages=25, questioned_messages=5, min_messages=40, excluded_authors=excluded
    )
    assert counts["authors_excluded_prior_use"] == 2
    assert counts["authors_below_min_messages"] == 18
    assert not set(cohort.author_id) & excluded
    assert set(cohort.topic) == {"alpha", "beta", "gamma"}  # main topic, never "other"
    for r in cohort.to_dict("records"):
        assert len(r["known_ids"]) == 25 and len(r["questioned_ids"]) == 5
        assert not set(r["known_conversations"]) & set(r["questioned_conversations"])
    with pytest.raises(ValueError, match="metadata only"):
        t8.select_cohort(
            meta.assign(text=""),
            known_messages=25,
            questioned_messages=5,
            min_messages=40,
            excluded_authors=(),
        )


def test_design_is_nested_topic_matched_and_thread_disjoint() -> None:
    meta, excluded = _meta()
    cohort, _ = t8.select_cohort(
        meta, known_messages=25, questioned_messages=5, min_messages=40, excluded_authors=excluded
    )
    design, short = t8.build_design(cohort, seed=8)
    topic = dict(zip(cohort.author_id, cohort.topic, strict=True))
    kc = dict(zip(cohort.author_id, cohort.known_conversations, strict=True))
    qc = dict(zip(cohort.author_id, cohort.questioned_conversations, strict=True))
    for (q, k, cond), g in design.groupby(["query_author", "k", "condition"]):
        assert len(g) == k
        assert g.candidate_author.is_unique
        assert (g.candidate_author.map(topic) == topic[q]).all()
        imp = g[~g.is_truth]
        assert q not in set(imp.candidate_author)
        assert all(not set(kc[c]) & set(qc[q]) for c in imp.candidate_author)
        assert g.is_truth.sum() == (1 if cond == "present" else 0)
    # nested: absent(5) is a prefix of absent(100); present(K) impostors = absent(K) minus last
    q0 = design.query_author.iloc[0]
    a = design[(design.query_author == q0) & (design.condition == "absent")]
    small = list(a[a.k == 5].candidate_author)
    big = list(a[a.k == a.k.max()].candidate_author)
    assert big[:5] == small
    p = design[(design.query_author == q0) & (design.condition == "present") & (design.k == 5)]
    assert list(p[~p.is_truth].candidate_author) == small[:4]
    # beta (40) and gamma (34) cannot field 50 or 100 impostors
    assert short["queries_short_of_impostors_k50"] >= 74
    assert short["queries_short_of_impostors_k5"] == 0


def test_top1_requires_strict_win_and_missing_scores_rank_last() -> None:
    d = pd.DataFrame(
        {
            "cell": "c",
            "query_author": "q",
            "topic": "t",
            "k": 3,
            "condition": "present",
            "candidate_author": ["q", "a", "b"],
            "is_truth": [True, False, False],
            "order": [-1, 0, 1],
        }
    )

    def outcome(lrs: list[float]) -> dict[str, Any]:
        ps = pd.DataFrame(
            {
                "cell": "c",
                "query_author": "q",
                "candidate_author": ["q", "a", "b"],
                "log10_lr": lrs,
                "decision": ["SUPPORTS" if v >= 0.59 else "INCONCLUSIVE" for v in lrs],
            }
        )
        return dict(t8.query_outcomes(d, ps).iloc[0])

    assert outcome([1.0, 0.2, np.nan])["top1"]
    tie = outcome([1.0, 1.0, 0.0])
    assert not tie["top1"] and tie["top1_tie"]
    assert tie["n_false_supports"] == 1 and tie["any_false_supports"]
    assert not outcome([np.nan, 0.2, 0.1])["top1"]


def test_synthetic_smoke_run_verifies_and_is_reproducible(tmp_path: Path) -> None:
    run1 = _smoke(tmp_path / "a")
    run2 = _smoke(tmp_path / "b")
    assert run1.name == run2.name
    assert (run1 / "checksums.sha256").read_text() == (run2 / "checksums.sha256").read_text()
    assert t8.verify_run(run1, profile_root=REPO) == []

    report = json.loads((run1 / "report.json").read_text())
    assert report["research_only"] is True
    assert report["activates_product_screening"] is False
    assert report["writes_threshold"] is False
    assert set(report["cells"]) == {"k25_q5", "k25_q25"}
    strata = report["cells"]["k25_q5"]["strata"]
    assert {(s["k"], s["condition"]) for s in strata} == {
        (k, c) for k in t8.K_VALUES for c in t8.CONDITIONS
    }
    by = {(s["k"], s["condition"]): s for s in strata}
    # K=100: only topic alpha (108 eligible authors) can field it -> estimated pooled
    s100 = by[(100, "absent")]
    assert s100["status"] == "estimated" and s100["n_topics"] == 1
    assert s100["by_topic"]["alpha"]["status"] == "estimated"
    # every topic at K=5; gamma (34 authors) is estimated, nothing has < 30 query authors yet
    s5 = by[(5, "present")]
    assert s5["n_query_authors"] == s5["n_queries"] == 108 + 40 + 34
    m = s5["metrics"]
    for name in ("top1", "any_false_supports", "truth_supports"):
        r = m[name]
        assert r["denominator"] == s5["n_query_authors"]
        assert r["ci_lower"] <= r["value"] <= r["ci_upper"]
    # nested design: more candidates can only add false SUPPORTS for the same queries
    a5 = by[(5, "absent")]["metrics"]["any_false_supports"]["value"]
    a25 = by[(25, "absent")]["metrics"]["any_false_supports"]["value"]
    assert a25 >= a5
    assert report["cells"]["k25_q5"]["pair_level"]["impostor_pairs"]["n_authors"] > 0
    common = report["cells"]["k25_q5"]["common_query_strata"]
    assert common["k_defining_set"] == 100
    assert {s["n_query_authors"] for s in common["strata"]} == {s100["n_query_authors"]}

    per_query = pd.read_parquet(run1 / "per_query.parquet")
    for df in (per_query, pd.read_parquet(run1 / "pair_scores.parquet")):
        assert not set(df.columns) & set(t8.FORBIDDEN_COLUMNS)
        assert not df.query_author.str.startswith("syn_").any()  # author IDs are hashed


def test_small_strata_are_insufficient_not_estimated(tmp_path: Path) -> None:
    cfg = _cfg()
    design = _design(cfg)
    keep = design.query_author.str.startswith("syn_gamma") & (design.cell == "k25_q5")
    design = design[keep].copy()
    cfg["cells"] = [c for c in cfg["cells"] if c["name"] == "k25_q5"]
    cfg["min_query_authors"] = 35  # gamma has 34 query authors
    run_dir = t8.run(
        tmp_path,
        config=cfg,
        design=design,
        pair_scores=_scores(design),
        thresholds=_thresholds(),
        provenance={"synthetic": True},
    )
    report = json.loads((run_dir / "report.json").read_text())
    for s in report["cells"]["k25_q5"]["strata"]:
        assert s["status"] == "insufficient authors"
        assert all(r["value"] is None for r in s["metrics"].values())
        assert "independence_reference_any_false_supports" not in s
    assert t8.verify_run(run_dir, profile_root=REPO) == []


def test_verify_catches_tampering(tmp_path: Path) -> None:
    run_dir = _smoke(tmp_path)
    ps = pd.read_parquet(run_dir / "pair_scores.parquet")
    ps.loc[0, "decision"] = "SUPPORTS" if ps.loc[0, "decision"] != "SUPPORTS" else "INCONSISTENT"
    ps.to_parquet(run_dir / "pair_scores.parquet", index=False)
    problems = t8.verify_run(run_dir, profile_root=REPO)
    assert "checksum mismatch pair_scores.parquet" in problems
    assert "stored decisions differ from the frozen thresholds" in problems


def test_verify_rejects_a_consistent_run_built_with_a_different_policy(tmp_path: Path) -> None:
    """A run made end to end with other thresholds (config, provenance, report and decisions all
    agree with each other, the real profile file and hash are referenced) must not verify."""
    cfg = _cfg()
    real = _thresholds()
    other = t8.FrozenThresholds(**{**asdict(real), "support_log10_lr": 0.2})
    cfg["thresholds"] = {**cfg["thresholds"], "support_log10_lr": 0.2}
    design = _design(cfg)
    run_dir = t8.run(
        tmp_path,
        config=cfg,
        design=design,
        pair_scores=_scores(design),
        thresholds=other,
        provenance={"synthetic": True},
    )
    assert check_checksums(run_dir) == []
    problems = t8.verify_run(run_dir, profile_root=REPO)
    assert any(
        p.startswith("config.json thresholds differ from the frozen profile") for p in problems
    )
    assert "provenance.json threshold support_log10_lr differs from the frozen profile" in problems
    assert "report.json threshold support_log10_lr differs from the frozen profile" in problems
    assert "stored decisions differ from the frozen thresholds" in problems


def test_verify_rejects_recorded_thresholds_that_differ_from_the_config(tmp_path: Path) -> None:
    """Config still carries the frozen values, but provenance and report record another policy
    (and decisions follow it): the recorded policy is not the profile's."""
    cfg = _cfg()
    other = t8.FrozenThresholds(**{**asdict(_thresholds()), "inconsistent_log10_lr": -0.1})
    design = _design(cfg)
    run_dir = t8.run(
        tmp_path,
        config=cfg,
        design=design,
        pair_scores=_scores(design),
        thresholds=other,
        provenance={"synthetic": True},
    )
    problems = t8.verify_run(run_dir, profile_root=REPO)
    assert not any(p.startswith("config.json") for p in problems)
    assert "provenance.json threshold inconsistent_log10_lr differs from the frozen profile" in (
        problems
    )
    assert "stored decisions differ from the frozen thresholds" in problems


def _run_cohort(tmp: Path, meta: pd.DataFrame, cfg: dict[str, Any]) -> Path:
    cell = cfg["cells"][0]
    cohort, _ = t8.select_cohort(
        meta,
        known_messages=cell["known_messages"],
        questioned_messages=cell["questioned_messages"],
        min_messages=cfg["dataset"]["audit"]["min_messages"],
        excluded_authors=(),
    )
    d, _ = t8.build_design(cohort, seed=cfg["design_seed"])
    design = d.assign(cell=cell["name"])
    return t8.run(
        tmp,
        config=cfg,
        design=design,
        pair_scores=_scores(design),
        thresholds=_thresholds(),
        provenance={"synthetic": True},
    )


def _assert_empty_stratum(s: dict[str, Any]) -> None:
    assert s["status"] == "insufficient authors"
    assert s["n_queries"] == s["n_query_authors"] == 0
    assert s.get("by_topic", {}) == {}
    for r in s["metrics"].values():
        assert r["value"] is None and r["numerator"] == 0 and r["denominator"] == 0
    names = set(s["metrics"])
    if s["condition"] == "present":
        assert {"top1", "truth_supports", "truth_supports_and_no_false_supports"} <= names
    else:
        assert "top1" not in names


def test_zero_query_cohort_reports_every_stratum_as_insufficient(tmp_path: Path) -> None:
    """Four authors in one topic: no query can field even K=5. The run must not crash, and
    every planned stratum must appear with zero denominators."""
    cfg = _cfg()
    cfg["cells"] = [c for c in cfg["cells"] if c["name"] == "k25_q5"]
    meta, _ = _meta()
    meta = meta[meta.author_id.isin([f"syn_gamma_{i:03d}" for i in range(4)])]
    run_dir = _run_cohort(tmp_path, meta, cfg)
    per_query = pd.read_parquet(run_dir / "per_query.parquet")
    assert per_query.empty and tuple(per_query.columns) == t8.OUTCOME_COLUMNS
    cell = json.loads((run_dir / "report.json").read_text())["cells"]["k25_q5"]
    assert {(s["k"], s["condition"]) for s in cell["strata"]} == {
        (k, c) for k in t8.K_VALUES for c in t8.CONDITIONS
    }
    for s in cell["strata"]:
        _assert_empty_stratum(s)
    assert cell["common_query_strata"]["k_defining_set"] == 100
    for s in cell["common_query_strata"]["strata"]:
        _assert_empty_stratum(s)
    assert cell["pair_level"] == {"impostor_pairs": None, "truth_pairs": None}
    assert t8.verify_run(run_dir, profile_root=REPO) == []


def test_cohort_that_cannot_field_k100_keeps_the_planned_strata(tmp_path: Path) -> None:
    """Topic gamma alone (34 query authors, 33 impostors each): K=5..25 are estimated, K=50 and
    K=100 are explicit zero rows, and the common-query set is defined by the configured K=100
    (so it is empty), not by the largest K observed."""
    cfg = _cfg()
    cfg["cells"] = [c for c in cfg["cells"] if c["name"] == "k25_q5"]
    meta, _ = _meta()
    run_dir = _run_cohort(tmp_path, meta[meta.author_id.str.startswith("syn_gamma")], cfg)
    cell = json.loads((run_dir / "report.json").read_text())["cells"]["k25_q5"]
    by = {(s["k"], s["condition"]): s for s in cell["strata"]}
    assert set(by) == {(k, c) for k in t8.K_VALUES for c in t8.CONDITIONS}
    for k in (5, 10, 25):
        for c in t8.CONDITIONS:
            assert by[(k, c)]["status"] == "estimated"
            assert by[(k, c)]["n_query_authors"] == 34
    for k in (50, 100):
        for c in t8.CONDITIONS:
            _assert_empty_stratum(by[(k, c)])
    common = cell["common_query_strata"]
    assert common["k_defining_set"] == 100
    assert len(common["strata"]) == len(t8.K_VALUES) * len(t8.CONDITIONS)
    for s in common["strata"]:
        _assert_empty_stratum(s)
    assert t8.verify_run(run_dir, profile_root=REPO) == []


def test_run_refuses_decisions_that_disagree_with_frozen_thresholds(tmp_path: Path) -> None:
    cfg = _cfg()
    design = _design(cfg)
    scores = _scores(design).assign(decision="SUPPORTS")
    with pytest.raises(ValueError, match="frozen thresholds"):
        t8.run(
            tmp_path,
            config=cfg,
            design=design,
            pair_scores=scores,
            thresholds=_thresholds(),
            provenance={},
        )


def test_prior_use_exclusions_from_synthetic_convokit_metadata(tmp_path: Path) -> None:
    cfg = _cfg()
    ds = cfg["dataset"]
    t17, t18 = 1_483_228_800 + 86400, 1_514_764_800 + 86400

    def write(sub: str, rows: list[tuple[str, int]]) -> None:
        d = tmp_path / ds["source"] / f"subreddit-{sub}"
        d.mkdir(parents=True)
        lines = [
            json.dumps({"id": f"{sub}{i}", "speaker": s, "timestamp": t, "text": "synthetic"})
            for i, (s, t) in enumerate(rows)
        ]
        (d / "utterances.jsonl").write_text("\n".join(lines) + "\n")

    n = ds["audit"]["min_messages"]
    for sub in ds["subreddits"]:
        rows = [("fresh_a", t17)] * n + [("later_b", t17)] * n + [("later_b", t18)]
        rows += [("chess_c", t17)] * n + [("split_d", t17)] * n + [("helper_bot", t17)] * n
        rows += [("short_e", t17)] * (n - 1)
        write(sub, rows)
    for sub in ds["exclusions"]["all_years_subreddits"]:
        write(sub, [("chess_c", 1_300_000_000)])
    manifest = tmp_path / ds["exclusions"]["split_manifests"][0]
    manifest.parent.mkdir(parents=True)
    manifest.write_text(json.dumps({"authors": {"train": ["split_d"], "val": [], "test": []}}))
    excluded, counts = t8.convokit_prior_use(cfg, repo=tmp_path)
    assert {"later_b", "chess_c", "split_d", "helper_bot"} <= excluded
    assert "fresh_a" not in excluded and "short_e" not in excluded
    assert set(counts["upper_bound_accounts_per_subreddit"].values()) == {1}


def test_cli_verify(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    run_dir = _smoke(tmp_path)
    assert t8.main(["verify", str(run_dir)]) == 0
    assert capsys.readouterr().out.strip() == "OK"
    assert t8.main(["bogus"]) == 2
