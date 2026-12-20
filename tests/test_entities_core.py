"""Optional 11: the deterministic mention extractor, span helpers and review folding.

Synthetic strings only. The frozen annotation sets and the held-out evaluation are checked
against fresh builds (scripts/make_entities_fixture.py, scripts/eval_entities.py).
"""

from __future__ import annotations

import importlib.util
import itertools
import json
from pathlib import Path
from types import ModuleType

import pytest
from pydantic import ValidationError
from ryuzaki_core.entities import (
    MentionState,
    SpanRefused,
    code_point_span,
    evaluate,
    extract,
    fold,
    normalized,
    undo_target,
    utf16_span,
    wilson,
)
from ryuzaki_core.schemas.entities import MentionProvenance, MentionSpan

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "tests" / "fixtures" / "synthetic_only" / "entities"


def _script(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _found(text: str) -> list[tuple[str, str, bool]]:
    return [(f.type, text[f.start : f.end], f.in_quote) for f in extract(text)]


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("mail ana.r@harbour.example.", [("email", "ana.r@harbour.example", False)]),
        ("(ops@x.example)", [("email", "ops@x.example", False)]),
        (".ana@x.example", []),
        ("ana@@x.example", []),
        ("ana@localhost", []),
        ("a..b@x.example", []),
        ("me@x.examplé", []),
        ("ana@x.example@y", []),
        ("zoë@x.example", []),
        ("hi @zöe and @kai\U0001f642", [("handle", "@zöe", False), ("handle", "@kai", False)]),
        (
            "> from @ops_desk: x\nreply @ops_desk",
            [("handle", "@ops_desk", True), ("handle", "@ops_desk", False)],
        ),
        ("@x @12 @1930 @_a", [("handle", "@_a", False)]),
        ("the @ops.desk. said", [("handle", "@ops.desk", False)]),
        ("@@double", []),
        ("at 10 @ the gate", []),
    ],
)
def test_extract(text: str, want: list[tuple[str, str, bool]]) -> None:
    assert _found(text) == want


def test_spans_never_overlap_and_are_ordered() -> None:
    text = "@a1 ana@x.example @b2"
    found = extract(text)
    assert [(f.start, f.end) for f in found] == sorted((f.start, f.end) for f in found)
    assert all(a.end <= b.start for a, b in itertools.pairwise(found))


def test_utf16_bounds_count_astral_characters_twice() -> None:
    text = "\U0001f4e7 ana@x.example \U0001f642"
    [f] = extract(text)
    assert (f.start, f.end) == (2, 15)
    assert utf16_span(text, f.start, f.end) == (3, 16)
    with pytest.raises(ValueError, match="outside"):
        utf16_span(text, 3, 99)


def test_code_point_span_refusals() -> None:
    text = "\U0001f4e7 Jan̈e said"
    assert code_point_span(text, 3, 8) == (2, 7)
    for a, b, code in (
        (1, 4, "span_out_of_range"),
        (3, 99, "span_out_of_range"),
        (3, 6, "span_splits_character"),
        (6, 8, "span_splits_character"),
        (2, 3, "span_empty"),
        (5, 5, "span_out_of_range"),
    ):
        with pytest.raises(SpanRefused) as e:
            code_point_span(text, a, b)
        assert e.value.code == code, (a, b)


def test_normalized_keys_are_strings_not_referents() -> None:
    assert normalized("email", "OPS@X.example") == normalized("email", "ops@x.example")
    assert normalized("name", "Inés") == normalized("name", "Inés")
    assert normalized("handle", "@sam") != normalized("name", "@sam")


def _op(i: int, action: str, **kw: object) -> dict[str, object]:
    return {"op_id": f"{i:032x}", "action": action, **kw}


def test_fold_and_undo() -> None:
    span = {"start": 0, "end": 4}
    start = MentionState("candidate", "handle", span, None)
    ops = [
        _op(1, "confirm"),
        _op(2, "retype", type="name"),
        _op(3, "link", entity_id="e" * 32),
        _op(4, "dismiss"),
    ]
    s = fold(start, ops)
    assert (s.status, s.type, s.entity_id) == ("dismissed", "name", None)
    target = undo_target(ops)
    assert target is not None and target["op_id"] == ops[3]["op_id"]
    ops.append(_op(5, "undo", undoes=target["op_id"]))
    s = fold(start, ops)
    assert (s.status, s.entity_id) == ("confirmed", "e" * 32)
    nxt = undo_target(ops)
    assert nxt is not None and nxt["op_id"] == ops[2]["op_id"]
    ops.append(_op(6, "undo", undoes=nxt["op_id"]))
    assert fold(start, ops).entity_id is None
    assert start == MentionState("candidate", "handle", span, None), "the base is never changed"
    assert undo_target([_op(1, "add")]) is None


