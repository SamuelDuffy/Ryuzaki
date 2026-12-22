"""Gap 11 core rules: transitions, window overlap, controls, export state and CDR numbers as
record identifiers. Synthetic values only."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ryuzaki_core.ingest.cdr_records import read_cdr
from ryuzaki_core.number_links import (
    LinkView,
    cdr_identifiers,
    controls,
    export_state,
    next_status,
    overlaps,
)
from ryuzaki_core.schemas.cdr import CdrDeclaration
from ryuzaki_core.schemas.number_links import NumberLinkAlias, NumberLinkScope

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic_only" / "cdr_carrier"
EXP = json.loads((FIX / "expected.json").read_text())
N = ("+447700900202", "e164")


def _scope(a: str | None = None, b: str | None = None) -> NumberLinkScope:
    return NumberLinkScope.model_validate({"valid_from": a, "valid_to": b})


def _v(lid: str, acc: str, **kw: Any) -> LinkView:
    return LinkView(
        lid,
        kw.get("status", "confirmed"),
        kw.get("number", N),
        NumberLinkAlias(file_id=kw.get("fid", "E2"), account=acc),
        kw.get("scope") or _scope(),
    )


def test_transitions_are_closed() -> None:
    assert next_status("proposed", "confirm") == "confirmed"
    assert next_status("proposed", "reject") == "rejected"
    assert next_status("confirmed", "revoke") == "revoked"
    for st in ("rejected", "revoked"):
        for op in ("propose", "confirm", "reject", "revoke"):
            assert next_status(st, op) is None  # type: ignore[arg-type]
    assert next_status("proposed", "revoke") is None
    assert next_status("confirmed", "confirm") is None


def test_windows() -> None:
    oct1, oct10, oct20 = "2026-10-01T00:00:00Z", "2026-10-10T00:00:00Z", "2026-10-20T00:00:00Z"
    assert overlaps(_scope(), _scope(oct1, oct10))
    assert overlaps(_scope(oct1, oct20), _scope(oct10))
    assert not overlaps(_scope(oct1, oct10), _scope(oct10, oct20))  # half-open
    assert not overlaps(_scope(None, oct1), _scope(oct10))


def test_controls_keep_numbers_and_labels_apart() -> None:
    me = _v("a", "Sam Synth", scope=_scope("2026-10-01T00:00:00Z", "2026-10-10T00:00:00Z"))
    others = [
        me,
        _v("b", "Ann", scope=_scope("2026-10-12T00:00:00Z")),  # a later holder: recycled
        _v("c", "Jo"),  # open window: shared
        _v("d", "Kim", status="revoked"),  # asserts nothing
        _v("e", "Lee", status="rejected"),
        _v("f", "Sam Synth"),  # the same alias: not a rival
        _v("g", "Max", number=("+447700900303", "e164")),
    ]
    accounts = {"E2": ["Sam Synth", "Ann"], "E3": ["sam synth"], "E10": ["Sam Synth"]}
    got = [
        (c.kind, c.link_id, c.alias.file_id if c.alias else None)
        for c in controls(me, others, accounts, unresolved=True)
    ]
    assert got == [
        ("recycled_number", "b", "E2"),
        ("shared_number", "c", "E2"),
        ("same_label_other_exhibit", None, "E3"),
        ("same_label_other_exhibit", None, "E10"),
        ("source_unresolved", None, None),
    ]
    flagged = controls(_v("h", "Ann", number=("07700900404", "ambiguous")), [], {})
    assert [c.kind for c in flagged] == ["number_not_e164"]


def test_export_state() -> None:
    assert export_state(["a", "b"], {"a": "confirmed", "b": "confirmed"}) == ()
    assert export_state(["a", "b"], {"a": "revoked", "b": "confirmed"}) == ("a",)
    assert export_state(["z"], {}) == ("z",)


def _read(name: str) -> Any:
    decl = CdrDeclaration.model_validate(EXP["profiles"][name])
    return read_cdr((FIX / name).read_bytes(), decl)


def test_cdr_numbers_are_record_identifiers_under_their_column() -> None:
    ids = cdr_identifiers(_read("profile-a.csv").records)
    first = [i for i in ids if i.item == 0]
    assert [(i.column, i.phone.e164 if i.phone else None) for i in first] == [
        ("served_msisdn", "+447700900101"),
        ("other_party", "+447700900202"),
    ]
    assert all(i.source == "record_column" for i in ids)
    b = _read("profile-b.csv")
    ids_b = cdr_identifiers(b.records)
    # Profile B: international digits read as E.164 under the documented rule; the column is
    # the one the number was written in (Calling or Called Number, by direction).
    assert {i.column for i in ids_b} <= {"Calling Number", "Called Number"}
    assert any(i.phone and i.phone.e164 == "+447700900101" for i in ids_b)
    nat = [i for i in ids_b if i.phone and i.phone.status == "ambiguous"]
    assert nat and all(i.phone and i.phone.e164 is None for i in nat)
    # A row that assigns no side gives no identifier.
    unknown = {r.record_index for r in b.records if r.served is None and r.other is None}
    assert unknown and not [i for i in ids_b if i.item in unknown]
