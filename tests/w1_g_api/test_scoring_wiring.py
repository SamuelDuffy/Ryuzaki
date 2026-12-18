"""W3-F pipeline branches with a synthetic bundle (no model downloads, no real text)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from textstyle_api.conversations import ConversationFacts, SideConversations
from textstyle_api.scoring_wiring import LuarPipeline
from textstyle_core.decision import DecisionPolicy
from textstyle_core.quality.register import RegisterGate
from textstyle_core.schemas import ComponentScore, Corpus, Message, QualityReport

SEPARATE = ConversationFacts(
    SideConversations(frozenset({("e1", "t1")}), 20, 0),
    SideConversations(frozenset({("e2", "t2")}), 8, 0),
)


class Pipeline(LuarPipeline):
    """LuarPipeline whose callers established separate conversations.

    These tests are not about the forum same-conversation condition
    (test_forum_same_conversation.py); without facts the forum route withholds SUPPORTS."""

    def __call__(self, *args: Any, **kw: Any) -> Any:
        kw.setdefault("conversation", SEPARATE)
        return super().__call__(*args, **kw)


def _forum(i: int) -> str:
    return f"Honestly I think point {i} is overrated, but the thread makes a fair case."


def _irc(i: int) -> str:
    return f"lol {i} brb"


def _ai(i: int) -> str:
    return f"Certainly! I hope this message finds you well regarding item {i}. Best regards."


def _windows(f: object, n: int) -> list[list[str]]:
    return [[f(i * 10 + j) for j in range(5)] for i in range(n)]  # type: ignore[operator]


@dataclass
class _Fitted:
    policy: DecisionPolicy

    def log10_lr(self, scores: dict[str, float], n_known: int, n_questioned: int) -> float:
        return 10.0 * (scores["E2"] - 0.5)  # monotone stand-in for fusion + calibration


class _StubScorer:
    name = "stub"

    def __init__(self, value: float) -> None:
        self.value = value
        self.seen: tuple[int, int] | None = None

    def score(self, corpus_a: Corpus, corpus_b: Corpus) -> ComponentScore:
        self.seen = (len(corpus_a.messages), len(corpus_b.messages))
        return ComponentScore(
            name="stub",
            version="0",
            raw_score=self.value,
            score_semantics="uncalibrated_similarity",
            n_windows=1,
        )


COVERAGE_SRC = "artifacts/analyses/synthetic-coverage"


def _rates(n_authors: int, false_rate: float, same: bool) -> dict[str, object]:
    """Synthetic decision rates for one validation class (100 pairs)."""

    def r(v: float) -> dict[str, object]:
        k = round(100 * v)
        return {
            "value": k / 100,
            "ci_lower": 0.0,
            "ci_upper": k / 100 + 0.03,
            "numerator": k,
            "denominator": 100,
        }

    right, wrong = 0.7, false_rate
    return {
        "n_authors": n_authors,
        "n_pairs": 100,
        "supports": r(right if same else wrong),
        "inconclusive": r(1 - right - wrong),
        "inconsistent": r(wrong if same else right),
    }


def validated_cell(axis: str, cell: str) -> dict[str, object]:
    return {
        "axis": axis,
        "cell": cell,
        "writing_register": "forum",
        "source_analysis": COVERAGE_SRC,
        "status": "validated",
        "same_author": _rates(60, 0.02, True),
        "different_author": _rates(60, 0.02, False),
    }


def coverage() -> tuple[dict[str, object], dict[str, object]]:
    """Synthetic I1/T03 coverage (route `mismatch` cells, bundle `conditions`) under which every
    condition of an English, forum, dated-or-not case is validated, except that undated cases
    withhold INCONSISTENT (time gap unknown)."""
    gaps = [
        (7.0, "under 7 days"),
        (30.0, "7 to 30 days"),
        (182.0, "1 to 6 months"),
        (547.0, "6 to 18 months"),
        (None, "more than 18 months"),
    ]
    mismatch: dict[str, object] = {
        "register": validated_cell("register", "this kind of writing"),
        "time_gap": [{"max_days": d, "cell": validated_cell("time_gap", w)} for d, w in gaps],
        "short_questioned": validated_cell("short_questioned", "5 to 9 questioned messages"),
    }
    conditions: dict[str, object] = {
        "source_analysis": COVERAGE_SRC,
        "language_cell": {
            "axis": "language",
            "cell": "writing not in English",
            "writing_register": "any",
            "source_analysis": COVERAGE_SRC,
            "status": "no_data",
        },
        "long_gap_days": 547.0,
        "long_gap_evidence": [
            {
                "register": "forum",
                "n_authors": 60,
                "value": 0.02,
                "ci_lower": 0.0,
                "ci_upper": 0.05,
                "numerator": 2,
                "denominator": 100,
            }
        ],
    }
    return mismatch, conditions


def _bundle(covered: bool = True) -> dict[str, object]:
    """A synthetic profile. covered=False is a profile built before coverage was recorded."""
    b = _legacy_bundle()
    if covered:
        mismatch, conditions = coverage()
        b["policies"]["forum"]["mismatch"] = mismatch  # type: ignore[index]
        b["conditions"] = conditions
        b["policies"]["forum"]["case_validation"] = [size_table()]  # type: ignore[index]
    return b


def size_table(k: int = 10, q: int = 10) -> dict[str, object]:
    """A synthetic schema-1.2 case-validation table for one size condition."""
    same, diff = _rates(60, 0.02, True), _rates(60, 0.02, False)
    extra = {"misleading_lr": same["inconsistent"]}
    return {
        "writing_register": "forum",
        "calibration_population": "synthetic forum population",
        "validated_run": "synthetic-val-run",
        "condition_known_messages": k,
        "condition_questioned_messages": q,
        "same_author": same | extra,
        "different_author": diff | {"misleading_lr": diff["supports"]},
        "cllr": 0.5,
        "cllr_min": 0.4,
        "cllr_cal": 0.1,
    }


def _legacy_bundle() -> dict[str, object]:
    reg = RegisterGate().fit(
        _windows(_forum, 30) + _windows(_irc, 30), ["forum"] * 30 + ["irc"] * 30
    )
    ai = RegisterGate().fit(_windows(_forum, 30) + _windows(_ai, 30), ["human"] * 30 + ["ai"] * 30)
    policy = DecisionPolicy(1.0, -1.0, 5, 1, 0.05, 0.05, "synthetic forum population")
    return {
        "policies": {
            "forum": {
                "fitted": _Fitted(policy),
                "size_range": {"known": [10, 25], "questioned": [1, 25]},
            }
        },
        "register_gate": reg,
        "register_gate_threshold": 0.5,
        "ai_gate": ai,
        "ai_gate_thresholds": {"forum": {"5": 0.5, "10": 0.5}, "irc": {"5": 0.5, "10": 0.5}},
    }


def _side(texts: list[str], slot: str) -> tuple[Corpus, QualityReport]:
    msgs = tuple(
        Message(message_id=f"{slot}{i}", author_id=slot, platform="upload", text=t)
        for i, t in enumerate(texts)
    )
    q = QualityReport(
        eligible_messages=len(msgs), total_tokens=10 * len(msgs), n_windows=1, sufficient=True
    )
    return Corpus(corpus_id=slot, author_slot=slot, messages=msgs, source_dataset="test"), q


def _run(known: list[str], questioned: list[str], value: float = 0.9) -> tuple[object, _StubScorer]:
    scorer = _StubScorer(value)
    pipe = Pipeline(_bundle(), scorer, "test-profile")
    a, qa = _side(known, "A")
    b, qb = _side(questioned, "B")
    return pipe(a, qa, b, qb), scorer


def test_supports_with_lr_and_population() -> None:
    rep, _ = _run([_forum(i) for i in range(20)], [_forum(i + 100) for i in range(8)])
    assert rep.decision == "SUPPORTS"  # type: ignore[attr-defined]
    assert rep.log10_likelihood_ratio == 4.0  # type: ignore[attr-defined]
    assert rep.calibration_population == "synthetic forum population"  # type: ignore[attr-defined]


def test_gates_and_ranges_force_inconclusive() -> None:
    rep, _ = _run([_forum(i) for i in range(20)], [_irc(i) for i in range(8)])
    assert rep.abstention_reason == "register_mismatch"  # type: ignore[attr-defined]
    rep, _ = _run([_irc(i) for i in range(20)], [_irc(i + 50) for i in range(8)])
    assert rep.abstention_reason == "no_calibration_population"  # type: ignore[attr-defined]
    rep, _ = _run([_forum(i) for i in range(20)], [_ai(i) for i in range(8)])
    assert rep.abstention_reason in ("possible_ai_assisted_text", "register_mismatch")  # type: ignore[attr-defined]
    rep, _ = _run([_forum(i) for i in range(4)], [_forum(i + 100) for i in range(8)])
    assert rep.abstention_reason == "insufficient_known_text"  # type: ignore[attr-defined]
    rep, _ = _run([_forum(i) for i in range(20)], [_forum(i + 100) for i in range(3)])
    assert rep.abstention_reason == "insufficient_questioned_text"  # type: ignore[attr-defined]


def test_oversized_sides_are_subsampled_not_extrapolated() -> None:
    rep, scorer = _run([_forum(i) for i in range(80)], [_forum(i + 500) for i in range(40)])
    assert scorer.seen == (25, 25)
    assert any("Subsampled" in x for x in rep.limitations)  # type: ignore[attr-defined]


def test_declared_genre_chooses_calibration_and_disagreement_is_reported() -> None:
    pipe = Pipeline(_bundle(), _StubScorer(0.9), "test-profile")
    # forum text declared as forum: used, agreement noted
    a, qa = _side([_forum(i) for i in range(20)], "A")
    b, qb = _side([_forum(i + 100) for i in range(8)], "B")
    rep = pipe(a, qa, b, qb, declared_register="forum")
    assert rep.decision == "SUPPORTS"
    assert any("agrees with the automatic check" in x for x in rep.limitations)
    # irc text declared as forum: the declared calibration is used and the disagreement flagged
    a, qa = _side([_irc(i) for i in range(20)], "A")
    b, qb = _side([_irc(i + 50) for i in range(8)], "B")
    # (T03: both sides agree on irc, so the declaration is challenged; it needs confirming)
    rep = pipe(a, qa, b, qb, declared_register="forum", genre_confirmed=True)
    assert rep.calibration_population == "synthetic forum population"
    assert any("GENRE CHECK DISAGREES" in x for x in rep.limitations)
    # a declared genre without a calibration population abstains
    rep = pipe(a, qa, b, qb, declared_register="essay")
    assert rep.abstention_reason == "no_calibration_population"


def test_size_band_used_only_with_enough_text_on_both_sides() -> None:
    bundle = _bundle()
    band_policy = DecisionPolicy(1.0, -1.0, 5, 1, 0.05, 0.05, "synthetic band population")
    bundle["policies"]["forum"]["bands"] = [  # type: ignore[index]
        {
            "fitted": _Fitted(band_policy),
            "min_known": 100,
            "min_questioned": 10,
            "size_range": {"known": [100, 100], "questioned": [5, 100]},
            "case_validation": [],
        }
    ]

    def run(n_known: int, n_q: int) -> tuple[object, _StubScorer]:
        scorer = _StubScorer(0.9)
        a, qa = _side([_forum(i) for i in range(n_known)], "A")
        b, qb = _side([_forum(i + 1000) for i in range(n_q)], "B")
        return Pipeline(bundle, scorer, "test-profile")(a, qa, b, qb), scorer

    rep, scorer = run(150, 12)
    assert rep.calibration_population == "synthetic band population"  # type: ignore[attr-defined]
    assert scorer.seen == (100, 12)
    rep, scorer = run(150, 8)  # too few questioned: default route, known cut to 25
    assert rep.calibration_population == "synthetic forum population"  # type: ignore[attr-defined]
    assert scorer.seen == (25, 8)
    rep, scorer = run(60, 20)  # too few known for the band
    assert rep.calibration_population == "synthetic forum population"  # type: ignore[attr-defined]
    assert scorer.seen == (25, 20)


def test_profile_with_malformed_ai_thresholds_is_refused_at_load() -> None:
    import pytest

    bundle = _bundle()
    bundle["ai_gate_thresholds"] = {"forum": 0.5}  # old flat format
    with pytest.raises(ValueError, match="AI-gate thresholds"):
        Pipeline(bundle, _StubScorer(0.9), "test-profile")


def test_build_profile_checks_ai_threshold_shape() -> None:
    import importlib.util
    from pathlib import Path

    import pytest

    path = Path(__file__).resolve().parents[2] / "scripts" / "build_profile.py"
    spec = importlib.util.spec_from_file_location("build_profile", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.check_ai_thresholds({"forum": {"5": 0.6, "10": 0.6}})
    with pytest.raises(SystemExit):
        mod.check_ai_thresholds({"forum": 0.6})


def test_rules_are_read_from_the_bundle() -> None:
    bundle = _bundle()
    band_policy = DecisionPolicy(0.5, -1.0, 5, 1, 0.05, 0.05, "synthetic forum 100-known")
    bundle["policies"]["forum"]["bands"] = [  # type: ignore[index]
        {
            "min_known": 100,
            "min_questioned": 10,
            "size_range": {"known": [100, 100], "questioned": [5, 100]},
            "fitted": _Fitted(band_policy),
        }
    ]
    rules = Pipeline(bundle, _StubScorer(0.5), "test-profile").rules()
    assert rules == {
        "forum": {
            "calibration_population": "synthetic forum population",
            "min_known": 10,
            "min_questioned": 5,
            "max_known_used": 25,
            "max_questioned_used": 25,
            "bands": [
                {
                    "min_known": 100,
                    "min_questioned": 10,
                    "max_known_used": 100,
                    "max_questioned_used": 100,
                    "calibration_population": "synthetic forum 100-known",
                }
            ],
        }
    }


def _variant_bundle(min_questioned: int = 5) -> dict[str, object]:
    """A declared-only variant of forum (as W6's email_technical is of email)."""
    bundle = _bundle()
    tech = DecisionPolicy(1.0, -1.0, min_questioned, 1, 0.05, 0.05, "synthetic technical forum")
    bundle["policies"]["forum_technical"] = {  # type: ignore[index]
        "fitted": _Fitted(tech),
        "size_range": {"known": [10, 25], "questioned": [5, 25]},
        "bands": [],
        "mismatch": coverage()[0],
        "case_validation": [size_table()],
        "variant_of": "forum",
        "labels": ["Possible pretraining overlap: synthetic label."],
    }
    return bundle


def _forum_case(n_q: int = 8) -> tuple[Corpus, QualityReport, Corpus, QualityReport]:
    a, qa = _side([_forum(i) for i in range(20)], "A")
    b, qb = _side([_forum(i + 100) for i in range(n_q)], "B")
    return a, qa, b, qb


def test_declared_variant_routes_to_its_calibration_with_labels() -> None:
    # a variant without its own AI-gate thresholds loads (it uses its parent's)
    pipe = Pipeline(_variant_bundle(), _StubScorer(0.9), "test-profile")
    rep = pipe(*_forum_case(), declared_register="forum_technical")
    assert rep.decision == "SUPPORTS"
    assert rep.calibration_population == "synthetic technical forum"
    assert "Possible pretraining overlap: synthetic label." in rep.limitations
    assert any("is a kind of 'forum'" in x for x in rep.limitations)
    assert not any("GENRE CHECK DISAGREES" in x for x in rep.limitations)
    assert any("AI-text gate (forum_technical, forum thresholds)" in x for x in rep.limitations)


def test_variant_is_never_chosen_automatically_and_default_route_is_unchanged() -> None:
    plain = Pipeline(_bundle(), _StubScorer(0.9), "test-profile")
    with_variant = Pipeline(_variant_bundle(), _StubScorer(0.9), "test-profile")
    for declared in (None, "forum"):
        a = plain(*_forum_case(), declared_register=declared)
        b = with_variant(*_forum_case(), declared_register=declared)
        assert b.calibration_population == "synthetic forum population"
        assert a.model_dump() == b.model_dump()


def test_variant_on_a_profile_without_it_abstains() -> None:
    pipe = Pipeline(_bundle(), _StubScorer(0.9), "test-profile")
    rep = pipe(*_forum_case(), declared_register="forum_technical")
    assert rep.abstention_reason == "no_calibration_population"


def test_variant_min_questioned_setting_abstains_below_it() -> None:
    pipe = Pipeline(_variant_bundle(min_questioned=10), _StubScorer(0.9), "test-profile")
    rep = pipe(*_forum_case(8), declared_register="forum_technical")
    assert rep.abstention_reason == "insufficient_questioned_text"
    assert "Possible pretraining overlap: synthetic label." in rep.limitations
    rep = pipe(*_forum_case(12), declared_register="forum_technical")
    assert rep.decision == "SUPPORTS"
    rep = pipe(*_forum_case(8), declared_register="forum")  # the parent route is unaffected
    assert rep.decision == "SUPPORTS"


def _build_profile_module() -> object:
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[2] / "scripts" / "build_profile.py"
    spec = importlib.util.spec_from_file_location("build_profile", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_build_profile_refit_must_reproduce_both_thresholds(tmp_path: object) -> None:
    import json
    from pathlib import Path
    from types import SimpleNamespace

    import pandas as pd
    import pytest

    mod: object = _build_profile_module()
    root = Path(str(tmp_path))
    (root / "ref").mkdir()
    (root / "ref" / "fusion.json").write_text(
        json.dumps(
            {
                "thresholds": {"support_log10_lr": 0.862, "inconsistent_log10_lr": -0.819},
                "calibration": {"n_cal_authors": 3},
            }
        )
    )
    mod.RUNS = root  # type: ignore[attr-defined]

    def fp(sup: float, inc: float) -> SimpleNamespace:
        return SimpleNamespace(
            policy=SimpleNamespace(support_log10_lr=sup, inconsistent_log10_lr=inc),
            cal_half=pd.DataFrame({"author_a": ["a", "b"], "author_b": ["b", "c"]}),
        )

    mod._check_reference("x", fp(0.862, -0.819), "ref")  # type: ignore[attr-defined]
    with pytest.raises(SystemExit):
        mod._check_reference("x", fp(0.862, -0.818), "ref")  # type: ignore[attr-defined]
    with pytest.raises(SystemExit):
        mod._check_reference("x", fp(0.861, -0.819), "ref")  # type: ignore[attr-defined]
    pop = mod._variant_population("x", {"population": "P", "reference": "ref"})  # type: ignore[attr-defined]
    assert pop == "P, 3 authors"
    mod._check_variant_authors("x", fp(0.862, -0.819), pop)  # type: ignore[attr-defined]
    with pytest.raises(SystemExit):
        mod._check_variant_authors("x", fp(0.862, -0.819), "P, 4 authors")  # type: ignore[attr-defined]


def test_compare_profiles_flags_a_changed_deployed_register() -> None:
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[2] / "scripts" / "compare_profiles.py"
    spec = importlib.util.spec_from_file_location("compare_profiles", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    deployed = {"policies": {"forum": {"t": 1.0}}, "ai_gate_thresholds": {"forum": 1}}
    candidate = {
        "policies": {"forum": {"t": 1.0}, "forum_technical": {"t": 2.0}},
        "ai_gate_thresholds": {"forum": 1},
    }
    res = mod.compare(deployed, candidate)
    assert res["identical"] and res["candidate_only_registers"] == ["forum_technical"]
    candidate["policies"]["forum"] = {"t": 1.5}  # type: ignore[index]
    assert not mod.compare(deployed, candidate)["identical"]
