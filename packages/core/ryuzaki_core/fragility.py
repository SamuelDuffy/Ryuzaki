"""Evidence fragility (ER03): re-run a deterministic analysis under a frozen perturbation plan.

`run_plan` evaluates the baseline and then each declared perturbation through one
`FragilityAdapter`, and compares each outcome with the baseline against the declared
tolerance. Adapters here are pure: the API loads the case data (image dimensions, projected
events) and hands it in, so the same plan on the same snapshot always gives the same run.

- `PlaneAdapter` (BT04, experimental): each view is measured with `measure_plane`; the views
  that measured the length are combined by inverse-variance weighting (weights 1/u², u the
  view's standard uncertainty). The combined standard uncertainty 1/sqrt(sum w) treats the
  views as independent, which they are not when they share controls or an examiner; it is
  reported for reading the spread, not as a calibrated interval.
- `TimelineAdapter` (Phase 02): `aggregate` over the scoped events; the quantity is the
  counted records or the largest bucket count; each exhibit's part is its own records in the
  counted range or in that bucket.

No message text is read or produced: events are metadata, plane points are pixel coordinates.
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from .photogrammetry import PHOTOGRAMMETRY_REVISION, MeasureError, measure_plane
from .schemas.evidence import CoverageCount, EvidenceEvent, canonical_json, exhibit_number
from .schemas.fragility import (
    AnalysisOutcome,
    ExcludeControl,
    ExcludeExhibit,
    FragilityDriver,
    FragilityPlan,
    OutcomePart,
    OutcomeReason,
    Perturbation,
    PerturbationOutcome,
    PlaneFragilityInput,
    SetIncludeAssumed,
    SetPlacementSigma,
    SetTimezone,
    TimelineFragilityInput,
    Verdict,
)
from .timeline import TIMELINE_REVISION, TimezoneError, TooManyBuckets, aggregate

FRAGILITY_REVISION = "1"
_EPS = 1e-9


def sha256_hex_of(obj: object) -> str:
    return hashlib.sha256(canonical_json(obj).encode()).hexdigest()


class FragilityAdapter(Protocol):
    """A reproducible analysis: one quantity from a fixed input and at most one perturbation."""

    @property
    def analysis(self) -> str: ...
    @property
    def revision(self) -> str: ...
    @property
    def experimental(self) -> bool: ...

    def evaluate(self, perturbation: Perturbation | None) -> AnalysisOutcome: ...


# -- plane measurement (BT04) -----------------------------------------------------------------


@dataclass(frozen=True)
class PlaneAdapter:
    input: PlaneFragilityInput
    dimensions: Mapping[str, tuple[int, int]]
    """Image width and height per view exhibit (from the case manifest)."""
    analysis: str = "plane_measurement"
    experimental: bool = True

    @property
    def revision(self) -> str:
        return (
            f"fragility-{FRAGILITY_REVISION}/plane-ivw-1/photogrammetry-{PHOTOGRAMMETRY_REVISION}"
        )

    def evaluate(self, perturbation: Perturbation | None) -> AnalysisOutcome:
        unit = self.input.unit
        parts: list[OutcomePart] = []
        estimates: list[tuple[int, float, float]] = []  # part index, length, u
        evaluated: list[object] = []
        for view in self.input.views:
            fid = view.image.file_id
            if isinstance(perturbation, ExcludeExhibit) and perturbation.file_id == fid:
                parts.append(OutcomePart(file_id=fid, status="excluded"))
                evaluated.append({"file_id": fid, "excluded": True})
                continue
            decl = view.declaration
            if isinstance(perturbation, ExcludeControl) and perturbation.file_id == fid:
                decl = decl.model_copy(
                    update={
                        "controls": tuple(
                            c for c in decl.controls if c.point_id != perturbation.point_id
                        )
                    }
                )
            if isinstance(perturbation, SetPlacementSigma) and perturbation.file_id in (None, fid):
                decl = decl.model_copy(update={"placement_sigma_px": perturbation.value_px})
            evaluated.append(
                {"image": view.image.model_dump(mode="json"), "decl": decl.model_dump(mode="json")}
            )
            controls = CoverageCount(name="controls", count=len(decl.controls), unit="points")
            width, height = self.dimensions[fid]
            try:
                payload = measure_plane(decl, view.image, width, height)
            except MeasureError as e:
                parts.append(
                    OutcomePart(
                        file_id=fid, status="abstained", reasons=(e.code,), eligible=(controls,)
                    )
                )
                continue
            length = next(
                m for m in payload.measurements if m.measurement_id == self.input.measurement_id
            )
            if length.estimate is None or length.estimate.standard_uncertainty <= 0:
                why: tuple[str, ...] = tuple(length.reasons) or ("no_estimate",)
                parts.append(
                    OutcomePart(file_id=fid, status="abstained", reasons=why, eligible=(controls,))
                )
                continue
            est = length.estimate
            estimates.append((len(parts), est.length, est.standard_uncertainty))
            parts.append(
                OutcomePart(
                    file_id=fid,
                    status="included",
                    value=est.length,
                    standard_uncertainty=est.standard_uncertainty,
                    eligible=(controls,),
                )
            )
        reasons: list[OutcomeReason] = []
        if any(p.status == "excluded" for p in parts):
            reasons.append("view_excluded")
        if any(p.status == "abstained" for p in parts):
            reasons.append("view_abstained")
        value = u = None
        if estimates:
            w = [1.0 / (s * s) for _, _, s in estimates]
            total = sum(w)
            value = sum(wi * x for wi, (_, x, _) in zip(w, estimates, strict=True)) / total
            u = 1.0 / math.sqrt(total)
            for wi, (i, x, _) in zip(w, estimates, strict=True):
                parts[i] = parts[i].model_copy(
                    update={"weight_share": wi / total, "contribution": wi / total * x}
                )
        else:
            reasons.append("no_view_measured")
        n_views = len(self.input.views)
        eligible = (
            CoverageCount(
                name="views_measured",
                count=len(estimates),
                unit="views",
                denominator=n_views,
                denominator_name="views_declared",
            ),
            CoverageCount(
                name="controls_used",
                count=sum(p.eligible[0].count for p in parts if p.status == "included"),
                unit="points",
            ),
        )
        return AnalysisOutcome(
            status="computed" if value is not None else "abstained",
            reasons=tuple(sorted(set(reasons))),
            value=value,
            standard_uncertainty=u,
            unit=unit,
            eligible=eligible,
            parts=tuple(parts),
            analysis_version=self.revision,
            config_sha256=sha256_hex_of(
                {"measurement_id": self.input.measurement_id, "views": evaluated}
            ),
        )


# -- timeline counts (Phase 02) ---------------------------------------------------------------


@dataclass(frozen=True)
class TimelineAdapter:
    input: TimelineFragilityInput
    events: Mapping[str, Sequence[EvidenceEvent]]
    """Readable exhibits in scope and their events (already limited to the account scope)."""
    unavailable: tuple[str, ...] = ()
    """Exhibits in scope that could not be read (the outcome says so)."""
    projection_version: str = ""
    analysis: str = "timeline_counts"
    experimental: bool = False

    @property
    def revision(self) -> str:
        return (
            f"fragility-{FRAGILITY_REVISION}/timeline-{TIMELINE_REVISION}/{self.projection_version}"
        )

    def evaluate(self, perturbation: Perturbation | None) -> AnalysisOutcome:
        inp = self.input
        tz, include = inp.timezone, inp.include_assumed
        if isinstance(perturbation, SetTimezone):
            tz = perturbation.timezone
        if isinstance(perturbation, SetIncludeAssumed):
            include = perturbation.value
        excluded = perturbation.file_id if isinstance(perturbation, ExcludeExhibit) else None
        kept = {f: ev for f, ev in self.events.items() if f != excluded}
        config = {
            "quantity": inp.quantity,
            "files": sorted(kept),
            "accounts": list(inp.account_refs),
            "start": inp.start.isoformat() if inp.start else None,
            "end": inp.end.isoformat() if inp.end else None,
            "timezone": tz,
            "granularity": inp.granularity,
            "include_assumed": include,
        }
        base: dict[str, object] = {
            "unit": "records",
            "analysis_version": self.revision,
            "config_sha256": sha256_hex_of(config),
        }
        reasons: list[OutcomeReason] = ["source_unavailable"] if self.unavailable else []
        all_events = [e for ev in kept.values() for e in ev]
        try:
            payload = aggregate(
                all_events,
                timezone=tz,
                granularity=inp.granularity,
                include_assumed=include,
                start=inp.start,
                end=inp.end,
            )
        except (TimezoneError, TooManyBuckets) as e:
            code: OutcomeReason = (
                "invalid_timezone" if isinstance(e, TimezoneError) else "too_many_buckets"
            )
            return AnalysisOutcome(
                status="abstained",
                reasons=tuple(sorted({*reasons, code})),
                eligible=(),
                parts=self._parts(kept, excluded, None, None, include),
                **base,
            )
        counted = payload.status_counts.n_counted
        lo, hi, detail = payload.range_start_utc, payload.range_end_utc, None
        value: float | None = float(counted)
        if inp.quantity == "peak_bucket_count":
            peak = max(payload.buckets, key=lambda b: (b.count, -b.index), default=None)
            if peak is None or peak.count == 0:
                value = None
            else:
                value, lo, hi, detail = (
                    float(peak.count),
                    peak.start_utc,
                    peak.end_utc,
                    peak.local_label,
                )
        if counted == 0:
            value = None
            reasons.append("no_dated_record")
        parts = self._parts(kept, excluded, lo, hi, include)
        eligible = (
            CoverageCount(name="records_in_scope", count=len(all_events), unit="records"),
            CoverageCount(
                name="records_counted",
                count=counted,
                unit="records",
                denominator=len(all_events),
                denominator_name="records_in_scope",
            ),
            CoverageCount(
                name="exhibits_contributing",
                count=sum(p.status == "included" and p.contribution > 0 for p in parts),
                unit="exhibits",
                denominator=len(self.events) + len(self.unavailable),
                denominator_name="exhibits_in_scope",
            ),
        )
        return AnalysisOutcome(
            status="computed" if value is not None else "abstained",
            reasons=tuple(sorted(set(reasons))),
            value=value,
            detail=detail,
            eligible=eligible,
            parts=parts,
            **base,
        )

    def _parts(
        self,
        kept: Mapping[str, Sequence[EvidenceEvent]],
        excluded: str | None,
        lo: datetime | None,
        hi: datetime | None,
        include: bool,
    ) -> tuple[OutcomePart, ...]:
        statuses = ("explicit", "assumed") if include else ("explicit",)
        out: list[OutcomePart] = []
        for fid in sorted([*self.events, *self.unavailable], key=exhibit_number):
            if fid == excluded:
                out.append(OutcomePart(file_id=fid, status="excluded"))
            elif fid not in kept:
                out.append(
                    OutcomePart(file_id=fid, status="abstained", reasons=("source_unavailable",))
                )
            else:
                ev = kept[fid]
                n = 0
                if lo is not None and hi is not None:
                    n = sum(
                        e.timestamp.status in statuses
                        and e.timestamp.utc is not None
                        and lo <= e.timestamp.utc < hi
                        for e in ev
                    )
                out.append(
                    OutcomePart(
                        file_id=fid,
                        status="included",
                        value=float(n),
                        contribution=float(n),
                        eligible=(CoverageCount(name="records", count=len(ev), unit="records"),),
                    )
                )
        return tuple(out)


# -- comparison -------------------------------------------------------------------------------


def _driver(
    p: Perturbation,
    base: AnalysisOutcome,
    out: AnalysisOutcome,
    verdict: Verdict,
    same_source: Callable[[str], tuple[str, ...]],
) -> FragilityDriver | None:
    """The excluded input; for a parameter change that moved the result (beyond tolerance or
    across abstention), the exhibit whose part moved most. None otherwise."""
    if isinstance(p, ExcludeExhibit | ExcludeControl):
        point = p.point_id if isinstance(p, ExcludeControl) else None
        return FragilityDriver(
            file_id=p.file_id,
            point_id=point,
            basis="excluded_input",
            same_source_as=same_source(p.file_id),
        )
    if verdict not in ("beyond_tolerance", "status_changed"):
        return None
    before = {x.file_id: x for x in base.parts}
    best: tuple[float, str] | None = None
    for x in out.parts:
        b = before.get(x.file_id)
        moved = abs(x.contribution - (b.contribution if b else 0.0))
        if b is not None and b.status != x.status:
            moved = max(moved, abs(b.contribution) + _EPS)
        if moved > _EPS and (best is None or moved > best[0]):
            best = (moved, x.file_id)
    if best is None:
        return None
    return FragilityDriver(
        file_id=best[1], basis="largest_part_change", same_source_as=same_source(best[1])
    )


def compare(
    p: Perturbation,
    base: AnalysisOutcome,
    out: AnalysisOutcome,
    tolerance: float,
    same_source: Callable[[str], tuple[str, ...]],
) -> PerturbationOutcome:
    change: float | None = None
    verdict: Verdict
    if base.value is not None and out.value is not None:
        change = out.value - base.value
        verdict = "beyond_tolerance" if abs(change) > tolerance + _EPS else "within_tolerance"
    elif base.value is None and out.value is None:
        verdict = "not_comparable"
    else:
        verdict = "status_changed"
    return PerturbationOutcome(
        perturbation=p,
        outcome=out,
        change=change,
        verdict=verdict,
        driver=_driver(p, base, out, verdict, same_source),
    )


def run_plan(
    plan: FragilityPlan,
    adapter: FragilityAdapter,
    same_source: Callable[[str], tuple[str, ...]] = lambda _f: (),
) -> tuple[AnalysisOutcome, tuple[PerturbationOutcome, ...]]:
    """The baseline, then every planned perturbation in plan order."""
    base = adapter.evaluate(None)
    outs = tuple(
        compare(p, base, adapter.evaluate(p), plan.tolerance.absolute, same_source)
        for p in plan.perturbations
    )
    return base, outs
