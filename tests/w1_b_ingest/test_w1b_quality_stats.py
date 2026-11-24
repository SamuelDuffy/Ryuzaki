"""assess_quality fills the optional QualityReport corpus statistics (2026-11-23)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from textstyle_core.ingest import PARSER_VERSION
from textstyle_core.quality import assess_quality
from textstyle_core.schemas import Message
from textstyle_core.windows import TOKENIZER_NAME

T0 = datetime(2026, 1, 1, tzinfo=UTC)


def _m(i: int, text: str, conv: str) -> Message:
    return Message(
        message_id=f"m{i}",
        author_id="a",
        conversation_id=conv,
        platform="synthetic",
        timestamp_utc=T0 + timedelta(minutes=10 * i),
        text=text,
    )


def test_assess_quality_fills_optional_stats() -> None:
    msgs = [_m(0, "the cat sat", "c1"), _m(1, "the dog ran", "c1"), _m(2, "cat cat", "c2")]
    q = assess_quality(msgs, n_windows=1, excluded_reason_counts={"bot": 2, "quote": 1})
    assert q.n_total_messages == 3 + 3
    assert q.unique_words == 5  # the, cat, sat, dog, ran
    assert q.n_conversations == 2
    assert q.time_span_seconds == 20 * 60


def test_assess_quality_empty_corpus() -> None:
    q = assess_quality([], n_windows=0)
    assert q.n_total_messages == 0 and q.unique_words == 0 and not q.sufficient


def test_parser_version_includes_tokenizer() -> None:
    assert PARSER_VERSION.startswith("textstyle-core-ingest-") and TOKENIZER_NAME in PARSER_VERSION
