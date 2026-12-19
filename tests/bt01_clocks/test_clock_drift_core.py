"""BT01 follow-up: linear drift estimation and the drift model (experimental).

Fixture: tests/fixtures/synthetic_only/clocks_drift (scripts/make_clocks_drift.py): a door log
(reference) and a CCTV log 42.3 s slow and running slow by 150 ppm. `truth.json` is read here
only to check results.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import random
from pathlib import Path
from typing import Any

import pytest
from ryuzaki_core.clocks import Anchor, Reading, bounds, estimate_drift, fit
from ryuzaki_core.ingest.device_records import device_log_revision, read_device_log
from ryuzaki_core.schemas.clock_fit import ClockDeclarationBody, ClockFitPayload
from ryuzaki_core.schemas.clocks import (
    ClockAnchorDeclaration,
    ClockResetDeclaration,
    DeviceLogDeclaration,
    DeviceRecord,
    DeviceRecordRef,
)

ROOT = Path(__file__).resolve().parents[2]
DRIFT = ROOT / "tests" / "fixtures" / "synthetic_only" / "clocks_drift"
HARBOUR = ROOT / "tests" / "fixtures" / "synthetic_only" / "clocks_harbour"
DECL: dict[str, Any] = json.loads((DRIFT / "declarations.json").read_text())
TRUTH: dict[str, Any] = json.loads((DRIFT / "truth.json").read_text())
CASE = "c" * 32


def _records(fixture: Path, decl: dict[str, Any]) -> tuple[list[DeviceRecord], dict[str, Any]]:
    records: list[DeviceRecord] = []
    decls: dict[str, DeviceLogDeclaration] = {}
    for fid, x in decl["logs"].items():
        data = (fixture / x["filename"]).read_bytes()
        d = DeviceLogDeclaration(**x["declaration"])
        decls[fid] = d
        log = read_device_log(
            data,
            d,
            case_id=CASE,
            file_id=fid,
            file_sha256=hashlib.sha256(data).hexdigest(),
            parse_revision=device_log_revision("0" * 64),
        )
        records.extend(log.records)
    return records, decls


RECORDS, DECLS = _records(DRIFT, DECL)
BY_ROW = {(r.ref.file_id, r.ref.source_row): r.ref for r in RECORDS}


def _ref(x: dict[str, Any]) -> DeviceRecordRef:
    return BY_ROW[(x["file_id"], x["source_row"])]


def _anchors(key: str = "anchors", u: float | None = None) -> list[ClockAnchorDeclaration]:
    return [
        ClockAnchorDeclaration(
            anchor_id=a["anchor_id"],
            role=a["role"],
            uncertainty_s=DECL["anchor_uncertainty_s"] if u is None else u,
            records=tuple(_ref(r) for r in a["records"]),
        )
        for a in DECL[key]
    ]


def _fit(model: str = "drift", key: str = "anchors", **kw: Any) -> ClockFitPayload:
    return fit(
        RECORDS,
        DECLS,
        reference_file_id="E1",
        anchors=kw.pop("anchors", None) or _anchors(key),
        resets=(),
        targets=[_ref(t) for t in DECL["targets"]],
        model=model,  # type: ignore[arg-type]
        drift_ppm_max=kw.pop("drift_ppm_max", DECL["drift_ppm_max"] if model == "drift" else None),
        minimum_span_s=kw.pop("minimum_span_s", DECL["minimum_span_s"]),
    )


def _truth_ref_seconds(file_id: str, row: int) -> float:
    rec = next(r for r in TRUTH["records"] if r["file_id"] == file_id and r["source_row"] == row)
    # Reference seconds as written (since 2000-01-01): truth instant on the on-time door clock.
    door = next(r for r in RECORDS if r.ref.file_id == "E1" and r.native_seconds is not None)
    door_truth = next(
        r["t"] for r in TRUTH["records"] if r["file_id"] == "E1" and r["source_row"] == 2
    )
    assert door.ref.source_row == 2 and door.native_seconds is not None
    return float(door.native_seconds + (rec["t"] - int(door_truth)))


def test_committed_fixture_matches_its_generator() -> None:
    spec = importlib.util.spec_from_file_location("mk", ROOT / "scripts" / "make_clocks_drift.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    built = mod.build()
    assert sorted(built) == sorted(p.name for p in DRIFT.iterdir())
    for name, data in built.items():
        assert (DRIFT / name).read_bytes() == data, f"regenerate the fixture ({name})"


def test_offset_only_is_inconsistent_but_the_drift_estimate_finds_the_rate() -> None:
    p = _fit("offset")
    seg = next(s for s in p.segments if s.file_id == "E2")
    assert seg.status == "inconsistent_anchors"
    assert all(x.status == "inconsistent_anchors" for x in p.placements if x.role == "target")
    (d,) = p.drift
    assert d.status == "estimated" and d.reason is None
    assert d.anchor_ids == ("A1", "A2", "A3")  # held-out H1 never fitted
    assert d.rate_ppm is not None and d.rate_ppm_range is not None
    lo, hi = d.rate_ppm_range
    assert lo <= TRUTH["rate_ppm"] <= hi
    assert lo <= d.rate_ppm <= hi
    assert lo > 0  # the range excludes zero: the offset model does not fit
    assert hi - lo < 200  # six hours of anchors constrain the rate


def test_drift_model_places_targets_and_held_out_with_truth_inside() -> None:
    p = _fit("drift")
    assert p.model == "drift" and p.drift_ppm_max == DECL["drift_ppm_max"]
    assert "linear_drift_within_declared_bound" in p.limits
    seg = next(s for s in p.segments if s.file_id == "E2")
    assert seg.status == "bounded" and seg.offset_s is not None
    for x in p.placements:
        assert x.status == "bounded" and x.interval is not None
        t = _truth_ref_seconds(x.ref.file_id, x.ref.source_row)
        assert x.interval.lower_s <= t <= x.interval.upper_s
    (check,) = p.held_out_checks
    assert check.anchor_id == "H1" and check.status == "consistent"
    (o,) = p.order
    assert o.relation == "before"  # T1 is 4 s before T2 on every feasible clock


def test_drift_is_withheld_when_anchors_are_insufficient() -> None:
    short = _fit("drift", key="short_anchors")
    (d,) = short.drift
    assert d.status == "inconclusive" and d.reason == "anchor_span_too_short"
    assert d.rate_ppm is None and d.rate_ppm_range is None
    assert d.anchor_span_s is not None and d.anchor_span_s < DECL["minimum_span_s"]
    assert all(x.status == "insufficient_anchors" for x in short.placements)
    assert all(x.interval is None for x in short.placements)

    one = _fit("drift", anchors=_anchors()[:1])
    assert one.drift[0].reason == "too_few_anchors"
    assert all(x.status == "insufficient_anchors" for x in one.placements)

    wide = _fit("drift", key="anchors", anchors=_anchors(u=3000.0), minimum_span_s=60.0)
    assert wide.drift[0].reason == "rate_unconstrained"


def test_duplicate_and_contradictory_anchors_withhold_the_estimate() -> None:
    a = _anchors()
    dup = [a[0], a[1].model_copy(update={"anchor_id": "A1"}), a[2]]
    assert _fit("drift", anchors=dup).drift[0].reason == "ambiguous_anchors"
    e2 = [r for r in RECORDS if r.ref.file_id == "E2"]
    wrong = a[2].model_copy(update={"records": (a[2].records[0], e2[0].ref)})  # A3 -> A1's row
    bad = _fit("drift", anchors=[a[0], a[1], wrong], drift_ppm_max=10.0)
    assert bad.drift[0].reason == "inconsistent_anchors"


def test_drift_never_narrows_bounds_below_offset_only_on_drift_free_data() -> None:
    hdecl = json.loads((HARBOUR / "declarations.json").read_text())
    records, decls = _records(HARBOUR, hdecl)
    by_row = {(r.ref.file_id, r.ref.source_row): r.ref for r in records}
    anchors = [
        ClockAnchorDeclaration(
            anchor_id=a["anchor_id"],
            role=a["role"],
            uncertainty_s=hdecl["anchor_uncertainty_s"],
            records=tuple(by_row[(r["file_id"], r["source_row"])] for r in a["records"]),
        )
        for a in hdecl["anchors"]
    ]
    resets = [ClockResetDeclaration(**r) for r in hdecl["resets"]]
    targets = [by_row[(t["file_id"], t["source_row"])] for t in hdecl["targets"]]
    common: dict[str, Any] = {
        "reference_file_id": hdecl["reference_file_id"],
        "anchors": anchors,
        "resets": resets,
        "targets": targets,
        "minimum_span_s": 1.0,
    }
    off = fit(records, decls, model="offset", drift_ppm_max=None, **common)
    dr = fit(records, decls, model="drift", drift_ppm_max=200.0, **common)
    pairs = 0
    for a, b in zip(off.placements, dr.placements, strict=True):
        assert a.ref == b.ref
        if a.interval is None or b.interval is None:
            continue
        pairs += 1
        assert b.interval.lower_s <= a.interval.lower_s + 1e-6
        assert b.interval.upper_s >= a.interval.upper_s - 1e-6
    assert pairs >= 2
    for e in off.drift:  # drift-free data: zero rate stays inside any estimated range
        if e.rate_ppm_range is not None:
            assert e.rate_ppm_range[0] <= 0 <= e.rate_ppm_range[1]


def test_randomized_drift_truth_inside_estimates_and_bounds() -> None:
    rng = random.Random(20261219)
    checked = 0
    for _ in range(150):
        offset = rng.uniform(-300, 300)
        rate = rng.uniform(-150e-6, 150e-6)
        n = rng.randint(2, 5)
        radius = rng.choice([0.05, 0.5])
        unc = rng.uniform(0.0, 0.5)
        times = sorted(rng.uniform(0, 20_000) for _ in range(n))
        anchors = []
        for i, t in enumerate(times):
            native = t * (1 + rate) + offset + rng.uniform(-radius, radius)
            ref = t + rng.uniform(-unc, unc)
            anchors.append(Anchor(Reading(f"A{i}", "s", native, radius), ref, unc))
        d = estimate_drift(anchors, minimum_span=300.0)
        truth_slope = 1 / (1 + rate)
        if times[-1] - times[0] < 300.0:
            assert d.reason == "anchor_span_too_short"
            continue
        if d.reason == "rate_unconstrained":
            continue
        assert d.reason is None and d.slope_range is not None
        assert d.slope_range[0] - 1e-9 <= truth_slope <= d.slope_range[1] + 1e-9
        t = rng.uniform(0, 20_000)
        target = Reading("T", "s", t * (1 + rate) + offset, 0.0)
        b = bounds(anchors, target, drift_ppm=200.0, minimum_span=300.0)
        assert b.status == "bounded" and b.interval is not None
        assert b.interval[0] - 1e-6 <= t <= b.interval[1] + 1e-6
        checked += 1
    assert checked > 50


def test_declaration_body_is_per_device() -> None:
    a = _anchors()
    base: dict[str, Any] = {
        "device_file_id": "E2",
        "reference_file_id": "E1",
        "model": "drift",
        "drift_ppm_max": 300.0,
        "anchors": a,
        "targets": [_ref(t) for t in DECL["targets"]],
    }
    ClockDeclarationBody(**base)
    for bad in (
        {"reference_file_id": "E2"},
        {"drift_ppm_max": None},
        {"model": "offset"},
        {"targets": [a[0].records[0]]},
        {"resets": [{"file_id": "E1", "first_source_row": 3}]},
    ):
        with pytest.raises(ValueError):
            ClockDeclarationBody(**{**base, **bad})


def test_payload_holds_no_labels() -> None:
    text = _fit("drift").model_dump_json()
    for r in RECORDS:
        assert r.label is None or f'"{r.label}"' not in text
