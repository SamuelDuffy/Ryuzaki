"""RP04: the case-search grammar, its compilation and the glob matcher (pure, no case data)."""

from __future__ import annotations

import fnmatch
import random
import sqlite3
import time

import pytest
from textstyle_core.search import (
    QueryError,
    compile_glob,
    compile_sql,
    evaluate,
    parse_query,
    tokenize,
    utf16_offsets,
)
from textstyle_core.search.glob import GlobRefused

FIELDS = frozenset({"text", "note", "text_ocr"})


def test_tokenize_matches_unicode61() -> None:
    """The verifier's words are the index's words (unicode61, diacritics kept, case folded)."""
    db = sqlite3.connect(":memory:")
    db.execute(
        "CREATE VIRTUAL TABLE w USING fts5(b, content='', contentless_delete=1, "
        "tokenize='unicode61 remove_diacritics 0')"
    )
    db.execute("CREATE VIRTUAL TABLE v USING fts5vocab(w, 'row')")
    text = "Ça va? gate-c B-0233 naïve 🙂 x_y Ünï 12:30 o'clock"
    db.execute("INSERT INTO w (rowid, b) VALUES (1, ?)", (text,))
    vocab = sorted(r[0] for r in db.execute("SELECT term FROM v"))
    assert vocab == sorted({t.text for t in tokenize(text)})


def test_utf16_offsets() -> None:
    text = "a🙂b"
    u = utf16_offsets(text)
    assert u == [0, 1, 3, 4]


def test_terms_and_phrases_compile_to_quoted_parameters() -> None:
    for q in ['he said "x""y"', "NEAR(a b)", "a:b", 'x"', "^a {b} c+d"]:
        try:
            node = parse_query(q, FIELDS)
        except QueryError:
            continue
        sql, params = compile_sql(node)
        for word in ("NEAR", "said", "^", "{", "+"):
            assert word not in sql
        assert all(p.startswith('"') and p.endswith('"') for p in params if p not in FIELDS)


def test_compiled_queries_run_and_agree_with_the_verifier() -> None:
    db = sqlite3.connect(":memory:")
    db.execute(
        "CREATE VIRTUAL TABLE w USING fts5(b, content='', contentless_delete=1, "
        "tokenize='unicode61 remove_diacritics 0')"
    )
    db.execute(
        "CREATE VIRTUAL TABLE g USING fts5(b, content='', contentless_delete=1, tokenize='trigram')"
    )
    db.execute("CREATE TABLE docs (rowid INTEGER PRIMARY KEY, field TEXT)")
    rng = random.Random(7)
    vocab = ["alpha", "alder", "beta", "betony", "gamma", "delta", "deltoid", "omega"]
    texts = {i: " ".join(rng.choice(vocab) for _ in range(6)) for i in range(1, 60)}
    for i, t in texts.items():
        field = "note" if i % 3 == 0 else "text"
        db.execute("INSERT INTO docs VALUES (?, ?)", (i, field))
        db.execute("INSERT INTO w (rowid, b) VALUES (?, ?)", (i, t))
        db.execute("INSERT INTO g (rowid, b) VALUES (?, ?)", (i, t))
    for q in [
        "alpha",
        '"alpha beta"',
        "alpha AND NOT beta",
        "alpha OR gamma",
        "note:delta",
        "(alpha OR beta) gamma NOT omega",
        "~del*",
        "~?eta",
        "note:(~alp* OR omega) NOT gamma",
    ]:
        node = parse_query(q, FIELDS)
        sql, params = compile_sql(node)
        got = {r[0] for r in db.execute(sql, params)}
        fields = dict(db.execute("SELECT rowid, field FROM docs").fetchall())
        verified = {i for i in got if evaluate(node, fields[i], tokenize(texts[i])) is not None}
        truth = {i for i, t in texts.items() if evaluate(node, fields[i], tokenize(t)) is not None}
        assert verified == truth, q
        assert truth <= got, q  # the index never misses a match


@pytest.mark.parametrize("pattern", ["sker*", "s?err*", "*err?n", "ske*r*n", "?ker?"])
def test_glob_agrees_with_fnmatch(pattern: str) -> None:
    rng = random.Random(pattern)
    try:
        g = compile_glob(pattern)
    except GlobRefused:
        pytest.skip("refused")
    for _ in range(2000):
        word = "".join(rng.choice("abcdenrsk") for _ in range(rng.randint(0, 9)))
        assert g.matches(word) == fnmatch.fnmatchcase(word, pattern), word


def test_glob_is_linear_on_hostile_input() -> None:
    g = compile_glob("aaa*a*a*ab")
    word = "a" * 200_000 + "c"
    t = time.perf_counter()
    assert not g.matches(word)
    assert time.perf_counter() - t < 5


@pytest.mark.parametrize(
    ("raw", "reason"),
    [
        ("", "glob_empty"),
        ("*a*b*c*d*e", "glob_too_many_wildcards"),
        ("ab*", "glob_too_short"),
        ("a?c*d", "glob_too_short"),
        ("abc.*", "glob_invalid_character"),
        ("[abc]", "glob_invalid_character"),
        ("x" * 65, "glob_too_long"),
    ],
)
def test_glob_refusals(raw: str, reason: str) -> None:
    with pytest.raises(GlobRefused) as e:
        compile_glob(raw)
    assert e.value.reason == reason


def test_spans_are_the_positive_terms_only() -> None:
    node = parse_query("alpha AND NOT gamma OR beta", FIELDS)
    words = tokenize("alpha beta alpha")
    assert evaluate(node, "text", words) == [(0, 5), (6, 10), (11, 16)]
    assert evaluate(parse_query('"beta alpha"', FIELDS), "text", words) == [(6, 16)]
    assert evaluate(parse_query("note:alpha", FIELDS), "text", words) is None


def test_errors_carry_no_text() -> None:
    with pytest.raises(QueryError) as e:
        parse_query("secretword AND (", FIELDS)
    assert "secretword" not in str(e.value) and e.value.position == 16