def test_span_and_provenance_contracts() -> None:
    v = "a" * 64
    MentionSpan(view_sha256=v, start=2, end=4, start_utf16=3, end_utf16=5)
    for bad in (
        {"start": 4, "end": 4, "start_utf16": 4, "end_utf16": 5},
        {"start": 2, "end": 4, "start_utf16": 1, "end_utf16": 4},
    ):
        with pytest.raises(ValidationError):
            MentionSpan(view_sha256=v, **bad)
    with pytest.raises(ValidationError):
        MentionProvenance(source="extractor")
    with pytest.raises(ValidationError):
        MentionProvenance(source="examiner", extractor="x", extractor_version="1")


def test_wilson() -> None:
    assert wilson(0, 0) is None
    lo, hi = wilson(28, 28) or (0.0, 0.0)
    assert 0.85 < lo < 0.9 and hi == 1.0


def test_fixture_files_match_a_fresh_build() -> None:
    mod = _script("make_entities_fixture")
    dev = mod._set("dev", mod.DEV)
    held = mod._set("heldout", mod.HELDOUT)
    for name, obj in (("annotations-dev.json", dev), ("annotations-heldout.json", held)):
        assert json.loads((FIX / name).read_text(encoding="utf-8")) == obj
    disc = [m for m in dev["messages"] if m["namespace"] == "discord"]
    chat = json.loads((FIX / "E1-dispatch-room-discord.json").read_text(encoding="utf-8"))
    assert chat == mod._discord(disc)


def test_annotations_cover_the_acceptance_cases() -> None:
    held = json.loads((FIX / "annotations-heldout.json").read_text(encoding="utf-8"))["messages"]
    texts = [m["text"] for m in held]
    gold = [(m, g) for m in held for g in m["mentions"]]
    names: dict[str, set[str]] = {}
    handles: dict[str, set[str]] = {}
    for m, g in gold:
        key = m["text"][g["start"] : g["end"]]
        if g["type"] == "name":
            names.setdefault(key, set()).add(g["referent"])
        if g["type"] == "handle":
            handles.setdefault(key, set()).add(m["namespace"])
    assert any(len(r) > 1 for r in names.values()), "a repeated name for different people"
    assert any(len(n) > 1 for n in handles.values()), "one handle in two namespaces"
    assert any(any(0x300 <= ord(c) <= 0x36F for c in t) for t in texts), "combining marks"
    assert any(any(ord(c) > 0xFFFF for c in t) for t in texts), "emoji"
    assert any(g["quoted"] for _m, g in gold), "quoted references"
    assert any("@@" in t or ".." in t for t in texts), "malformed identifiers"


def test_held_out_evaluation_matches_the_committed_results() -> None:
    mod = _script("eval_entities")
    fresh = json.loads(json.dumps(mod.run()))
    assert json.loads((FIX / "eval-heldout.json").read_text(encoding="utf-8")) == fresh


def test_evaluate_counts_with_denominators() -> None:
    msgs = [
        {
            "text": "ask @ab or ana@x.example",
            "mentions": [
                {"start": 4, "end": 7, "type": "handle", "referent": "r1", "quoted": False},
                {"start": 11, "end": 24, "type": "email", "referent": "r2", "quoted": False},
            ],
        },
        {
            "text": "Sam and @zz",
            "mentions": [{"start": 0, "end": 3, "type": "name", "referent": "r3", "quoted": False}],
        },
    ]
    r = evaluate(msgs)
    assert (r["exact_span_precision"]["k"], r["exact_span_precision"]["n"]) == (2, 3)
    assert (r["exact_span_recall"]["k"], r["exact_span_recall"]["n"]) == (2, 2)
    assert r["examiner_only_gold_mentions"] == 1
