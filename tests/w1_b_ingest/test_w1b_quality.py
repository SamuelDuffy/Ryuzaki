"""W1-B: quality gate, shuffle invariance, speaker isolation, end-to-end preparation."""

from __future__ import annotations

import json
import random
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from textstyle_core.ingest import (
    PreparedCorpus,
    SpeakerSelectionError,
    View,
    below_message_floor,
    group_by_speaker,
    list_speakers,
    parse_json_chat,
    parse_txt_chat,
    prepare_corpus,
    select_speaker,
)
from textstyle_core.quality import (
    WARNING_TEXT,
    QualityConfig,
    assess_quality,
    corpus_stats,
    detect_language,
)
from textstyle_core.schemas import Message
from textstyle_core.windows import WindowConfig

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic_only"


def _msg(i: int, text: str, platform: str = "p", conv: str | None = "c1") -> Message:
    return Message(
        message_id=f"m{i}", author_id="a", platform=platform, conversation_id=conv, text=text
    )


def _varied(n: int) -> list[Message]:
    return [_msg(i, f"the message number {i} is about item {i * 7} and this one") for i in range(n)]


# --- thresholds are config ---------------------------------------------------------------


def test_sufficient_with_defaults_on_enough_text() -> None:
    report = assess_quality(_varied(40), n_windows=5)
    assert report.sufficient
    assert report.warnings == []
    assert report.eligible_messages == 40


def test_insufficient_input_flags_warnings() -> None:
    report = assess_quality(_varied(3), n_windows=0)
    assert not report.sufficient
    assert {"very_few_messages", "too_few_tokens", "too_few_windows"} <= set(report.warnings)


def test_thresholds_are_configurable() -> None:
    msgs = _varied(3)
    lenient = QualityConfig(min_messages=1, min_tokens=1, min_windows=0)
    assert assess_quality(msgs, n_windows=0, config=lenient).sufficient
    strict = QualityConfig(min_messages=1000)
    assert not assess_quality(_varied(40), n_windows=5, config=strict).sufficient


def test_blocking_warnings_configurable_and_validated() -> None:
    cfg = QualityConfig(blocking_warnings={"multiple_languages"})
    msgs = [_msg(0, "the cat and the dog"), _msg(1, "el perro y los gatos")]
    report = assess_quality(msgs, n_windows=0, config=cfg)
    assert "very_few_messages" in report.warnings
    assert "multiple_languages" in report.warnings
    assert not report.sufficient
    with pytest.raises(ValueError):
        QualityConfig(blocking_warnings={"not_a_warning"})


def test_every_warning_has_text() -> None:
    assert set(WARNING_TEXT) == {
        "very_few_messages",
        "too_few_tokens",
        "too_few_windows",
        "mostly_quotes",
        "different_platforms",
        "mostly_one_word_replies",
        "multiple_languages",
        "repetitive_text",
    }


# --- individual advisory warnings --------------------------------------------------------


def test_mostly_quotes_warning() -> None:
    report = assess_quality(
        _varied(4), n_windows=5, excluded_reason_counts={"quote": 3, "forward": 2}
    )
    assert "mostly_quotes" in report.warnings
    assert report.excluded_reason_counts == {"quote": 3, "forward": 2}


def test_different_platforms_warning() -> None:
    msgs = [*_varied(30), _msg(99, "and the other one is here", platform="q")]
    assert "different_platforms" in assess_quality(msgs, n_windows=5).warnings


def test_one_word_replies_warning() -> None:
    msgs = [_msg(i, w) for i, w in enumerate(["ok", "lol", "yes!", "😂", "sure", "the cat sat"])]
    assert "mostly_one_word_replies" in assess_quality(msgs, n_windows=5).warnings


def test_repetitive_warning() -> None:
    msgs = [_msg(i, "Good  MORNING all" if i % 2 else "good morning all") for i in range(10)]
    stats = corpus_stats(msgs)
    assert stats.n_duplicates == 9
    assert "repetitive_text" in assess_quality(msgs, n_windows=5).warnings


