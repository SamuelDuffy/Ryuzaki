"""BT01 clocks core: fixture, read-only ingestion, parity with the research proof, oracle.

The research proof (`experiments/forensic_research/clocks/proof.py`) is loaded read-only by
path inside this test only; product code never imports it.
"""

from __future__ import annotations

import csv
import hashlib
import importlib.util
import json
import random
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from textstyle_core.clocks import Anchor, Reading, bounds, order, reconcile
from textstyle_core.ingest.device_records import (
    DeviceLogError,
    device_log_revision,
    native_seconds,
    read_device_log,
)
from textstyle_core.schemas.clocks import (
    ClockAnchorDeclaration,
    ClockResetDeclaration,
    ClocksPayload,
    DeviceLogDeclaration,
    DeviceRecord,
    DeviceRecordRef,
)

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "tests" / "fixtures" / "synthetic_only" / "clocks_harbour"
PROOF_DIR = ROOT / "experiments" / "forensic_research" / "clocks"
DECL = json.loads((FIXTURE / "declarations.json").read_text())
TRUTH = json.loads((FIXTURE / "truth.json").read_text())
CASE = "c" * 32


def _load(path: Path, name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# -- fixture and ingestion ------------------------------------------------------------------


def test_committed_fixture_matches_its_generator() -> None:
    built = _load(ROOT / "scripts" / "make_clocks_harbour.py", "make_clocks_harbour").build()
    assert sorted(built) == sorted(p.name for p in FIXTURE.iterdir())
    for name, data in built.items():
        assert (FIXTURE / name).read_bytes() == data, f"regenerate the fixture ({name})"
    assert DECL["synthetic_only"] is True and TRUTH["synthetic_only"] is True


def _records(fixture: Path = FIXTURE) -> tuple[list[DeviceRecord], dict[str, DeviceLogDeclaration]]:
    records: list[DeviceRecord] = []
    decls: dict[str, DeviceLogDeclaration] = {}
    for fid, x in DECL["logs"].items():
        data = (fixture / x["filename"]).read_bytes()
        decl = DeviceLogDeclaration(**x["declaration"])
        decls[fid] = decl
        log = read_device_log(
            data,
            decl,
            case_id=CASE,
            file_id=fid,
            file_sha256=hashlib.sha256(data).hexdigest(),
            parse_revision=device_log_revision("0" * 64),
        )
        records.extend(log.records)
    return records, decls


def test_ingestion_preserves_locators_and_reads_only(tmp_path: Path) -> None:
    # Only the three CSVs are present: the import needs neither truth nor declarations files.
    for x in DECL["logs"].values():
        (tmp_path / x["filename"]).write_bytes((FIXTURE / x["filename"]).read_bytes())
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    records, decls = _records(tmp_path)
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == before
    for fid, x in DECL["logs"].items():
        lines = (tmp_path / x["filename"]).read_text().splitlines()
        header = next(csv.reader([lines[0]]))
        col = header.index(decls[fid].time_column)
        mine = [r for r in records if r.ref.file_id == fid]
        assert len(mine) == len(lines) - 1
        for r in mine:
            cell = next(csv.reader([lines[r.ref.source_row - 1]]))
            assert r.ref.native_time == cell[col]
            assert r.ref.native_record_id == cell[header.index(decls[fid].record_id_column or "")]
    by_status = {r.native_time_status for r in records}
    assert by_status == {"read", "absent", "unreadable"}
    absent = [r for r in records if r.native_time_status == "absent"]
    unreadable = [r for r in records if r.native_time_status == "unreadable"]
    assert [r.ref.file_id for r in absent] == ["E8"] and absent[0].native_seconds is None
    assert [r.ref.file_id for r in unreadable] == ["E9"]
    assert unreadable[0].ref.native_time == "14/03/2026 2?:??:??"


def test_native_time_formats_are_exact() -> None:
    assert native_seconds("2000-01-01 00:00:01.5", "iso_local") == 1.5
    assert native_seconds("2000-01-01T00:01:00", "iso_local") == 60.0
    assert native_seconds("02/01/2000 00:00:00", "dmy_local") == 86400.0
    assert native_seconds("612.97", "seconds") == 612.97
    for bad, fmt in [
        (" 612.97", "seconds"),
        ("2000-01-01 00:00:01+00:00", "iso_local"),
        ("31/02/2026 00:00:00", "dmy_local"),
        ("2000-01-01 00:00", "iso_local"),
    ]:
        assert native_seconds(bad, fmt) is None  # type: ignore[arg-type]


def test_declaration_must_match_the_header() -> None:
    data = (FIXTURE / "E9-door-access.csv").read_bytes()
    decl = DeviceLogDeclaration(**{**DECL["logs"]["E9"]["declaration"], "time_column": "When"})
    with pytest.raises(DeviceLogError) as e:
        read_device_log(
            data, decl, case_id=CASE, file_id="E9", file_sha256="0" * 64, parse_revision="0" * 32
        )
    assert e.value.code == "declaration_mismatch"


def test_multiline_cells_keep_the_starting_line() -> None:
    data = b'id,label,t\n1,"two\nlines",5.0\n\n2,x,6.0\n'
    decl = DeviceLogDeclaration(
        device_kind="other_device_log",
        time_column="t",
        record_id_column="id",
        label_column="label",
        time_format="seconds",
        resolution_s=0.1,
        rounding="nearest",
    )
    log = read_device_log(
        data, decl, case_id=CASE, file_id="E1", file_sha256="0" * 64, parse_revision="0" * 32
    )
    assert [r.ref.source_row for r in log.records] == [2, 5]


# -- parity with the research proof ---------------------------------------------------------


def _proof() -> ModuleType:
    return _load(PROOF_DIR / "proof.py", "bt01_research_proof")


def _demo_with(bounds_fn: Any, order_fn: Any, reading: Any, anchor: Any) -> dict[str, Any]:
    """The proof's `demo()` inputs, run through the given implementation."""
    models = {"cctv": (4.0, 1.0004), "alarm": (-11.0, 0.9997), "door": (20.0, 1.0)}

    def read(source: str, name: str, truth: float) -> Any:
        offset, slope = models[source]
        return reading(name, source, round((truth - offset) / slope, 2), 0.005)

    holds, results = {}, {}
    for source in models:
        anchors = [
            anchor(read(source, name, truth), truth + error, 0.04)
            for name, truth, error in (
                ("sync-start", 100.0, 0.02),
                ("sync-end", 300.0, -0.02),
                ("held-out", 185.0, 0.03),
            )
        ]
        holds[source] = bounds_fn(anchors, read(source, "held-out", 185.0), drift_ppm=850)
        results[source] = bounds_fn(
            anchors,
            read(source, "case-event", {"cctv": 240.0, "alarm": 240.03, "door": 241.0}[source]),
            holdout_ids=("held-out",),
            drift_ppm=850,
        )
    reset = bounds_fn([], reading("case-event", "cctv-after-reset", 1.0))
    return {"holds": holds, "results": results, "reset": reset, "order": order_fn}


def _as_dict(b: Any) -> dict[str, Any]:
    if isinstance(b, dict):
        return b
    return {
        "status": b.status,
        "anchors": list(b.anchors),
        "interval": None if b.interval is None else list(b.interval),
    }


def test_port_reproduces_the_proof_results_json() -> None:
    expected = json.loads((PROOF_DIR / "results.json").read_text())
    mine = _demo_with(bounds, order, Reading, Anchor)
    for source, row in expected["events"].items():
        got = _as_dict(mine["results"][source])
        assert got["status"] == row["status"]
        assert got["anchors"] == row["anchors"]
        assert got["interval"] == pytest.approx(row["interval"], abs=1e-9)
    for source, covered in expected["held_out_truth_covered"].items():
        lo, hi = mine["holds"][source].interval
        assert (lo <= 185.0 <= hi) is covered
    iv = {s: mine["results"][s].interval for s in mine["results"]}
    assert order(iv["cctv"], iv["alarm"]) == expected["cctv_vs_alarm"]
    assert order(iv["cctv"], iv["door"]) == expected["cctv_vs_door"]
    assert mine["reset"].status == expected["unanchored_reset"]


def test_port_matches_the_live_proof_exactly() -> None:
    proof = _proof()
    theirs = _demo_with(proof.bounds, proof.order, proof.Reading, proof.Anchor)
    mine = _demo_with(bounds, order, Reading, Anchor)
    for part in ("holds", "results"):
        for source in theirs[part]:
            assert _as_dict(mine[part][source]) == theirs[part][source]
    assert _as_dict(mine["reset"]) == theirs["reset"]
    # The proof's own unit cases, through both implementations.
    for impl_bounds, impl_reading, impl_anchor in (
        (proof.bounds, proof.Reading, proof.Anchor),
        (bounds, Reading, Anchor),
    ):
        a = [
            impl_anchor(impl_reading("a", "x", 10), 12, 0),
            impl_anchor(impl_reading("b", "x", 20), 22, 0),
        ]
        target = impl_reading("target", "x", 15)
        extra = [impl_anchor(target, 1000, 0), impl_anchor(impl_reading("h", "x", 25), 500, 0)]
        assert _as_dict(impl_bounds(a, target))["interval"] == [17, 17]
        assert _as_dict(impl_bounds(a + extra, target, holdout_ids=("h",))) == _as_dict(
            impl_bounds(a, target)
        )
        bad = [a[0], impl_anchor(impl_reading("b", "x", 20), 23, 0)]
        e = impl_reading("e", "x", 15)
        assert _as_dict(impl_bounds(bad, e))["status"] == "inconsistent_anchors"
        assert _as_dict(impl_bounds(bad, impl_reading("e", "reset", 15)))["status"] == (
            "insufficient_anchors"
        )
        assert _as_dict(impl_bounds(bad + bad, e))["status"] == "ambiguous_anchors"
        assert _as_dict(impl_bounds(bad, e, drift_ppm=100))["status"] == "insufficient_anchors"


# -- the staged oracle ----------------------------------------------------------------------


def _refs(records: list[DeviceRecord]) -> dict[tuple[str, int], DeviceRecordRef]:
    return {(r.ref.file_id, r.ref.source_row): r.ref for r in records}


def _anchors(
    refs: dict[tuple[str, int], DeviceRecordRef], *, extra: list[dict[str, Any]] | None = None
) -> list[ClockAnchorDeclaration]:
    out = []
    for a in DECL["anchors"] + (extra or []):
        out.append(
            ClockAnchorDeclaration(
                anchor_id=a["anchor_id"],
                role=a["role"],
                uncertainty_s=a.get("uncertainty_s", DECL["anchor_uncertainty_s"]),
                records=tuple(refs[(r["file_id"], r["source_row"])] for r in a["records"]),
            )
        )
    return out


def _run(anchors: list[ClockAnchorDeclaration] | None = None) -> ClocksPayload:
    records, decls = _records()
    refs = _refs(records)
    return reconcile(
        records,
        decls,
        reference_file_id=DECL["reference_file_id"],
        anchors=_anchors(refs) if anchors is None else anchors,
        resets=[ClockResetDeclaration(**r) for r in DECL["resets"]],
        targets=[refs[(t["file_id"], t["source_row"])] for t in DECL["targets"]],
    )


def _truth_of(ref: DeviceRecordRef) -> float:
    for e in TRUTH["events"].values():
        loc = e["records"].get(ref.file_id)
        if loc and loc["source_row"] == ref.source_row:
            return float(e["reference_native_s"])
    raise AssertionError("record not in the staged truth")


def test_held_out_and_target_truth_inside_the_reported_bounds() -> None:
    payload = _run()
    placed = [p for p in payload.placements if p.interval is not None]
    assert {p.role for p in placed} == {"target", "held_out"}
    for p in placed:
        assert p.interval is not None
        assert p.interval.lower_s <= _truth_of(p.ref) <= p.interval.upper_s
        assert "H1" not in p.anchor_ids
    assert [c.status for c in payload.held_out_checks] == ["consistent", "consistent"]
    for p in payload.placements:
        if p.role == "held_out":
            assert p.excluded_anchor_ids == ("H1",)


def test_order_definite_only_when_truth_separates_and_ambiguous_pair() -> None:
    payload = _run()
    rel = {(o.left.file_id, o.right.file_id, o.right.source_row): o.relation for o in payload.order}
    assert rel[("E7", "E8", 7)] == "ambiguous"  # 0.3 s apart in truth
    assert rel[("E7", "E9", 7)] == "before"
    assert rel[("E8", "E9", 7)] == "before"
    assert rel[("E7", "E7", 13)] == "unavailable"  # after the reset


def test_reset_segment_without_anchors_is_insufficient() -> None:
    payload = _run()
    seg = {(s.file_id, s.segment): s for s in payload.segments}
    assert seg[("E7", 1)].status == "insufficient_anchors"
    assert seg[("E7", 1)].first_source_row == DECL["resets"][0]["first_source_row"]
    assert seg[("E7", 0)].status == "bounded" and seg[("E9", 0)].status == "reference"
    after = [p for p in payload.placements if p.ref.source_row == 13 and p.ref.file_id == "E7"]
    assert after[0].status == "insufficient_anchors" and after[0].interval is None
    # Offset truth (reference minus native) lies in the reported offset interval.
    lo, hi = seg[("E7", 0)].offset_s or (0, 0)
    assert lo <= TRUTH["clocks"]["E9"]["offset_s"] - TRUTH["clocks"]["E7"]["offset_s"] <= hi


def test_ambiguous_match_and_duplicate_anchor_ids_abstain() -> None:
    records, _ = _records()
    refs = _refs(records)
    echo = DECL["ambiguous_match"]["extra_record"]
    a1 = next(a for a in DECL["anchors"] if a["anchor_id"] == "A1")
    two_rows = [
        {**a, "records": [*a["records"], echo]} if a["anchor_id"] == "A1" else a
        for a in DECL["anchors"]
    ]
    ambiguous = _run([*_anchors_from(two_rows, refs)])
    seg = {(s.file_id, s.segment): s.status for s in ambiguous.segments}
    assert seg[("E7", 0)] == "ambiguous_anchors" and seg[("E8", 0)] == "bounded"
    dup = _run([*_anchors(refs), *_anchors_from([{**a1, "role": "fit"}], refs)])
    seg = {(s.file_id, s.segment): s.status for s in dup.segments}
    assert seg[("E7", 0)] == seg[("E8", 0)] == "ambiguous_anchors"
    assert all(p.interval is None for p in dup.placements if p.ref.file_id != "E9")
    assert {o.relation for o in dup.order} == {"unavailable"}


def _anchors_from(
    rows: list[dict[str, Any]], refs: dict[tuple[str, int], DeviceRecordRef]
) -> list[ClockAnchorDeclaration]:
    return [
        ClockAnchorDeclaration(
            anchor_id=a["anchor_id"],
            role=a["role"],
            uncertainty_s=DECL["anchor_uncertainty_s"],
            records=tuple(refs[(r["file_id"], r["source_row"])] for r in a["records"]),
        )
        for a in rows
    ]


def test_contradictory_anchors_are_inconsistent() -> None:
    records, _ = _records()
    refs = _refs(records)
    # Pair A2's door record with H1's CCTV record: the two anchors now need offsets ~115 s apart.
    rows = [dict(a) for a in DECL["anchors"] if a["role"] == "fit"]
    h1_cctv = next(r for r in DECL["anchors"][2]["records"] if r["file_id"] == "E7")
    rows[1] = {
        **rows[1],
        "records": [r if r["file_id"] != "E7" else h1_cctv for r in rows[1]["records"]],
    }
    payload = _run(_anchors_from(rows, refs))
    seg = {(s.file_id, s.segment): s.status for s in payload.segments}
    assert seg[("E7", 0)] == "inconsistent_anchors" and seg[("E8", 0)] == "bounded"


def test_target_inside_an_anchor_is_excluded_from_its_own_fit() -> None:
    records, decls = _records()
    refs = _refs(records)
    target = refs[(DECL["targets"][0]["file_id"], DECL["targets"][0]["source_row"])]
    door = refs[("E9", 2)]  # an unrelated door row, matched wrongly on purpose
    anchors = [
        *_anchors(refs),
        ClockAnchorDeclaration(anchor_id="WRONG", records=(door, target), uncertainty_s=0.0),
    ]
    resets = [ClockResetDeclaration(**r) for r in DECL["resets"]]
    with_wrong = reconcile(
        records, decls, reference_file_id="E9", anchors=anchors, resets=resets, targets=[target]
    )
    p = with_wrong.placements[0]
    assert "WRONG" in p.excluded_anchor_ids and "WRONG" not in p.anchor_ids
    assert p.interval == _run().placements[0].interval


def test_definite_order_never_contradicts_a_feasible_clock() -> None:
    """Randomized offset-only scenarios: whenever some pair of feasible offsets (and readings
    within their radius) puts the events in the other order, the result is not definite."""
    rng = random.Random(7)
    for _ in range(200):
        anchors_a, anchors_b = [], []
        off_a, off_b = rng.uniform(-50, 50), rng.uniform(-50, 50)
        for i in range(rng.randint(2, 4)):
            t = rng.uniform(0, 100)
            r = rng.uniform(0, 1)
            anchors_a.append(Anchor(Reading(f"a{i}", "A", t - off_a, 0.05), t, r))
            anchors_b.append(Anchor(Reading(f"a{i}", "B", t - off_b, 0.05), t, r))
        ta, tb = rng.uniform(0, 100), rng.uniform(0, 100)
        ea, eb = Reading("x", "A", ta - off_a, 0.05), Reading("y", "B", tb - off_b, 0.05)
        ba, bb = bounds(anchors_a, ea), bounds(anchors_b, eb)
        assert ba.interval is not None and bb.interval is not None
        assert ba.interval[0] - 1e-6 <= ta <= ba.interval[1] + 1e-6
        rel = order(ba.interval, bb.interval)

        def feasible(anchors: list[Anchor], event: Reading) -> list[float]:
            lo = max(a.reference - a.radius - a.reading.native - a.reading.radius for a in anchors)
            hi = min(a.reference + a.radius - a.reading.native + a.reading.radius for a in anchors)
            return [
                b + event.native + s * event.radius
                for b in (lo, (lo + hi) / 2, hi)
                for s in (-1, 0, 1)
            ]

        times_a, times_b = feasible(anchors_a, ea), feasible(anchors_b, eb)
        if any(x >= y for x in times_a for y in times_b):
            assert rel != "before"
        if any(x <= y for x in times_a for y in times_b):
            assert rel != "after"


def test_payload_holds_no_labels() -> None:
    records, _ = _records()
    labels = {r.label for r in records if r.label}
    blob = _run().model_dump_json()
    assert not any(f'"{label}"' in blob for label in labels)
