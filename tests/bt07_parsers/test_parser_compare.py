"""BT07: two independent SMS-backup parsers, scored against a hand-seeded oracle.

The oracle (`expected.json`) is written by hand from what the source held; no parser reads it. The
gate: every planted evidence-loss case surfaces as an explicit finding, and each parser's measured
missing / corrupted / silently-normalized / converted rows equal the hand-derived counts.
"""

from __future__ import annotations

import ast
import hashlib
import json
from pathlib import Path
from typing import Any

import pytest
from textstyle_core.export_parsers import compare, dom_parser, stream_parser
from textstyle_core.export_parsers.model import Parsed, Read
from textstyle_core.schemas.parser_compare import PARSER_AGREEMENT_NOTICE, FieldView

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic_only" / "sms_backup"
EXP: dict[str, Any] = json.loads((FIX / "expected.json").read_text(encoding="utf-8"))
FILES: dict[str, Any] = EXP["files"]
PARSERS = {"stream": stream_parser.parse, "dom": dom_parser.parse}


def _bytes(case: str) -> bytes:
    return (FIX / str(FILES[case]["filename"])).read_bytes()


def _fold(x: object) -> str:
    return " ".join(str(x).split())


def _score(parsed: Parsed, expected: list[dict[str, Any]]) -> dict[str, list[int]]:
    """Measure one parser against the oracle: a row is counted once, by its worst class."""
    rows = {r.ordinal: r for r in parsed.rows}
    out: dict[str, list[int]] = {
        "missing": [],
        "corrupted": [],
        "silently_normalized": [],
        "converted": [],
    }
    for o, want in enumerate(expected):
        if o not in rows:
            out["missing"].append(o)
            continue
        classes = set()
        for name, e in want.items():
            got: Read = rows[o].fields[name]
            if got.conversion is None and got.status == "ok" and got.value == e:
                continue
            if e is None and got.status in ("absent", "unplaced", "unreadable"):
                continue
            if got.conversion is not None and got.value is not None:
                # A declared rule: converted, unless it invented a value the source did not have.
                classes.add("converted" if e is not None else "corrupted")
            elif got.status == "ok" and _fold(got.value) == _fold(e):
                classes.add("silently_normalized")
            else:
                classes.add("corrupted")
        for k in ("corrupted", "silently_normalized", "converted"):
            if k in classes:
                out[k].append(o)
                break
    return out


@pytest.mark.parametrize("case", list(FILES))
@pytest.mark.parametrize("parser", ["stream", "dom"])
def test_measured_loss_matches_the_hand_counts(case: str, parser: str) -> None:
    parsed = PARSERS[parser](_bytes(case))
    want = FILES[case]["counts"][parser]
    assert _score(parsed, FILES[case]["records"]) == want


@pytest.mark.parametrize("case", list(FILES))
def test_fixture_bytes_are_pinned(case: str) -> None:
    assert hashlib.sha256(_bytes(case)).hexdigest() == FILES[case]["sha256"]


def _has(payload: Any, want: dict[str, Any]) -> bool:
    for f in payload.findings:
        o = f.link.ordinal if f.link else None
        if f.kind == want["kind"] and o == want["ordinal"] and f.parser == want["parser"]:
            return True
    return False


@pytest.mark.parametrize("case", ["planted", "truncated"])
def test_every_planted_case_surfaces_explicitly(case: str) -> None:
    payload = compare.compare(_bytes(case))
    assert not payload.findings_truncated
    for name, wants in FILES[case]["cases"].items():
        for want in wants:
            assert _has(payload, want), (case, name, want)


def test_clean_export_has_no_findings_and_parsers_agree() -> None:
    payload = compare.compare(_bytes("clean"))
    assert payload.n_findings == 0
    assert [p.records_read for p in payload.parsers] == [4, 4]
    assert not any(p.stopped_early for p in payload.parsers)


def test_agreement_is_not_completeness() -> None:
    """An export the app never finished writing: the parsers, the count and the source scan all
    agree and nothing is reported, yet the oracle says a message is missing in both parsers."""
    payload = compare.compare(_bytes("omitted_before_export"))
    assert payload.n_findings == 0
    assert payload.notice == PARSER_AGREEMENT_NOTICE
    assert "does not show the export is complete" in payload.notice
    for p in ("stream", "dom"):
        assert FILES["omitted_before_export"]["counts"][p]["missing"] == [4]


def test_per_parser_counts_in_the_summary() -> None:
    s = {p.parser: p for p in compare.compare(_bytes("planted")).parsers}
    assert (s["stream"].records_read, s["dom"].records_read) == (11, 7)
    assert (s["stream"].unreadable_rows, s["dom"].unreadable_rows) == (1, 0)
    assert s["dom"].not_read_but_other_did == 4 and s["stream"].not_read_but_other_did == 0
    assert (s["stream"].rows_with_conversions, s["dom"].rows_with_conversions) == (1, 3)
    assert s["stream"].unplaced_times == 1 and s["dom"].unplaced_times == 0
    assert s["dom"].stopped_early and not s["stream"].stopped_early


def test_links_point_at_the_original_bytes() -> None:
    data = _bytes("planted")
    payload = compare.compare(data)
    seen = 0
    for f in payload.findings:
        if f.link and f.link.byte_offset is not None and f.link.ordinal is not None:
            if f.parser == "dom" and f.kind == "unparsed_remainder":
                continue  # the point where the DOM parser's syntax error was reported
            assert data[f.link.byte_offset : f.link.byte_offset + 4] in (b"<sms", b"<mms")
            line = data[: f.link.byte_offset].count(b"\n") + 1
            assert f.link.line in (None, line)
            seen += 1
    assert seen > 10


def test_no_message_text_in_the_result() -> None:
    payload = compare.compare(_bytes("planted"))
    blob = payload.model_dump_json()
    for rec in FILES["planted"]["records"]:
        assert "Synthetic" not in blob
        assert rec["address"] not in blob
    assert all(isinstance(f.stream, FieldView | type(None)) for f in payload.findings)


def test_parsers_share_no_parsing_code() -> None:
    """Neither parser imports the other, the witness or the comparison; their only shared import
    is the data shapes (model.py)."""
    root = Path(stream_parser.__file__).parent
    for name in ("stream_parser", "dom_parser"):
        tree = ast.parse((root / f"{name}.py").read_text())
        mods = {
            n.module
            for n in ast.walk(tree)
            if isinstance(n, ast.ImportFrom) and n.level == 1 and n.module
        }
        assert mods == {"model"}, (name, mods)


def test_not_the_format_is_recognised_by_its_root() -> None:
    assert compare.is_sms_backup(_bytes("clean"))
    assert not compare.is_sms_backup(b"<?xml version='1.0'?><other/>")
