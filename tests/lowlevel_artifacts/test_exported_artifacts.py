"""Gap 6 exported-artifact parsers (plist, registry hive, $MFT): known answers and malformed
inputs from tests/fixtures/synthetic_only/exported_artifacts (scripts/make_exported_artifacts.py
writes them byte by byte; expected.json holds where the writer put every byte)."""

from __future__ import annotations

import hashlib
import json
import plistlib
import random
import time
from pathlib import Path
from typing import Any

import pytest
from ryuzaki_core.ingest.exported_artifacts import detect, parse, window
from ryuzaki_core.ingest.exported_common import Parsed
from ryuzaki_core.ingest.mft_parse import parse_mft
from ryuzaki_core.ingest.plist_parse import parse_plist
from ryuzaki_core.ingest.regf_parse import parse_regf
from ryuzaki_core.schemas.exported_artifacts import BYTES_WINDOW_MAX

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic_only" / "exported_artifacts"
EXP: dict[str, Any] = json.loads((FIX / "expected.json").read_text(encoding="utf-8"))["files"]
GOOD = [
    "harbour-prefs.plist",
    "harbour-prefs-xml.plist",
    "NTUSER-synthetic.DAT",
    "MFT-synthetic.bin",
]


def _read(name: str) -> bytes:
    return (FIX / name).read_bytes()


def _parse(name: str) -> Parsed:
    p = parse(_read(name))
    assert p is not None
    return p


def test_fixtures_are_pinned() -> None:
    for name, e in EXP.items():
        assert hashlib.sha256(_read(name)).hexdigest() == e["sha256"], name


@pytest.mark.parametrize("name", list(EXP))
def test_format_detected_from_magic(name: str) -> None:
    assert detect(_read(name)) == EXP[name]["format"]


@pytest.mark.parametrize("name", GOOD)
def test_known_answers(name: str) -> None:
    p = _parse(name)
    assert p.errors == [] and not p.budget_exhausted
    by = {e.path: e for e in p.entries}
    for path, want in EXP[name]["entries"].items():
        got = by[path]
        for k in (
            "offset",
            "length",
            "kind",
            "value",
            "n_children",
            "data_offset",
            "data_length",
            "value_digest",
            "value_bytes",
            "type_name",
            "state",
        ):
            if k in want:
                assert getattr(got, k) == want[k], (path, k)
        if "decoded" in want:
            assert p.decoded[got.index][0] == want["decoded"], path
        # Text and data values never sit in the listing.
        if got.value_kind in ("text", "bytes"):
            assert got.value is None
        fields = {f.name: f.value for f in got.fields}
        for k in ("name", "namespace", "parent", "real_size"):
            if k in want:
                assert fields[k] == want[k], (path, k)
        if "time" in want:
            t = got.times[0]
            assert (t.raw, t.utc) == (want["time"]["raw"], want["time"]["utc"])
            if "basis" in want["time"]:
                assert t.basis == want["time"]["basis"]
            if "offset" in want["time"]:
                assert t.offset == want["time"]["offset"]
        for tname, tw in want.get("times", {}).items():
            t = next(x for x in got.times if x.name == tname)
            assert (t.raw, t.utc, t.offset, t.basis) == (
                tw["raw"],
                tw["utc"],
                tw["offset"],
                "windows_filetime_utc",
            )
    if "n_entries" in EXP[name]:
        assert p.n_entries_seen == EXP[name]["n_entries"]


def test_plists_agree_with_plistlib() -> None:
    """Independent reader: the values decoded here equal the standard library's."""
    for name in GOOD[:2]:
        data = _read(name)
        ref = plistlib.loads(data)
        p = parse_plist(data)
        by = {e.path: e for e in p.entries}
        assert p.decoded[by["/name"].index][0] == ref["name"]
        assert by["/count"].value == ref["count"] and by["/ratio"].value == ref["ratio"]
        assert p.decoded[by["/tags/0"].index][0] == ref["tags"][0]
        assert by["/tags/1"].value == ref["tags"][1]
        assert p.decoded[by["/avatar"].index][0] == ref["avatar"].hex()


def test_raw_bytes_at_offsets() -> None:
    """Offsets point at the bytes they name in the file as stored."""
    data = _read("harbour-prefs.plist")
    by = {e.path: e for e in parse_plist(data).entries}
    assert data[by["/count"].offset : by["/count"].offset + 2] == b"\x10\x2a"
    hive = _read("NTUSER-synthetic.DAT")
    for e in parse_regf(hive).entries:
        if e.kind == "key":
            assert hive[e.offset + 4 : e.offset + 6] == b"nk"
        if e.kind == "value":
            assert hive[e.offset + 4 : e.offset + 6] == b"vk"
    mft = _read("MFT-synthetic.bin")
    exp = EXP["MFT-synthetic.bin"]
    # The source keeps the update sequence number at the sector tail; the decoded value has the
    # original bytes back (fixups applied to a copy only).
    tail = exp["sector_tail_offset"]
    assert mft[tail : tail + 2].hex() == exp["usn_hex"]
    p = parse_mft(mft)
    note = next(e for e in p.entries if e.path == "#3/$DATA[0]")
    assert note.data_offset is not None and note.data_length is not None
    start = note.data_offset
    raw = mft[start : start + note.data_length]
    decoded = bytes.fromhex(str(p.decoded[note.index][0]))
    assert raw != decoded
    assert raw[: tail - start] == decoded[: tail - start]
    assert decoded[tail - start : tail - start + 2] != raw[tail - start : tail - start + 2]


