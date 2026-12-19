"""Phase 03 reuse core: versioned views, span projection, verification and the oracles.

Rows of the roadmap's synthetic input table, Unicode edge cases (Straße/STRASSE, emoji,
surrogate pairs, decomposed accents, whitespace runs), the exhaustive-verifier and
brute-force exact oracles on a generated corpus, and the calibration/held-out split. Every
string here is synthetic.
"""

from __future__ import annotations

import json
import random
import unicodedata
from dataclasses import asdict, replace
from pathlib import Path

import pytest
from textstyle_core.reuse import ReuseParams, find_reuse, text_view, utf16_offset
from textstyle_core.reuse.align import full_window, levenshtein, local_align
from textstyle_core.reuse.text import normalize_token
from textstyle_eval import reuse_bench as rb

ROOT = Path(__file__).resolve().parents[2]
DISPATCH = (
    "pilot boat leaves berth three at dawn while tug marlow waits near the outer channel buoy"
)


def _filler(n: int, tag: str) -> str:
    return " ".join(f"{tag}{i}word" for i in range(n))


def _utf16(text: str, cp: int) -> int:
    return len(text[:cp].encode("utf-16-le")) // 2


def _pair_hits(texts: list[str], **kw: object) -> list[tuple[int, int, str, int]]:
    f = find_reuse(texts, replace(ReuseParams(), **kw) if kw else None)  # type: ignore[arg-type]
    return [(h.a, h.b, h.match_class, h.edits) for h in f.hits]


# -- views ----------------------------------------------------------------------------------------


def test_normalized_view_keeps_punctuation_digits_urls_diacritics_and_emoji() -> None:
    v = text_view("Berth 3:  see https://Example.org/A?b=1 \t Café 🚢Straße!")
    assert v.tokens == ("berth", "3:", "see", "https://example.org/a?b=1", "café", "🚢strasse!")
    assert v.normalized == "berth 3: see https://example.org/a?b=1 café 🚢strasse!"
    for x in range(len(v.tokens)):
        s, e = v.display_interval(x, x + 1)
        assert normalize_token(v.display[s:e]) == v.tokens[x]


def test_straße_and_strasse_share_a_normalized_token() -> None:
    assert normalize_token("Straße") == normalize_token("STRASSE") == "strasse"
    assert normalize_token(unicodedata.normalize("NFD", "Café")) == "café"


def test_span_projection_reproduces_the_displayed_substring() -> None:
    text = "👩🏽‍✈️ crew:  Pilot\tboat LEAVES 🚢Straße  now"
    v = text_view(text)
    s, e = v.display_interval(1, 5)
    assert text[s:e] == "crew:  Pilot\tboat LEAVES"
    s, e = v.display_interval(5, 6)
    assert text[s:e] == "🚢Straße"
    assert v.normalized_interval(5, 6) == (
        v.normalized.index("🚢strasse"),
        v.normalized.index("🚢strasse") + len("🚢strasse"),
    )


def test_utf16_offsets_count_surrogate_pairs() -> None:
    text = "a👩🏽‍✈️b🚢c"
    for cp in range(len(text) + 1):
        assert utf16_offset(text, cp) == _utf16(text, cp)
    assert utf16_offset(text, len(text)) > len(text)
    with pytest.raises(ValueError):
        utf16_offset(text, len(text) + 1)


# -- alignment ------------------------------------------------------------------------------------


def test_bounded_levenshtein_matches_the_unbounded_distance() -> None:
    rng = random.Random(3)
    for _ in range(300):
        a = [rng.choice("abcd") for _ in range(rng.randint(0, 14))]
        b = [rng.choice("abcd") for _ in range(rng.randint(0, 14))]
        d = levenshtein(a, b)
        for bound in range(16):
            got = levenshtein(a, b, bound=bound)
            assert got == (d if d <= bound else bound + 1)


def test_banded_alignment_equals_the_full_window_when_the_band_covers_it() -> None:
    a = DISPATCH.split()
    b = (_filler(5, "x") + " " + DISPATCH.replace("three", "four")).split()
    full, s_full = local_align(a, b, full_window(len(a), len(b)), 1)
    w = full_window(len(a), len(b))
    banded, s_band = local_align(a, b, replace(w, d_lo=0, d_hi=10), 1)
    assert s_full == s_band == 14
    assert full == banded


