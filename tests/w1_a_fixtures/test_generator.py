"""W1-A: the synthetic fixture generator is deterministic and matches committed files."""

from __future__ import annotations

import json
from pathlib import Path

from textstyle_core.fixtures import generate_messages, make_personas, write_fixtures

COMMITTED = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic_only"


def _tree(root: Path) -> dict[str, bytes]:
    return {
        str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()
    }


def test_same_seed_is_byte_identical(tmp_path: Path) -> None:
    write_fixtures(tmp_path / "a", seed=0)
    write_fixtures(tmp_path / "b", seed=0)
    assert _tree(tmp_path / "a") == _tree(tmp_path / "b")


def test_committed_fixtures_match_generator(tmp_path: Path) -> None:
    write_fixtures(tmp_path, seed=0)
    generated = _tree(tmp_path)
    # Hand-written fixtures (bench_demo/, agent_golden.json) share the folder; only the
    # generator's own files must match it byte for byte.
    committed = {k: v for k, v in _tree(COMMITTED).items() if k in generated}
    assert generated.keys() <= _tree(COMMITTED).keys()
    assert generated == committed, "regenerate with: uv run python -m textstyle_core.fixtures"


def test_different_seed_differs() -> None:
    a = generate_messages(make_personas(40, 0), 0)
    b = generate_messages(make_personas(40, 1), 1)
    assert [m.text for m in a] != [m.text for m in b]


def test_personas_distinct_and_cover_topics() -> None:
    personas = make_personas(40, 0)
    assert len({p.display_name for p in personas}) == 40
    msgs = generate_messages(personas, 0)
    topics_by_author: dict[str, set[str]] = {}
    for m in msgs:
        assert m.topic is not None
        topics_by_author.setdefault(m.author_id, set()).add(m.topic)
    assert len(topics_by_author) == 40
    assert all(len(t) == 8 for t in topics_by_author.values())


def test_style_traits_are_visible() -> None:
    personas = {p.persona_id: p for p in make_personas(40, 0)}
    msgs = generate_messages(list(personas.values()), 0)
    for pid, p in personas.items():
        texts = [m.text for m in msgs if m.author_id == pid]
        if p.casing == "lower":
            assert all(t == t.lower() for t in texts)
        if p.emoji_rate == 0.0:
            assert not any(ord(c) > 0x2000 for t in texts for c in t)


def test_no_mangled_abbreviations() -> None:
    msgs = generate_messages(make_personas(40, 0), 0)
    assert not any("apprntly" in m.text.lower() for m in msgs)


def test_edge_case_files_present() -> None:
    edge = COMMITTED / "edge_cases"
    assert (edge / "bom_crlf.txt").read_bytes().startswith(b"\xef\xbb\xbf")
    assert b"\r\n" in (edge / "bom_crlf.txt").read_bytes()
    assert (edge / "empty.txt").read_bytes() == b""
    rows = json.loads((edge / "multiline_and_colons.json").read_text(encoding="utf-8"))
    assert "\n" in rows[0]["content"]