def test_language_detection_heuristic() -> None:
    assert detect_language("the concert started late") == "en"
    assert detect_language("el concierto fue increible") == "es"
    assert detect_language("le film était trop long") == "fr"
    assert detect_language("😂🔥") == "und"
    assert detect_language("привет как дела") == "und-cyrillic"


def test_mixed_language_fixture_warns() -> None:
    parsed = parse_txt_chat(
        (FIXTURES / "edge_cases" / "mixed_language.txt").read_bytes(), source_id="x"
    )
    sel = select_speaker(parsed, "Kavo Lenri", author_id="a", platform="p")
    report = assess_quality(sel.messages, n_windows=0)
    assert "multiple_languages" in report.warnings
    assert len([k for k in report.languages if k != "und"]) >= 2


# --- shuffle invariance of bag-of-messages features --------------------------------------


def _fixture_messages() -> list[Message]:
    out: list[Message] = []
    for path in sorted((FIXTURES / "chats").glob("*.json"))[:6]:
        parsed = parse_json_chat(path.read_bytes(), source_id=path.stem)
        for spk in list_speakers(parsed):
            out.extend(select_speaker(parsed, spk.name, author_id="a", platform="p").messages)
    return out


@settings(max_examples=30, deadline=None)
@given(seed=st.integers(min_value=0, max_value=2**32 - 1))
def test_bag_features_are_shuffle_invariant(seed: int) -> None:
    msgs = _fixture_messages()
    shuffled = msgs[:]
    random.Random(seed).shuffle(shuffled)
    assert corpus_stats(msgs) == corpus_stats(shuffled)
    excl = {"quote": 2, "media": 1}
    a = assess_quality(msgs, n_windows=3, excluded_reason_counts=excl, n_partial_quotes=1)
    b = assess_quality(shuffled, n_windows=3, excluded_reason_counts=excl, n_partial_quotes=1)
    assert a == b


# --- speaker isolation property ----------------------------------------------------------

_NAME = st.text(alphabet="abcdefghijKLMNOPQRS lI", min_size=1, max_size=12).filter(
    lambda s: s.strip() == s and s != ""
)
# A's text never contains the sentinel "Ж"; B's always does.
_TEXT_A = st.text(alphabet="abcdef ghij.,!?:;'😂", min_size=1, max_size=30)
_TEXT_B = _TEXT_A.map(lambda t: t + " Ж")


def _variant(name: str, how: int) -> str:
    if how == 0 and "l" in name:
        return name.replace("l", "I", 1)
    if how == 1 and " " in name:
        return name.replace(" ", "  ", 1)
    if how == 2:
        return name.upper() if name.upper() != name else name + "x"
    return name + " "


@settings(max_examples=150, deadline=None)
@given(
    name_a=_NAME,
    how=st.integers(min_value=0, max_value=3),
    turns=st.lists(st.tuples(st.booleans(), _TEXT_A, _TEXT_B), min_size=1, max_size=25),
    use_json=st.booleans(),
)
def test_speaker_b_text_never_in_a_corpus(
    name_a: str, how: int, turns: list[tuple[bool, str, str]], use_json: bool
) -> None:
    name_b = _variant(name_a, how)
    if name_b == name_a:
        name_b = name_a + "2"
    rows = [(name_a, ta) if is_a else (name_b, tb) for is_a, ta, tb in turns]
    if use_json:
        payload = json.dumps([{"speaker": s, "content": t} for s, t in rows])
        parsed = parse_json_chat(payload, source_id="h")
    else:
        lines = [f"[2026-01-01 10:00:{i % 60:02d}] {s}: {t}" for i, (s, t) in enumerate(rows)]
        parsed = parse_txt_chat("\n".join(lines), source_id="h")

    names = {s.name for s in list_speakers(parsed)}
    assert names == {s for s, _ in rows}  # near-identical names are never merged
    if name_a not in names:
        return
    sel = select_speaker(parsed, name_a, author_id="A", platform="p")
    assert all("Ж" not in m.text for m in sel.messages)
    n_a = sum(1 for s, _ in rows if s == name_a)
    assert len(sel.messages) + sum(sel.excluded_reason_counts.values()) == n_a


# --- end-to-end ---------------------------------------------------------------------------