# -- roadmap table rows ---------------------------------------------------------------------------


def test_identical_dispatch_in_two_messages_is_one_exact_whole_message_pair() -> None:
    f = find_reuse([DISPATCH, "unrelated words about the weather today and nothing else", DISPATCH])
    assert [(h.a, h.b, h.match_class, h.extent) for h in f.hits] == [
        (0, 2, "exact", "whole_message")
    ]
    h = f.hits[0]
    assert f.views[0].display_substring(h.a_start, h.a_end) == DISPATCH
    assert f.views[2].display_substring(h.b_start, h.b_end) == DISPATCH


def test_case_space_and_straße_changes_give_a_normalized_match() -> None:
    a = "Pilot boat leaves berth three at dawn while tug Marlow waits near the outer 🚢Straße b"
    b = "PILOT  boat leaves berth three\tat dawn while tug marlow waits near the outer 🚢STRASSE b"
    f = find_reuse([a, b])
    assert [(h.match_class, h.edits) for h in f.hits] == [("normalized", 0)]
    h = f.hits[0]
    assert f.views[0].display_substring(h.a_start, h.a_end) == a
    assert f.views[1].display_substring(h.b_start, h.b_end) == b


def test_near_copy_with_one_replacement_and_two_insertions_inside_long_messages() -> None:
    copy = (
        "pilot boat leaves berth four at dawn while the tug marlow waits now near the outer "
        "channel buoy"
    )
    a = _filler(40, "p") + " " + DISPATCH + " " + _filler(30, "q")
    b = _filler(25, "r") + " " + copy + " " + _filler(35, "s")
    f = find_reuse([a, b])
    assert [(h.match_class, h.edits) for h in f.hits] == [("near_copy", 3)]
    h = f.hits[0]
    assert f.views[0].display_substring(h.a_start, h.a_end) == DISPATCH
    assert f.views[1].display_substring(h.b_start, h.b_end) == copy


def test_same_topic_reports_and_a_short_greeting_give_no_result() -> None:
    greeting = "morning all hope everyone is well"
    texts = [
        f"{greeting} tug marlow at berth three, channel buoy lit, pilot boat waiting",
        f"{greeting} pilot boat waiting near berth three while the channel buoy is lit",
        greeting,
        greeting,
    ]
    f = find_reuse(texts)
    assert f.hits == () and f.groups == ()
    assert f.work.n_below_floor == 2  # the bare greetings are filtered, not missed


def test_disclaimer_in_200_messages_is_a_visible_capped_template() -> None:
    disclaimer = "this message and any attachment is confidential and intended for the addressee"
    rng = random.Random(5)
    texts = [
        " ".join(f"w{rng.randrange(10_000)}" for _ in range(rng.randint(3, 20))) + " " + disclaimer
        for _ in range(200)
    ]
    capped = find_reuse(texts)
    assert capped.work.partial_reasons == ("high_frequency_postings_skipped",)
    templ = [g for g in capped.groups if g.template]
    assert len(templ) == 1
    g = templ[0]
    assert (g.template_basis, g.pairs_enumerated, g.n_tokens) == (
        "high_frequency_shingles",
        False,
        12,
    )
    assert sorted(o.doc for o in g.occurrences) == list(range(200))
    assert all(
        capped.views[o.doc].display_substring(o.start, o.end) == disclaimer for o in g.occurrences
    )
    # Uncapped small-scope search verifies every pair.
    uncapped = find_reuse(texts[:40], replace(ReuseParams(), posting_cap=1000))
    assert not uncapped.work.partial_reasons
    assert len({(h.a, h.b) for h in uncapped.hits}) == 40 * 39 // 2
    assert any(g.template and g.template_basis == "repeated_passage" for g in uncapped.groups)


