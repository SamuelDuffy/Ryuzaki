"""ER03 core: the fragility plan contract and the two adapters (no API).

Fixture: tests/fixtures/synthetic_only/fragility (scripts/make_fragility_case.py). Its two plans
are written against exhibit ids; refs here are synthetic (the plane adapter reads no bytes).
"""

from __future__ import annotations

import copy
import importlib.util
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError
from textstyle_core.fragility import PlaneAdapter, TimelineAdapter, run_plan
from textstyle_core.schemas import EvidenceEvent
from textstyle_core.schemas.evidence import Timestamp
from textstyle_core.schemas.fragility import (
    ExcludeExhibit,
    FragilityPlan,
    FragilityRun,
    TimelineFragilityInput,
)

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "tests" / "fixtures" / "synthetic_only" / "fragility"
EXP: dict[str, Any] = json.loads((FIX / "expected.json").read_text())
CASE = "c" * 32


def _ref(file_id: str) -> dict[str, Any]:
    return {
        "case_id": CASE,
        "file_id": file_id,
        "file_sha256": EXP["images"][file_id]["sha256"],
        "parse_revision": "0" * 32,
        "locator": {"kind": "image"},
    }


def plan_body(name: str, refs: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    """A fixture plan as the API takes it (`input`, `tolerance`, `perturbations`)."""
    p = copy.deepcopy(EXP["plans"][name])
    refs = refs or {f: _ref(f) for f in p["views"]}
    return {
        "input": {
            "analysis": "plane_measurement",
            "measurement_id": p["measurement_id"],
            "views": [{"image": refs[f], "declaration": d} for f, d in p["views"].items()],
        },
        "tolerance": p["tolerance"],
        "perturbations": p["perturbations"],
    }


def _plan(name: str) -> FragilityPlan:
    return FragilityPlan(case_id=CASE, **plan_body(name))


def _adapter(plan: FragilityPlan) -> PlaneAdapter:
    dims = {f: (v["width"], v["height"]) for f, v in EXP["images"].items()}
    assert plan.input.analysis == "plane_measurement"
    return PlaneAdapter(input=plan.input, dimensions=dims)


def _run(name: str) -> dict[str, Any]:
    plan = _plan(name)
    base, outs = run_plan(plan, _adapter(plan))
    return {"base": base, "outs": {json.dumps(o.perturbation.model_dump()): o for o in outs}}


def _key(**p: Any) -> str:
    return json.dumps(p)


def test_one_dominant_view_is_named_when_excluding_it_moves_the_length() -> None:
    r = _run("driven_by_one_view")
    base = r["base"]
    assert base.status == "computed" and base.unit == "mm"
    assert [p.status for p in base.parts] == ["included"] * 3
    assert base.parts[0].weight_share is not None and base.parts[0].weight_share > 0.8
    assert sum(p.contribution for p in base.parts) == pytest.approx(base.value)
    out = r["outs"][_key(kind="exclude_exhibit", file_id="E1")]
    assert out.verdict == "beyond_tolerance"
    assert abs(out.change) > EXP["plans"]["driven_by_one_view"]["tolerance"]["absolute"]
    assert out.driver.file_id == "E1" and out.driver.basis == "excluded_input"
    assert out.outcome.reasons == ("view_excluded",)
    assert out.outcome.eligible[0].count == 2 and out.outcome.eligible[0].denominator == 3
    # The other views barely move it.
    for f in ("E2", "E3"):
        assert r["outs"][_key(kind="exclude_exhibit", file_id=f)].verdict == "within_tolerance"
    # Equal placement uncertainty takes E1's dominance away: E1 drove that change too.
    wide = r["outs"][_key(kind="placement_sigma", value_px=4.0, file_id="E1")]
    assert wide.verdict == "beyond_tolerance"
    assert wide.driver.file_id == "E1" and wide.driver.basis == "largest_part_change"
    # Without E1 the combined length is closer to the truth (the fixture's premise).
    truth = EXP["true_length"]
    assert abs(out.outcome.value - truth) < abs(base.value - truth)


def test_a_stable_fixture_stays_within_tolerance_under_every_perturbation() -> None:
    r = _run("stable")
    assert r["base"].status == "computed"
    assert abs(r["base"].value - EXP["true_length"]) < 5
    assert {o.verdict for o in r["outs"].values()} == {"within_tolerance"}
    excluded = r["outs"][_key(kind="exclude_control", file_id="E2", point_id="c5")]
    assert excluded.driver.point_id == "c5"
    assert excluded.outcome.eligible[1].count == 17  # 3 views x 6 controls, one left out


def test_runs_are_deterministic_and_bind_their_inputs() -> None:
    a, b = _run("stable"), _run("stable")
    assert a["base"] == b["base"] and a["outs"] == b["outs"]
    plan = _plan("stable")
    base, outs = run_plan(plan, _adapter(plan))
    run = FragilityRun(
        run_id="a" * 32,
        case_id=CASE,
        snapshot_id="b" * 32,
        plan_id=plan.plan_id(),
        plan=plan,
        adapter_revision=_adapter(plan).revision,
        created_at=datetime(2026, 12, 1, tzinfo=UTC),
        experimental=True,
        baseline=base,
        perturbations=outs,
        n_beyond_tolerance=0,
        n_status_changed=0,
    )
    assert FragilityRun.model_validate_json(run.model_dump_json()) == run
    with pytest.raises(ValidationError, match="planned perturbations"):
        FragilityRun.model_validate(run.model_dump() | {"perturbations": outs[:-1]})
    with pytest.raises(ValidationError, match="counts"):
        FragilityRun.model_validate(run.model_dump() | {"n_beyond_tolerance": 1})
    # A different config (another perturbation) has another digest.
    assert len({o.outcome.config_sha256 for o in outs}) == len(outs)


@pytest.mark.parametrize(
    ("edit", "message"),
    [
        (lambda b: b["perturbations"].append({"kind": "timezone", "timezone": "UTC"}), "supported"),
        (lambda b: b["perturbations"].append(b["perturbations"][0]), "twice"),
        (lambda b: b["tolerance"].update(unit="cm"), "unit"),
        (lambda b: b["input"]["views"][0]["declaration"].update(unit="cm"), "same unit"),
        (lambda b: b["input"].update(measurement_id="m9"), "declare the measurement"),
        (lambda b: b["input"]["views"][1].update(image=b["input"]["views"][0]["image"]), "differ"),
        (lambda b: b["input"]["views"][0]["image"].update(case_id="d" * 32), "another case"),
    ],
)
def test_plan_validation(edit: Any, message: str) -> None:
    body = plan_body("stable")
    edit(body)
    with pytest.raises(ValidationError, match=message):
        FragilityPlan(case_id=CASE, **body)


def _event(when: str | None) -> EvidenceEvent:
    """Only the time matters to the adapter (the API passes fully projected events)."""
    ts = (
        Timestamp(utc=datetime.fromisoformat(when), status="explicit")
        if when
        else Timestamp(utc=None, status="unknown", reason="absent")
    )
    return EvidenceEvent.model_construct(timestamp=ts)  # type: ignore[call-arg]


def test_timeline_adapter_peak_bucket_and_parts() -> None:
    d1, d2 = "2026-03-01T12:00:00+00:00", "2026-03-02T12:00:00+00:00"
    days = {"E1": [d1] * 5, "E2": [d1] + [d2] * 3}
    events = {f: [_event(t) for t in ts] for f, ts in days.items()}
    events["E2"].append(_event(None))
    inp = TimelineFragilityInput()
    plan = FragilityPlan(
        case_id=CASE,
        input=inp,
        tolerance={"absolute": 1, "unit": "records"},
        perturbations=(
            ExcludeExhibit(file_id="E1"),
            ExcludeExhibit(file_id="E2"),
            {"kind": "timezone", "timezone": "Pacific/Kiritimati"},
            {"kind": "timezone", "timezone": "Not/AZone"},
        ),
    )
    base, outs = run_plan(plan, TimelineAdapter(input=inp, events=events))
    assert base.value == 6 and base.detail == "2026-03-01"
    assert [(p.file_id, p.contribution) for p in base.parts] == [("E1", 5.0), ("E2", 1.0)]
    assert base.eligible[1].count == 9 and base.eligible[1].denominator == 10
    e1, e2, kiri, bad = outs
    assert e1.verdict == "beyond_tolerance" and e1.outcome.value == 3
    assert e1.driver is not None and e1.driver.file_id == "E1"
    assert e2.verdict == "within_tolerance" and e2.change == -1
    # 12:00 UTC is 02:00 next day at +14: both days shift, the peak count stays.
    assert kiri.verdict == "within_tolerance" and kiri.outcome.detail == "2026-03-02"
    assert bad.verdict == "status_changed" and bad.outcome.reasons == ("invalid_timezone",)


def test_fixture_is_fresh() -> None:
    spec = importlib.util.spec_from_file_location("mk", ROOT / "scripts" / "make_fragility_case.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    images, expected = mod.build()
    assert expected == EXP
    for name, data in images.items():
        assert (FIX / name).read_bytes() == data