def test_prepare_corpus_style_and_masked_share_windows() -> None:
    lines = [
        f"[2026-01-01 10:00:{i:02d}] Kavo Lenri: msg {i} mail me at k{i}@example.org pls"
        for i in range(30)
    ]
    lines.append("[2026-01-01 11:00:00] Sami Tirpa: hey Kavo Lenri")
    parsed = parse_txt_chat("\n".join(lines), source_id="e2e")

    def run(view: View) -> PreparedCorpus:
        return prepare_corpus(
            parsed,
            "Kavo Lenri",
            corpus_id="cA",
            author_slot="A",
            author_id="anon1",
            platform="synthetic",
            view=view,
            window_config=WindowConfig(target_tokens=40),
        )

    style, masked = run("style"), run("masked")
    assert style.windowing.windows == masked.windowing.windows
    assert style.quality == masked.quality
    assert [m.message_id for m in style.corpus.messages] == [
        m.message_id for m in masked.corpus.messages
    ]
    assert all("@example.org" in m.text for m in style.corpus.messages)
    assert all("@" not in m.text for m in masked.corpus.messages)
    assert masked.mask_replacements == {"<EMAIL>": 30}
    assert style.mask_replacements == {}
    assert style.quality.n_windows == len(style.windowing.windows) > 0
    assert style.corpus.author_slot == "A"
    assert all(m.author_id == "anon1" for m in style.corpus.messages)


# --- T09: grouped selection and the message floor --------------------------------------------


def _interleaved_chat() -> str:
    lines = []
    for k in range(90):
        name = ("Ana Synth", "Bo Synth", "Bo  Synth")[k % 3]
        text = "> quoted line" if k % 7 == 0 else f"plain words number {k} here"
        lines.append(f"[2026-01-01 10:{k // 60:02d}:{k % 60:02d}] {name}: {text}")
    return "\n".join(lines) + "\n"


def test_group_by_speaker_is_one_ordered_partition() -> None:
    parsed = parse_txt_chat(_interleaved_chat(), source_id="g")
    groups = group_by_speaker(parsed)
    assert list(groups) == [s.name for s in list_speakers(parsed)]
    assert sum(len(v) for v in groups.values()) == len(parsed.messages)
    for name, msgs in groups.items():
        assert all(m.speaker == name for m in msgs)
        assert [m.index for m in msgs] == sorted(m.index for m in msgs)


@pytest.mark.parametrize("speakers", ["Ana Synth", "Bo  Synth", ["Ana Synth", "Bo Synth"]])
def test_grouped_selection_matches_full_scan(speakers: str | list[str]) -> None:
    parsed = parse_txt_chat(_interleaved_chat(), source_id="g")
    groups = group_by_speaker(parsed)
    grouped = select_speaker(parsed, speakers, author_id="a", platform="p", groups=groups)
    assert grouped == select_speaker(parsed, speakers, author_id="a", platform="p")
    with_groups = prepare_corpus(
        parsed, speakers, corpus_id="c", author_slot="A", author_id="a", platform="p", groups=groups
    )
    full_scan = prepare_corpus(
        parsed, speakers, corpus_id="c", author_slot="A", author_id="a", platform="p"
    )
    assert with_groups == full_scan


def test_grouped_selection_rejects_absent_speaker() -> None:
    parsed = parse_txt_chat(_interleaved_chat(), source_id="g")
    with pytest.raises(SpeakerSelectionError):
        select_speaker(
            parsed, "Nobody", author_id="a", platform="p", groups=group_by_speaker(parsed)
        )


@pytest.mark.parametrize("n", [0, 1, 19, 20, 21, 40])
def test_message_floor_agrees_with_the_gate(n: int) -> None:
    msgs = _varied(n)
    for cfg in (QualityConfig(), QualityConfig(blocking_warnings=frozenset({"too_few_tokens"}))):
        report = assess_quality(msgs, n_windows=5, config=cfg)
        if below_message_floor(n, cfg):
            assert not report.sufficient
        assert below_message_floor(n, cfg) == (
            n < cfg.min_messages and "very_few_messages" in cfg.blocking_warnings
        )