def test_mft_states_and_both_time_sets() -> None:
    p = _parse("MFT-synthetic.bin")
    assert {f.name: f.value for f in p.header}["all_zero_entries"] == 1
    states = {e.path: e.state for e in p.entries if e.kind == "entry"}
    assert states == {
        "#0": "in_use",
        "#2": "in_use",
        "#3": "not_in_use",
        "#4": "bad_signature",
        "#5": "in_use",
    }
    si = next(e for e in p.entries if e.path == "#3/$STANDARD_INFORMATION[0]")
    fn = next(e for e in p.entries if e.path == "#3/$FILE_NAME[0]")
    assert [t.utc for t in si.times] != [t.utc for t in fn.times]
    assert all(t.basis == "windows_filetime_utc" for t in si.times + fn.times)


def test_hive_header_and_unallocated() -> None:
    p = _parse("NTUSER-synthetic.DAT")
    h = {f.name: f.value for f in p.header}
    want = EXP["NTUSER-synthetic.DAT"]["header"]
    assert (
        h["root_cell_offset"] == want["root_cell_offset"]
        and h["minor_version"] == want["minor_version"]
    )
    assert p.header_times[0].raw == want["last_written_raw"]
    free = [e for e in p.entries if e.kind == "unallocated_cell"]
    assert any(e.type_name == "vk" and e.state == "unallocated_status_unknown" for e in free)


@pytest.mark.parametrize("name", [n for n in EXP if n.startswith("bad-")])
def test_malformed_errors_with_locations(name: str) -> None:
    data = _read(name)
    before = hashlib.sha256(data).hexdigest()
    p = _parse(name)
    got = [(e.code, e.offset, e.length) for e in p.errors]
    for want in EXP[name]["errors"]:
        hits = [g for g in got if g[0] == want["code"]]
        assert hits, (name, want, got)
        if "offset" in want:
            assert hits[0][1] == want["offset"], (name, want, got)
        if "length" in want:
            assert hits[0][2] == want["length"]
        if "tag_offset" in want:
            assert want["tag_offset"] <= hits[0][1] < want["tag_offset"] + want["tag_length"]
        if "doctype_offset" in want:
            assert want["doctype_offset"] <= hits[0][1] <= want["doctype_end"]
    for path in EXP[name].get("entries_before_error", []):
        assert any(e.path == path for e in p.entries)
    if "missing" in EXP[name]:
        assert all(e.path != EXP[name]["missing"] for e in p.entries)
    assert hashlib.sha256(data).hexdigest() == before


def test_bad_fixup_still_reads_entry() -> None:
    p = _parse("bad-fixup-MFT.bin")
    err = next(e for e in p.errors if e.code == "fixup_mismatch")
    assert err.entry is not None and p.entries[err.entry].path == "#2"


def test_entity_never_expanded() -> None:
    p = _parse("bad-entity.plist")
    assert p.entries == [] and p.decoded == {}


@pytest.mark.parametrize("name", GOOD)
def test_random_damage_is_bounded(name: str) -> None:
    rng = random.Random(6)
    good = _read(name)
    for _ in range(80):
        b = bytearray(good)
        for _ in range(rng.randint(1, 12)):
            b[rng.randrange(len(b))] = rng.randrange(256)
        if rng.random() < 0.3:
            b = b[: rng.randrange(1, len(b))]
        t0 = time.monotonic()
        p = parse(bytes(b))
        assert time.monotonic() - t0 < 5
        if p is not None:
            assert all(e.offset >= 0 for e in p.errors)


def test_shared_object_explosion_hits_budget() -> None:
    """Each array references the next twice: 2**40 paths. The parse stops at its budget."""
    n = 40
    objs = [bytes([0xA2, i + 1, i + 1]) for i in range(n)] + [b"\x09"]
    buf = bytearray(b"bplist00")
    offs = []
    for ob in objs:
        offs.append(len(buf))
        buf += ob
    table = len(buf)
    for off in offs:
        buf += off.to_bytes(2, "big")
    buf += (
        bytes(6)
        + bytes([2, 1])
        + len(objs).to_bytes(8, "big")
        + bytes(8)
        + table.to_bytes(8, "big")
    )
    t0 = time.monotonic()
    p = parse_plist(bytes(buf))
    assert p.budget_exhausted and any(e.code == "budget_exhausted" for e in p.errors)
    assert time.monotonic() - t0 < 30


def test_unknown_input_is_not_parsed() -> None:
    assert parse(b"SQLite format 3\x00" + bytes(100)) is None
    assert parse(b"") is None


def test_window_is_bounded() -> None:
    s, e = window(10_000, 5000, 100_000)
    assert e - s <= BYTES_WINDOW_MAX and s % 16 == 0 and s <= 5000
    assert window(10, 3, 1) == (0, 10)
