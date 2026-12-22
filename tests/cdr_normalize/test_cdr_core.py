"""Carrier CDR normalizer (`cdr-v1`): both documented profiles against the hand-written
expectations in tests/fixtures/synthetic_only/cdr_carrier/expected.json
(scripts/make_cdr_fixtures.py), then reconciliation across the two uploads."""

from __future__ import annotations

import importlib.util
import json
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from ryuzaki_core.cdr import CdrExhibitRows, number_key, reconcile
from ryuzaki_core.ingest.artifact_readers import (
    READERS,
    ArtifactReadError,
    check_declaration,
    read,
)
from ryuzaki_core.ingest.cdr_records import CDR_PROFILES, CdrReadError, parse_number, read_cdr
from ryuzaki_core.schemas.artifacts import ArtifactRef, RecordLocator
from ryuzaki_core.schemas.cdr import CdrDeclaration, CdrRecord

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "tests" / "fixtures" / "synthetic_only" / "cdr_carrier"
EXP: dict[str, Any] = json.loads((FIX / "expected.json").read_text())
KNOWN = {k["id"]: k for k in EXP["known_events"]}
FILES = {"A": "profile-a.csv", "B": "profile-b.csv"}


def _decl(name: str) -> CdrDeclaration:
    return CdrDeclaration.model_validate(EXP["profiles"][name])


def _read(name: str) -> tuple[CdrRecord, ...]:
    return read_cdr((FIX / name).read_bytes(), _decl(name)).records


