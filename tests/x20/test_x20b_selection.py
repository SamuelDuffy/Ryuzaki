"""X20b author selection, manifest and out-of-sample detector (synthetic data only)."""

from __future__ import annotations

import importlib.util
import json
import sys
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from textstyle_core.schemas import Message

_REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("x20", _REPO / "scripts" / "x20_forgery.py")
assert _spec is not None and _spec.loader is not None
x20 = importlib.util.module_from_spec(_spec)
sys.modules["x20"] = x20  # dataclasses resolve annotations through sys.modules
_spec.loader.exec_module(x20)

TOPICS = ("alpha", "beta", "gamma")


def _authors(n: int, n_msgs: int, prefix: str = "a") -> dict[str, list[Message]]:
    by: dict[str, list[Message]] = defaultdict(list)
    for i in range(n):
        a = f"{prefix}{i:03d}"
        for j in range(n_msgs):
            by[a].append(
                Message(
                    message_id=f"{a}-m{j:03d}",
                    author_id=a,
                    platform="synthetic",
                    text=f"synthetic message {j}",
                    timestamp_utc=datetime(2018, 1, 1, tzinfo=UTC),
                    topic=TOPICS[i % len(TOPICS)],
                )
            )
    return dict(by)


def test_draw_pairs_respects_exclusion_and_disjoint_message_sets() -> None:
    by = _authors(30, 70)
    exclude = {f"a{i:03d}" for i in range(10)}
    pairs = x20.draw_pairs(by, 8, np.random.default_rng(1), exclude)
    used = [p["target"] for p in pairs] + [p["source"] for p in pairs]
    assert not set(used) & exclude
    assert len(used) == len(set(used)) == 16
    for p in pairs:
        known, ref, gen = set(p["known"]), set(p["reference"]), set(p["genuine"])
        assert (len(known), len(ref), len(gen)) == (x20.K_KNOWN, x20.K_REF, x20.K_Q)
        assert not (known & ref or known & gen or ref & gen)
        assert all(m.startswith(p["target"]) for m in known | ref | gen)
        assert all(m.startswith(p["source"]) for m in p["source_msgs"])


def test_draw_pairs_is_seeded_and_empty_exclusion_keeps_the_x20_draw() -> None:
    by = _authors(20, 70)
    a = x20.draw_pairs(by, 5, np.random.default_rng(20), set())
    b = x20.draw_pairs(by, 5, np.random.default_rng(20), set())
    assert a == b
    # an exclusion that removes nobody eligible must not change the draw either
    c = x20.draw_pairs(by, 5, np.random.default_rng(20), {"nobody"})
    assert c == a


def test_draw_pairs_refuses_a_plan_the_pool_cannot_fill() -> None:
    by = _authors(6, 70) | _authors(10, 20, prefix="s")  # 6 eligible targets
    with pytest.raises(ValueError, match="6 eligible targets"):
        x20.draw_pairs(by, 7, np.random.default_rng(0), set())


def test_genuine_only_authors_are_fresh() -> None:
    by = _authors(12, 40)
    used = {f"a{i:03d}" for i in range(9)}
    g = x20.draw_genuine_only(by, 3, np.random.default_rng(0), used, start_pid=50)
    assert {e["target"] for e in g} == {"a009", "a010", "a011"}
    assert [e["pid"] for e in g] == [50, 51, 52]
    assert all(len(e["known"]) == 25 and len(e["genuine"]) == 10 for e in g)
    assert all(not set(e["known"]) & set(e["genuine"]) for e in g)
    with pytest.raises(ValueError):
        x20.draw_genuine_only(by, 4, np.random.default_rng(0), used, start_pid=0)


def _entry(t: str, s: str | None) -> dict[str, Any]:
    return {"target": t, "source": s}


def test_check_disjoint_rejects_test_prior_outside_and_reused_authors() -> None:
    allowed = {"a", "b", "c", "d"}
    ok = x20.check_disjoint(
        [_entry("a", "b"), _entry("c", None)], allowed=allowed, test={"t"}, prior={"p"}
    )
    assert set(ok.values()) == {0}
    for bad in (
        [_entry("a", "t")],  # test author
        [_entry("a", "p")],  # used by X20
        [_entry("z", "b")],  # outside the allowed val pool
        [_entry("a", "b"), _entry("b", None)],  # one author twice
    ):
        with pytest.raises(ValueError, match="violates the plan"):
            x20.check_disjoint(bad, allowed=allowed | {"t", "p"}, test={"t"}, prior={"p"})


