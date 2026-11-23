"""Contract tests for packages/core/textstyle_core/schemas. Synthetic values only."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import pytest
from pydantic import ValidationError
from textstyle_core.schemas import (
    ComparisonReport,
    ComponentScore,
    Corpus,
    Encoder,
    Message,
    MetricRecord,
    Pair,
    QualityReport,
    RunManifest,
    Scorer,
)


def msg(mid: str, author: str = "a1", split: Any = "val") -> Message:
    return Message(message_id=mid, author_id=author, platform="synthetic", text="x", split=split)


def corpus(slot: Any, *ids: str, split: Any = "val") -> Corpus:
    return Corpus(
        corpus_id=f"c{slot}",
        author_slot=slot,
        messages=tuple(msg(i, split=split) for i in ids),
        source_dataset="synthetic_fixture",
    )


def quality(sufficient: bool = True) -> QualityReport:
    return QualityReport(eligible_messages=0, total_tokens=0, n_windows=0, sufficient=sufficient)


def test_message_text_hidden_from_repr() -> None:
    m = Message(message_id="m1", author_id="a1", platform="p", text="secret-content")
    assert "secret-content" not in repr(m)


def test_corpus_rejects_duplicate_message_ids() -> None:
    with pytest.raises(ValidationError):
        corpus("A", "m1", "m1")


def test_pair_rejects_shared_message_ids() -> None:
    with pytest.raises(ValidationError, match="share message IDs"):
        Pair(
            pair_id="p",
            corpus_a=corpus("A", "m1"),
            corpus_b=corpus("B", "m1"),
            label=1,
            difficulty="positive_same_topic",
            split="val",
        )


def test_pair_rejects_cross_split_messages() -> None:
    with pytest.raises(ValidationError, match="different split"):
        Pair(
            pair_id="p",
            corpus_a=corpus("A", "m1"),
            corpus_b=corpus("B", "m2", split="test"),
            label=0,
            difficulty="same_topic",
            split="val",
        )


def test_pair_label_must_match_difficulty() -> None:
    with pytest.raises(ValidationError, match="difficulty"):
        Pair(
            pair_id="p",
            corpus_a=corpus("A", "m1"),
            corpus_b=corpus("B", "m2"),
            label=1,
            difficulty="random",
            split="val",
        )


def test_component_score_cannot_claim_calibration() -> None:
    with pytest.raises(ValidationError):
        ComponentScore(
            name="luar",
            version="r",
            raw_score=0.5,
            score_semantics="calibrated_probability",
            n_windows=3,
        )


def _report(**kw: Any) -> ComparisonReport:
    base: dict[str, Any] = dict(
        decision="SUPPORTS",
        components=[],
        quality_a=quality(),
        quality_b=quality(),
        model_versions={},
        limitations=[],
    )
    base.update(kw)
    return ComparisonReport(**base)


def test_calibrated_score_requires_population() -> None:
    with pytest.raises(ValidationError, match="calibration_population"):
        _report(calibrated_score=0.5)


def test_insufficient_input_must_be_inconclusive() -> None:
    with pytest.raises(ValidationError, match="INCONCLUSIVE"):
        _report(quality_b=quality(sufficient=False))
    ok = _report(
        decision="INCONCLUSIVE",
        abstention_reason="insufficient_text",
        quality_b=quality(sufficient=False),
    )
    assert ok.decision == "INCONCLUSIVE"


def test_inconclusive_requires_reason() -> None:
    with pytest.raises(ValidationError):
        _report(decision="INCONCLUSIVE")


def _metric(**kw: Any) -> MetricRecord:
    base: dict[str, Any] = dict(
        metric_id="m",
        human_title="M",
        direction="higher_is_better",
        statistical_unit="pair",
        slice="all",
        n_authors=0,
        n_pairs=0,
    )
    base.update(kw)
    return MetricRecord(**base)


def test_metric_status_value_consistency() -> None:
    assert _metric(value=None, result_status="unavailable").value is None
    with pytest.raises(ValidationError):
        _metric(value=0.0, result_status="insufficient")
    with pytest.raises(ValidationError):
        _metric(value=None, result_status="ok")
    with pytest.raises(ValidationError):
        _metric(value=float("nan"), result_status="ok")


def test_manifest_rejects_test_selected_thresholds() -> None:
    with pytest.raises(ValidationError, match="test split"):
        RunManifest(
            run_id="r",
            run_category="VALIDATE",
            thresholds_and_selection_split={"selection_split": "test"},
        )
    assert RunManifest(run_id="r", run_category="EXPLORE").git_sha is None


def test_protocols_are_structural() -> None:
    class FakeScorer:
        def score(self, corpus_a: Corpus, corpus_b: Corpus) -> ComponentScore:
            raise NotImplementedError

    class FakeEncoder:
        name = "fake"
        revision = "0"

        def encode(self, windows: Sequence[Any], messages: Any) -> Any:
            raise NotImplementedError

    assert isinstance(FakeScorer(), Scorer)
    assert isinstance(FakeEncoder(), Encoder)