def test_anchor_limits_results_to_that_message() -> None:
    texts = [DISPATCH, DISPATCH, DISPATCH + " extra words here", "unrelated text " * 5]
    f = find_reuse(texts, anchor=2)
    assert {(h.a, h.b) for h in f.hits} == {(0, 2), (1, 2)}
    assert find_reuse(texts, anchor=99).hits == ()


def test_near_copy_flag_keeps_exact_runs_only() -> None:
    copy = DISPATCH.replace("dawn", "dusk")
    assert _pair_hits([DISPATCH, copy]) == [(0, 1, "near_copy", 1)]
    # Without near copies the longest exact run (10 tokens after "dawn") still qualifies.
    assert _pair_hits([DISPATCH, copy], near_copy=False) == [(0, 1, "exact", 0)]


def test_results_are_deterministic_and_text_free() -> None:
    fx = rb.make_fixture("test", 7, n_families=9, n_controls=8)
    a, b = find_reuse(fx.texts), find_reuse(fx.texts)
    assert a.hits == b.hits and a.groups == b.groups
    dumped = json.dumps([asdict(h) for h in a.hits] + [asdict(g) for g in a.groups])
    assert not any(t in dumped for t in fx.texts if len(t) > 12)


def test_invalid_parameters_are_refused() -> None:
    with pytest.raises(ValueError):
        ReuseParams(min_index_tokens=3)
    with pytest.raises(ValueError):
        ReuseParams(near_max_edit_ratio=1.0)
    with pytest.raises(ValueError):
        ReuseParams(posting_cap=1)


# -- oracles on a generated corpus ----------------------------------------------------------------


def test_exact_and_normalized_retrieval_equals_the_brute_force_oracle() -> None:
    p = ReuseParams()
    for seed in (11, 12):
        fx = rb.make_fixture("test", seed, n_families=12, n_controls=12)
        f = find_reuse(fx.texts, p)
        assert rb.retrieved_exact_pairs(f, p) == rb.exact_oracle(fx.texts, p)


def test_seeded_search_finds_every_in_envelope_pair_the_exhaustive_verifier_finds() -> None:
    p = ReuseParams()
    fx = rb.make_fixture("test", 13, n_families=12, n_controls=10)
    ev = rb.evaluate_fixture(fx, p)
    assert ev.candidate_oracle is not None
    env = {(t.a, t.b) for t in ev.truth if t.in_envelope}
    assert env & ev.candidate_oracle <= ev.found


def test_truth_spans_are_display_offsets_before_normalization() -> None:
    fx = rb.make_fixture("test", 14, n_families=9, n_controls=4)
    for o in fx.occurrences:
        span = fx.texts[o.msg][o.start : o.end]
        assert span == span.strip() and span
    unicode_fams = {f for f, i in fx.families.items() if i.kind == "unicode"}
    variants = [
        fx.texts[o.msg][o.start : o.end] for o in fx.occurrences if o.family in unicode_fams
    ]
    assert any("ß" in v for v in variants) and any("SS" in v for v in variants)


def test_calibration_and_heldout_share_no_seed_or_family() -> None:
    assert not set(rb.CALIBRATION_SEEDS) & set(rb.HELDOUT_SEEDS)
    cal = [rb.make_fixture("calibration", s) for s in rb.CALIBRATION_SEEDS[:2]]
    held = [rb.make_fixture("heldout", s) for s in rb.HELDOUT_SEEDS[:2]]
    cal_f = {f for fx in cal for f in fx.families}
    held_f = {f for fx in held for f in fx.families}
    assert cal_f and held_f and not cal_f & held_f

    def originals(fxs: list[rb.Fixture]) -> set[tuple[str, ...]]:
        return {
            text_view(fx.texts[o.msg][o.start : o.end]).tokens
            for fx in fxs
            for o in fx.occurrences
            if o.variant == "original"
        }

    assert not originals(cal) & originals(held)


def test_code_defaults_are_the_frozen_calibration_operating_point() -> None:
    frozen = sorted((ROOT / "artifacts" / "runs").glob("reuse_calibration-*/operating_point.json"))
    assert len(frozen) == 1, frozen
    assert ReuseParams(**json.loads(frozen[0].read_text())) == ReuseParams()