def test_manifest_holds_hashes_and_counts_only() -> None:
    by = _authors(20, 70)
    pairs = x20.draw_pairs(by, 4, np.random.default_rng(3), set())
    for e in pairs:
        e["role"], e["half"] = "apply", "fit"
    plan = x20.PLANS["x20b"]
    m = x20.build_manifest(pairs, plan, {"checks": {"test_overlap": 0}})
    blob = json.dumps(m)
    assert "synthetic message" not in blob
    assert not any(a in blob for a in by)  # no raw author IDs, no message IDs
    assert m["generations_planned"] == 4 * x20.GENS_PER_PAIR == 1000
    assert m["counts"] == {"forgery:apply:fit-half": 4}
    assert m["distinct_authors"] == 8


def _rows(
    rng: np.random.Generator, n: int, role: str, prefix: str, c2_shift: float
) -> list[dict[str, Any]]:
    """Genuine: LUAR and STAR agree (high). C1: both low. C2: LUAR pushed up, STAR stays low."""
    rows = []
    for i in range(n):
        t = f"{prefix}{i}"
        for cond, e2, e3 in (
            ("genuine", 0.8, 0.8),
            ("C0", 0.2, 0.2),
            ("C1", 0.3, 0.3),
            ("C2", 0.3 + c2_shift, 0.3),
        ):
            rows.append(
                {
                    "pid": i,
                    "kind": "forgery",
                    "role": role,
                    "target": t,
                    "source": f"s{t}",
                    "condition": cond,
                    "E2": e2 + rng.normal(0, 0.05),
                    "E3": e3 + rng.normal(0, 0.05),
                }
            )
    return rows


def test_detector_threshold_comes_from_fit_authors_only() -> None:
    rng = np.random.default_rng(0)
    fit = _rows(rng, 40, "fit", "f", c2_shift=0.5)
    apply = _rows(rng, 60, "apply", "x", c2_shift=0.5)
    det = x20.disagreement_detector(fit + apply, fit_on="C1", fa_quantile=5.0, in_sample=False)
    assert det["n_fit_authors"] == 40 and det["evaluated_on"] == "apply"
    assert det["n_evaluated_authors"] == 60
    assert det["C2_flagged"]["n"] == 60 and det["genuine_false_alarm"]["n"] == 60
    # poisoning the APPLY genuine rows must not move the fitted threshold
    poisoned = [{**r, "E3": r["E3"] - 0.6} if r["condition"] == "genuine" else r for r in apply]
    det2 = x20.disagreement_detector(fit + poisoned, fit_on="C1", fa_quantile=5.0, in_sample=False)
    assert det2["threshold"] == det["threshold"]
    assert det2["genuine_false_alarm"]["rate"] > det["genuine_false_alarm"]["rate"]
    assert det2["criterion"]["met"] is False


def test_detector_missing_scores_count_against_it() -> None:
    rng = np.random.default_rng(1)
    fit = _rows(rng, 30, "fit", "f", c2_shift=0.5)
    apply = _rows(rng, 20, "apply", "x", c2_shift=0.5)
    for r in apply:
        if r["target"] == "x0":
            r["E3"] = None
    det = x20.disagreement_detector(fit + apply, fit_on="C1", fa_quantile=5.0, in_sample=False)
    assert det["genuine_false_alarm"]["k"] >= 1  # missing genuine = false alarm
    assert det["C2_flagged"]["n"] == 20


def test_x20_in_sample_detector_reproduces_the_committed_result() -> None:
    """The refactor keeps X20's in-sample numbers (committed rows: hashed IDs, no text)."""
    path = _REPO / "artifacts/analyses/x20_forgery-9e13c44b"
    rows = json.loads((path / "rows.json").read_text())["rows"]
    want = json.loads((path / "results.json").read_text())["disagreement_detector"]
    got = x20.disagreement_detector(rows, fit_on="C1", fa_quantile=5.0, in_sample=True)
    for key in ("genuine_false_alarm", "C2_flagged"):
        assert {k: got[key][k] for k in ("k", "n", "rate", "ci")} == want[key]
    assert {k: got["C1_flagged"][k] for k in ("k", "n", "rate")} == {
        k: want["C1_flagged_in_sample"][k] for k in ("k", "n", "rate")
    }


def test_x20b_plan_is_out_of_sample_and_excludes_x20() -> None:
    plan = x20.PLANS["x20b"]
    assert not plan.in_sample
    assert plan.fit_rows is not None and (_REPO / plan.fit_rows).exists()
    assert "data/derived/x20/state.json" in plan.exclude_states
    assert x20.PLANS["x20"].in_sample and x20.PLANS["x20"].halves == ("eval",)