def _utc(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def _compared(r: CdrRecord) -> str:
    assert r.other is not None
    return number_key(r.other).compared


def test_generator_is_deterministic_and_matches_the_committed_files() -> None:
    spec = importlib.util.spec_from_file_location("mk", ROOT / "scripts" / "make_cdr_fixtures.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    for name, data in mod.build().items():
        assert (FIX / name).read_bytes() == data, name


@pytest.mark.parametrize("name", FILES.values())
def test_each_profile_maps_its_known_call_events_exactly(name: str) -> None:
    records = _read(name)
    want = EXP["rows"][name]
    assert [r.record_index for r in records] == [w["index"] for w in want]
    for r, w in zip(records, want, strict=True):
        assert r.source_line == w["index"] + 2  # header on line 1, one line per row
        if w["status"] == "excluded":
            assert list(r.reasons) == w["reasons"], r.record_index
            continue
        k = KNOWN[w["known"]]
        assert r.reasons == (), r.record_index
        assert list(r.notes) == w["notes"], r.record_index
        assert r.time_basis == w["basis"]
        assert r.start_utc == _utc(k["utc"])
        assert (r.event_type, r.direction, r.duration_s) == (k["type"], k["dir"], k["s"])
        assert r.served is not None and r.served.e164 == EXP["served"]
        assert _compared(r) == k["other"]


def test_every_known_event_is_normalized_where_expected_and_nowhere_else() -> None:
    seen: dict[str, list[str]] = {}
    for tag, name in FILES.items():
        for r in _read(name):
            if r.reasons:
                continue
            match = [
                k["id"]
                for k in KNOWN.values()
                if r.start_utc == _utc(k["utc"])
                and (r.event_type, r.direction, r.duration_s, _compared(r))
                == (k["type"], k["dir"], k["s"], k["other"])
            ]
            assert len(match) == 1, (tag, r.record_index)
            seen.setdefault(match[0], []).append(f"{tag}:{r.record_index}")
    assert seen == {k: v["rows"] for k, v in KNOWN.items()}


def test_raw_values_are_kept_exactly_as_written() -> None:
    lines = (FIX / "profile-b.csv").read_text().splitlines()
    header = lines[0].split(",")
    for r in _read("profile-b.csv"):
        cells = dict(zip(header, lines[r.record_index + 1].split(","), strict=True))
        assert {c.column: c.value for c in r.raw} == cells
        assert r.native_time == cells["Call Start"] and r.native_record_id == cells["Seq No"]
    b4 = _read("profile-b.csv")[3]
    assert b4.other is not None and b4.other.original == "447700900404"  # no + added
    assert b4.number_rule == "international_digits"


def test_ambiguous_skipped_and_undeclared_local_times_are_excluded_not_guessed() -> None:
    b = _read("profile-b.csv")
    assert b[2].reasons == ("local_time_ambiguous",) and b[2].start_utc is None
    assert [t.isoformat() for t in b[2].candidate_utc] == [
        "2026-10-25T00:45:00+00:00",
        "2026-10-25T01:45:00+00:00",
    ]
    assert b[0].reasons == ("local_time_nonexistent",) and b[0].start_utc is None
    bare = read_cdr(
        (FIX / "profile-b.csv").read_bytes(), CdrDeclaration(profile="cdr_profile_b_v1")
    )
    assert all("time_zone_undeclared" in r.reasons for r in bare.records if r.native_time)
    assert all(r.start_utc is None for r in bare.records)
    # Another declared zone moves the instants visibly (never inferred from the data).
    ny = read_cdr(
        (FIX / "profile-b.csv").read_bytes(),
        CdrDeclaration(profile="cdr_profile_b_v1", time_zone="America/New_York"),
    ).records
    assert ny[1].start_utc == _utc("2026-10-25T04:30:00Z")


def test_unknown_direction_and_malformed_rows_keep_their_source_row() -> None:
    a = _read("profile-a.csv")
    assert a[5].reasons == ("direction_unknown",) and a[5].served is None
    assert {c.field: c.value for c in a[5].raw}["direction"] == "FWD"
    assert a[7].reasons == ("row_malformed",) and a[7].source_line == 9
    assert a[7].event_type is None and len(a[7].raw) == 5
    b = _read("profile-b.csv")
    assert b[6].reasons == ("event_type_unknown", "direction_unknown")
    assert b[6].served is None and b[6].other is None  # neither side can be assigned


def test_towers_are_identifiers_as_written() -> None:
    a = _read("profile-a.csv")
    first, last = a[0].towers
    assert (first.mcc, first.mnc, first.lac, first.cell_id) == ("234", "15", "1001", "2")
    assert last.cell_id == "3"
    assert a[2].towers[0].status == "unreadable" and "tower_unreadable" in a[2].notes
    b = _read("profile-b.csv")
    assert (b[1].towers[0].lac, b[1].towers[0].cell_id, b[1].towers[0].mcc) == ("1001", "2", None)
    assert b[8].towers[0].status == "absent"


def test_number_rule() -> None:
    assert parse_number("447700900101", "international_digits").e164 == "+447700900101"
    assert parse_number("07700900606", "international_digits").status == "ambiguous"
    assert parse_number("447700900101", "as_written").status == "ambiguous"
    assert parse_number("withheld", "international_digits").status == "not_a_number"


def _refs(file_id: str, records: tuple[CdrRecord, ...]) -> tuple[ArtifactRef, ...]:
    return tuple(
        ArtifactRef(
            case_id="0" * 32,
            file_id=file_id,
            file_sha256="0" * 64,
            parse_revision="0" * 32,
            locator=RecordLocator(record_index=r.record_index, source_line=r.source_line),
        )
        for r in records
    )


def _reconciled() -> Any:
    xs = []
    for fid, name in zip(("E1", "E2"), FILES.values(), strict=True):
        recs = _read(name)
        xs.append(CdrExhibitRows(fid, _decl(name).profile, recs, _refs(fid, recs)))
    return reconcile(xs)


def test_overlapping_uploads_keep_the_first_copy_and_name_it() -> None:
    done = _reconciled()
    tag = {"E1": "A", "E2": "B"}
    dups = [
        {
            "row": f"{tag[r.file_id]}:{r.record.record_index}",
            "reason": r.reasons[0],
            "of": f"{tag[r.duplicate_of.file_id]}:{r.duplicate_of.locator.record_index}",
        }
        for r in done.rows
        if r.duplicate_of is not None
    ]
    assert dups == EXP["case"]["duplicates"]
    assert sum(r.status == "normalized" for r in done.rows) == EXP["case"]["n_normalized_kept"]
    (ov,) = done.overlaps
    want = EXP["case"]["overlap"]
    assert ov.file_ids == ("E1", "E2")
    assert (ov.start_utc, ov.end_utc) == (_utc(want["start_utc"]), _utc(want["end_utc"]))
    assert (ov.n_duplicates, ov.n_only_first, ov.n_only_second) == (
        want["n_duplicates"],
        want["n_only_first"],
        want["n_only_second"],
    )
    # The same upload twice: every normalized row of the second copy is a duplicate.
    recs = _read("profile-a.csv")
    twice = reconcile(
        [CdrExhibitRows(f, "cdr_profile_a_v1", recs, _refs(f, recs)) for f in ("E1", "E3")]
    )
    second = [r for r in twice.rows if r.file_id == "E3"]
    assert all(r.status == "excluded" for r in second)
    assert {r.reasons for r in second if r.duplicate_of} == {("duplicate_in_other_upload",)}


def test_connections_count_kept_events_per_other_party() -> None:
    got = [
        {
            "other": c.other.compared,
            "status": c.other.status,
            "n_events": c.n_events,
            "n_outgoing": c.n_outgoing,
            "n_incoming": c.n_incoming,
            "total_duration_s": c.total_duration_s,
        }
        for c in _reconciled().connections
    ]
    assert sorted(got, key=lambda c: c["other"]) == sorted(
        EXP["case"]["connections"], key=lambda c: c["other"]
    )
    assert {c.served.compared for c in _reconciled().connections} == {EXP["served"]}


def test_profiles_are_explicit_field_maps() -> None:
    for p in CDR_PROFILES.values():
        fields = {c.field for c in p.columns}
        assert "start_time" in fields and "duration" in fields
        assert fields & {"served_number", "a_party"}
        assert fields & {"first_cell", "lac"}
        assert p.codes and p.rules


def test_refusals_are_fixed_codes() -> None:
    with pytest.raises(CdrReadError) as e:
        read_cdr(b"a,b\n1,2\n", CdrDeclaration(profile="cdr_profile_a_v1"))
    assert e.value.code == "profile_mismatch"
    with pytest.raises(CdrReadError) as e:
        read_cdr(
            (FIX / "profile-a.csv").read_bytes(),
            CdrDeclaration(profile="cdr_profile_a_v1", time_zone="Europe/London"),
        )
    assert e.value.code == "time_zone_not_applicable"
    reader = READERS["carrier_cdr_csv"]
    for bad, code in (
        (None, "declaration_required"),
        ({"profile": "other"}, "invalid_declaration"),
        ({"profile": "cdr_profile_b_v1", "time_zone": "Mars/Base"}, "invalid_time_zone"),
    ):
        with pytest.raises(ArtifactReadError) as ae:
            check_declaration(reader, bad)
        assert ae.value.code == code
        assert "Mars" not in ae.value.message


def test_artifact_reader_records_match_the_normalizer() -> None:
    reader = READERS["carrier_cdr_csv"]
    decl = check_declaration(reader, EXP["profiles"]["profile-b.csv"])
    got = read(reader, (FIX / "profile-b.csv").read_bytes(), decl)
    recs = _read("profile-b.csv")
    assert got.n_artifacts == len(recs)
    for e, r in zip(got.records, recs, strict=True):
        assert (e.record_index, e.source_line, e.native_time, e.placed_utc) == (
            r.record_index,
            r.source_line,
            r.native_time,
            r.start_utc,
        )
