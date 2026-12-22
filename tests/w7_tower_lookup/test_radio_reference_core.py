"""Gap 10 tower and BSSID reference lookup core: the synthetic oracle.

Fixture: tests/fixtures/synthetic_only/radio_reference (scripts/make_radio_reference.py) plus the
BT05 carrier records in sectors_harbour. `expected.json` is written by hand in the generator; the
lookup reads only the reference folder, the CSVs and the declarations.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from ryuzaki_core.ingest.device_records import read_device_log
from ryuzaki_core.radio_reference import (
    LoadedReference,
    ReferenceError,
    bssid_key,
    cell_key,
    finish,
    load_reference,
    lookup,
)
from ryuzaki_core.schemas.clocks import DeviceLogDeclaration
from ryuzaki_core.schemas.radio_reference import LookupDeclaration, LookupRow, ReferenceRecord
from ryuzaki_core.sectors import read_columns

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "tests" / "fixtures" / "synthetic_only"
RADIO = FIX / "radio_reference"
REF = RADIO / "reference" / "harbour-synthetic-v1"
DECL: dict[str, Any] = json.loads((RADIO / "declarations.json").read_text())
EXPECTED: dict[str, Any] = json.loads((RADIO / "expected.json").read_text())
SECTORS: dict[str, Any] = json.loads((FIX / "sectors_harbour" / "declarations.json").read_text())
CASE = "c" * 32


def _source(kind: str, ref: LoadedReference, **over: Any) -> list[LookupRow]:
    decl = LookupDeclaration.model_validate({**DECL["lookups"][kind], **over})
    if kind == "cell":
        x = SECTORS["exhibits"]["E1"]
        data = (FIX / "sectors_harbour" / x["filename"]).read_bytes()
    else:
        x = DECL["exhibits"]["E3"]
        data = (RADIO / x["filename"]).read_bytes()
    log = DeviceLogDeclaration.model_validate(x["declaration"])
    recs = read_device_log(
        data, log, case_id=CASE, file_id=decl.file_id, file_sha256="0" * 64, parse_revision="1" * 32
    ).records
    return lookup(
        ref=ref,
        source_index=0,
        decl=decl,
        log=log,
        records=recs,
        cells=read_columns(data, list(decl.key_columns)),
    )


def _by_id(rows: list[LookupRow]) -> dict[str, LookupRow]:
    return {r.ref.locator.native_record_id: r for r in rows}  # type: ignore[union-attr,misc]


@pytest.fixture(scope="module")
def ref() -> LoadedReference:
    return load_reference(REF)


def test_fixture_is_reproducible() -> None:
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "mk", ROOT / "scripts" / "make_radio_reference.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    for name, text in mod.build().items():
        assert (RADIO / name).read_text(encoding="utf-8") == text, name


def test_reference_provenance(ref: LoadedReference) -> None:
    p = ref.provenance
    assert (p.reference_id, p.revision, str(p.snapshot_date)) == (
        "harbour-synthetic",
        "v1",
        "2026-06-30",
    )
    assert p.synthetic is True and p.stale_after_days == 365
    assert p.data_sha256 == hashlib.sha256((REF / "reference.csv").read_bytes()).hexdigest()
    assert p.manifest_sha256 == hashlib.sha256((REF / "reference.json").read_bytes()).hexdigest()
    assert (p.n_records, p.n_cell, p.n_bssid) == (15, 10, 5)
    # Each record keeps its CSV line exactly as written.
    text = (REF / "reference.csv").read_text().splitlines()
    for rec, written in zip(ref.records, ref.lines, strict=True):
        assert text[rec.line - 1] == written


def test_cell_oracle(ref: LoadedReference) -> None:
    rows = _by_id(_source("cell", ref))
    want = EXPECTED["cell"]
    assert set(rows) == set(want)
    for rid, w in want.items():
        assert (rows[rid].state, rows[rid].event_time_status) == (w["state"], w["event_time"]), rid


def test_bssid_oracle(ref: LoadedReference) -> None:
    rows = _by_id(_source("bssid", ref))
    want = EXPECTED["bssid"]
    assert set(rows) == set(want)
    for rid, w in want.items():
        r = rows[rid]
        assert (r.state, list(r.conversions), r.event_time_status) == (
            w["state"],
            w["conversions"],
            w["event_time"],
        ), rid


def test_stale_reasons_and_linked_records(ref: LoadedReference) -> None:
    rows = {**_by_id(_source("cell", ref)), **_by_id(_source("bssid", ref))}
    for rid, reasons in EXPECTED["stale_reasons"].items():
        assert [list(link.stale_reasons) for link in rows[rid].links] == [reasons], rid
    for rid, ids in EXPECTED["linked_records"].items():
        assert [ref.records[link.record_index].record_id for link in rows[rid].links] == ids, rid
    # Conflicting records are all listed, and both keep their own source.
    c07 = [ref.records[link.record_index] for link in rows["C07"].links]
    assert {r.source for r in c07} == {"synthetic-survey-A", "synthetic-survey-B"}
    # Absent and key states link nothing.
    assert all(not rows[r].links for r in ("C16", "C26", "W05", "W06", "W07"))


def test_utc_date_basis_at_midnight(ref: LoadedReference) -> None:
    """C28 is 2025-07-01 00:30 London = 2025-06-30 23:30 UTC, the day before 2001/7 was first
    observed: the observed dates are UTC dates."""
    c28 = _by_id(_source("cell", ref))["C28"]
    assert c28.time_utc == ("2025-06-30 23:30:00",)
    assert c28.state == "stale"


def test_undeclared_zone_compares_only_the_snapshot_window(ref: LoadedReference) -> None:
    rows = _by_id(_source("cell", ref, time_zone=None))
    assert {r.event_time_status for r in rows.values()} <= {
        "time_zone_undeclared",
        "time_absent",
        "time_unreadable",
    }
    # C14 was stale only by its event time; C04 stays stale by the snapshot rule.
    assert rows["C14"].state == "known"
    assert rows["C04"].state == "stale"


def test_one_column_cell_key_and_invalid_parts() -> None:
    assert cell_key(["1001/2"]) == ("1001/2", False)
    assert cell_key(["1001", "2"]) == ("1001/2", False)
    assert cell_key(["1001", ""]) == (None, False)
    assert cell_key(["1001/2/3"]) == (None, True)
    assert cell_key(["1001"]) == (None, True)
    assert cell_key(["10/01", "2"]) == (None, True)
    # Exact as written: no trimming, no leading-zero repair.
    assert cell_key([" 1001", "2"]) == (" 1001/2", False)


def test_bssid_forms() -> None:
    assert bssid_key("02:11:22:33:44:55") == ("02:11:22:33:44:55", ())
    assert bssid_key("0A-1B-2C-3D-4E-5F") == (
        "0a:1b:2c:3d:4e:5f",
        ("bssid_separators_normalised", "bssid_lowercased"),
    )
    assert bssid_key("0211.2233.4455") == ("02:11:22:33:44:55", ("bssid_dotted_groups",))
    for bad in ("02:11:22:33:44", "02:11-22:33:44:55", " 02:11:22:33:44:55", "0211223344556"):
        assert bssid_key(bad) == (None, ())


def test_finish_reindexes_to_linked_records_in_line_order(ref: LoadedReference) -> None:
    rows, records = finish(ref, _source("bssid", ref))
    assert [r.record_id for r in records] == ["R-W01", "R-W02", "R-W03", "R-W04"]
    assert [r.line for r in records] == sorted(r.line for r in records)
    w03 = next(r for r in rows if r.ref.locator.native_record_id == "W03")  # type: ignore[union-attr]
    assert [records[link.record_index].record_id for link in w03.links] == ["R-W02", "R-W03"]


def _copy(tmp: Path) -> Path:
    out = tmp / "ref"
    shutil.copytree(REF, out)
    return out


def _rewrite(folder: Path, data: str, *, fix_hash: bool = True) -> None:
    (folder / "reference.csv").write_text(data, encoding="utf-8", newline="")
    if fix_hash:
        m = json.loads((folder / "reference.json").read_text())
        m["data_sha256"] = hashlib.sha256(data.encode("utf-8")).hexdigest()
        (folder / "reference.json").write_text(json.dumps(m))


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ("tamper", "data_changed"),
        ("bad_row", "rows_rejected"),
        ("dup_id", "rows_rejected"),
        ("after_snapshot", "rows_rejected"),
        ("header", "header_mismatch"),
        ("no_manifest", "reference_missing"),
        ("bad_manifest", "manifest_unreadable"),
    ],
)
def test_unusable_references_are_refused_whole(tmp_path: Path, change: str, code: str) -> None:
    folder = _copy(tmp_path)
    text = (folder / "reference.csv").read_text()
    lines = text.splitlines(keepends=True)
    if change == "tamper":
        _rewrite(folder, text.replace("800", "801", 1), fix_hash=False)
    elif change == "bad_row":
        _rewrite(
            folder, text + "R-X,bssid,02:00:00:00:00:77,91.0,-71.0,50,2025-01-01,2026-01-01,s\n"
        )
    elif change == "dup_id":
        _rewrite(folder, text + lines[1])
    elif change == "after_snapshot":
        _rewrite(folder, text + "R-X,cell,1/1,41.5,-71.0,50,2025-01-01,2026-07-01,s\n")
    elif change == "header":
        _rewrite(folder, "id" + text[len("record_id") :])
    elif change == "no_manifest":
        (folder / "reference.json").unlink()
    else:
        (folder / "reference.json").write_text('{"format": "radio-reference-v2"}')
    with pytest.raises(ReferenceError) as e:
        load_reference(folder)
    assert e.value.code == code
    if code == "rows_rejected":
        assert e.value.lines == (len(lines) + 1,)
        assert "R-X" not in e.value.message


def test_precision_not_stated_is_kept_as_not_stated(ref: LoadedReference) -> None:
    r: ReferenceRecord = next(x for x in ref.records if x.record_id == "R-C06")
    assert (r.precision_status, r.precision_m) == ("not_stated", None)
    assert _by_id(_source("cell", ref))["C12"].state == "known"


def test_deterministic(ref: LoadedReference) -> None:
    assert _source("cell", ref) == _source("cell", ref)


def test_import_script_installs_or_refuses(tmp_path: Path) -> None:
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "imp", ROOT / "scripts" / "import_radio_reference.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    args = ["--reference-id", "t", "--revision", "r1", "--snapshot-date", "2026-06-30"]
    args += ["--licence", "test licence"]
    out = tmp_path / "out"
    assert mod.main(["--source", str(REF / "reference.csv"), *args, "--out", str(out)]) == 0
    installed = load_reference(out)
    assert installed.provenance.synthetic is False
    assert (out / "reference.csv").read_bytes() == (REF / "reference.csv").read_bytes()
    bad = tmp_path / "bad.csv"
    bad.write_text(
        (REF / "reference.csv").read_text() + "x,cell,1/1,a,b,,2025-01-01,2025-01-02,s\n"
    )
    refused = tmp_path / "refused"
    assert mod.main(["--source", str(bad), *args, "--out", str(refused)]) == 1
    assert not refused.exists()
