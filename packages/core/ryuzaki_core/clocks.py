"""Cross-device clock reconciliation (BT01, experimental).

`bounds` and `order` port the feasibility method of the research proof
(`experiments/forensic_research/clocks/proof.py`); a parity test checks that they reproduce
its outputs. For a positive affine slope, each anchor gives two linear inequalities requiring
the mapped native interval to meet the reference interval; the target's lower and upper limits
are optimized over every feasible map. Offset-only is the default (slope exactly 1). Drift
needs at least two anchors spanning `minimum_span` native seconds and a declared bound in ppm;
the product route keeps it off in this slice.

`reconcile` is the product layer: it turns examiner-declared anchors, resets and targets over
`DeviceRecord`s into a `ClocksPayload`. Every interval names the anchors it used and the
records behind them. Nothing is matched, detected or inferred automatically.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta
from itertools import combinations
from math import isfinite
from typing import Any

from scipy.optimize import linprog  # type: ignore[import-untyped]

from .ingest.device_records import NATIVE_EPOCH
from .schemas.clocks import (
    ClockAnchorDeclaration,
    ClockInterval,
    ClockOrder,
    ClockPlacement,
    ClockReference,
    ClockResetDeclaration,
    ClockSegment,
    ClocksPayload,
    DeviceLogDeclaration,
    DeviceRecord,
    DeviceRecordRef,
    FitStatus,
    HeldOutCheck,
    NativeTimeFormat,
    OrderRelation,
)

CLOCKS_REVISION = "1"
ORDER_TOLERANCE = 1e-7
"""The research proof's separation tolerance (seconds)."""
PRODUCT_ORDER_TOLERANCE = 1e-3
"""Product intervals are absolute device readings (near 1e9 s) and shown to the millisecond,
so two intervals closer than 1 ms are reported as ambiguous, never ordered."""
LIMITS = (
    "experimental",
    "offset_only_model",
    "reference_clock_not_verified_to_utc",
    "anchors_and_resets_examiner_declared",
    "bounds_depend_on_declared_uncertainty",
    "no_media_decoding",
)


# -- the research method (port) ---------------------------------------------------------------


@dataclass(frozen=True)
class Reading:
    event_id: str
    segment: str
    native: float
    radius: float = 0.0


@dataclass(frozen=True)
class Anchor:
    reading: Reading
    reference: float
    radius: float


@dataclass(frozen=True)
class Bounds:
    status: FitStatus
    anchors: tuple[str, ...]
    interval: tuple[float, float] | None


def bounds(
    anchors: Sequence[Anchor],
    event: Reading,
    holdout_ids: Iterable[str] = (),
    *,
    drift_ppm: float = 0.0,
    minimum_span: float = 30.0,
) -> Bounds:
    """Bound reference time across every affine map compatible with anchor intervals."""
    excluded = {*holdout_ids, event.event_id}
    selected = [a for a in anchors if a.reading.segment == event.segment]
    selected = [a for a in selected if a.reading.event_id not in excluded]
    ids = tuple(a.reading.event_id for a in selected)
    if len(ids) != len(set(ids)):
        return Bounds("ambiguous_anchors", ids, None)
    values = [event.native, event.radius, drift_ppm, minimum_span]
    for a in selected:
        values.extend([a.reading.native, a.reading.radius, a.reference, a.radius])
    if (
        not all(isfinite(v) for v in values)
        or event.radius < 0
        or any(a.reading.radius < 0 or a.radius < 0 for a in selected)
        or not 0 <= drift_ppm < 1_000_000
        or minimum_span <= 0
    ):
        raise ValueError("Invalid clock timing, uncertainty, or drift")
    times = [a.reading.native for a in selected]
    if len(times) < 2 or (drift_ppm and max(times) - min(times) < minimum_span):
        return Bounds("insufficient_anchors", ids, None)
    origin = min(times)
    matrix: list[list[float]] = []
    limits: list[float] = []
    for a in selected:
        native = a.reading.native - origin
        radius = a.reading.radius
        matrix.extend([[1, native - radius], [-1, -(native + radius)]])
        limits.extend([a.reference + a.radius, -a.reference + a.radius])
    delta = drift_ppm / 1_000_000
    domain = [(None, None), (1 - delta, 1 + delta)]
    lower = linprog(
        [1, event.native - origin - event.radius], A_ub=matrix, b_ub=limits, bounds=domain
    )
    upper = linprog(
        [-1, -(event.native - origin + event.radius)], A_ub=matrix, b_ub=limits, bounds=domain
    )
    if lower.status == 2 and upper.status == 2:
        return Bounds("inconsistent_anchors", ids, None)
    if not lower.success or not upper.success:
        return Bounds("solver_unavailable", ids, None)
    return Bounds("bounded", ids, (float(lower.fun), float(-upper.fun)))


def order(
    left: tuple[float, float] | None,
    right: tuple[float, float] | None,
    tolerance: float = ORDER_TOLERANCE,
) -> OrderRelation:
    """`before`/`after` only for strictly separated intervals (sound for every feasible map,
    conservative when clocks share constraints)."""
    if left is None or right is None:
        return "unavailable"
    if left[1] + tolerance < right[0]:
        return "before"
    if right[1] + tolerance < left[0]:
        return "after"
    return "ambiguous"


# -- product layer ----------------------------------------------------------------------------


class ReconcileError(ValueError):
    """A declaration the method can't use. `code` is a fixed string; nothing is echoed."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


_Key = tuple[str, int]
"""(file id, source row)."""


def _key(ref: DeviceRecordRef) -> _Key:
    return (ref.file_id, ref.source_row)


def _native(record: DeviceRecord, decl: DeviceLogDeclaration) -> tuple[float, float]:
    """(centre, radius) of the clock values a written reading allows."""
    assert record.native_seconds is not None
    half = decl.resolution_s / 2
    centre = record.native_seconds + (half if decl.rounding == "floor" else 0.0)
    return centre, half


def segment_of(row: int, file_id: str, resets: Sequence[ClockResetDeclaration]) -> int:
    """Segment 0 before the first declared reset of the exhibit, 1 after it, and so on."""
    return sum(1 for r in resets if r.file_id == file_id and row >= r.first_source_row)


def format_reference(seconds: float, fmt: NativeTimeFormat, *, upper: bool) -> str:
    """Reference seconds as text in the reference stream's format, rounded outward to ms."""
    ms = math.ceil(seconds * 1000 - 1e-3) if upper else math.floor(seconds * 1000 + 1e-3)
    if fmt == "seconds":
        return f"{ms // 1000}.{ms % 1000:03d}" if ms >= 0 else f"{ms / 1000:.3f}"
    written = NATIVE_EPOCH + timedelta(milliseconds=ms)
    base = written.strftime("%Y-%m-%d %H:%M:%S" if fmt == "iso_local" else "%d/%m/%Y %H:%M:%S")
    return f"{base}.{written.microsecond // 1000:03d}"


def _interval(lo: float, hi: float, fmt: NativeTimeFormat) -> ClockInterval:
    return ClockInterval(
        lower_s=lo,
        upper_s=hi,
        lower_text=format_reference(lo, fmt, upper=False),
        upper_text=format_reference(hi, fmt, upper=True),
    )


@dataclass(frozen=True)
class _Prepared:
    """Anchors as research-method inputs, with the reference record of each."""

    by_segment: dict[str, list[tuple[ClockAnchorDeclaration, Anchor, _Key]]]
    reference_of: dict[str, tuple[DeviceRecordRef, float, float]]
    """anchor id -> (reference record, centre, radius) (first declaration of a repeated id)."""


class _Reconciler:
    def __init__(
        self,
        records: Mapping[_Key, DeviceRecord],
        declarations: Mapping[str, DeviceLogDeclaration],
        reference_file_id: str,
        resets: Sequence[ClockResetDeclaration],
    ) -> None:
        self.records = records
        self.decl = declarations
        self.ref_file = reference_file_id
        self.resets = resets
        self.fmt = declarations[reference_file_id].time_format
        self.origin = 0.0
        """Reference seconds are fitted relative to this (the earliest anchor reference), so
        the solver never works with absolute values near 1e9."""

    def seg(self, key: _Key) -> int:
        return segment_of(key[1], key[0], self.resets)

    def seg_name(self, key: _Key) -> str:
        return f"{key[0]}:{self.seg(key)}"

    def is_reference(self, key: _Key) -> bool:
        return key[0] == self.ref_file and self.seg(key) == 0

    def native(self, key: _Key) -> tuple[float, float]:
        record = self.records[key]
        if record.native_seconds is None:
            raise ReconcileError(
                "anchor_time_unreadable", "An anchor record has no readable native time."
            )
        return _native(record, self.decl[key[0]])

    def prepare(self, anchors: Sequence[ClockAnchorDeclaration]) -> _Prepared:
        by_segment: dict[str, list[tuple[ClockAnchorDeclaration, Anchor, _Key]]] = {}
        reference_of: dict[str, tuple[DeviceRecordRef, float, float]] = {}
        ref_keys = []
        for a in anchors:
            keys = [_key(r) for r in a.records]
            if len(keys) != len(set(keys)):
                raise ReconcileError("duplicate_anchor_record", "An anchor repeats a record.")
            refs = [k for k in keys if self.is_reference(k)]
            if len(refs) != 1:
                raise ReconcileError(
                    "anchor_reference",
                    "Each anchor needs exactly one record on the reference clock segment.",
                )
            ref_keys.append(refs[0])
        self.origin = min((self.native(k)[0] for k in ref_keys), default=0.0)
        for a, ref_key in zip(anchors, ref_keys, strict=True):
            keys = [_key(r) for r in a.records]
            refs = [ref_key]
            centre, radius = self.native(ref_key)
            reference_of.setdefault(
                a.anchor_id, (self.records[refs[0]].ref, centre, radius + a.uncertainty_s)
            )
            for k in keys:
                if k == refs[0]:
                    continue
                n, r = self.native(k)
                anchor = Anchor(
                    Reading(a.anchor_id, self.seg_name(k), n, r),
                    centre - self.origin,
                    radius + a.uncertainty_s,
                )
                by_segment.setdefault(self.seg_name(k), []).append((a, anchor, k))
        return _Prepared(by_segment, reference_of)

    def place(
        self, key: _Key, prepared: _Prepared, held_out: set[str]
    ) -> tuple[Bounds | None, tuple[str, ...]]:
        """Bounds of one record from the fit anchors that don't contain it."""
        entries = prepared.by_segment.get(self.seg_name(key), [])
        containing = {a.anchor_id for a, _, _ in entries if key in {_key(r) for r in a.records}} | {
            aid for aid, (ref, _, _) in prepared.reference_of.items() if _key(ref) == key
        }
        excluded = tuple(
            sorted({a.anchor_id for a, _, _ in entries if a.anchor_id in containing | held_out})
        )
        usable = [x for a, x, _ in entries if a.anchor_id not in containing | held_out]
        record = self.records[key]
        if record.native_seconds is None:
            return None, excluded
        n, r = _native(record, self.decl[key[0]])
        target = Reading(f"target:{key[0]}:{key[1]}", self.seg_name(key), n, r)
        return bounds(usable, target), excluded


def _segments(
    rec: _Reconciler, prepared: _Prepared, held_out: set[str]
) -> tuple[ClockSegment, ...]:
    rows: dict[tuple[str, int], list[int]] = {}
    for key in rec.records:
        rows.setdefault((key[0], rec.seg(key)), []).append(key[1])
    out = []
    for (file_id, seg), lines in sorted(rows.items()):
        name = f"{file_id}:{seg}"
        if file_id == rec.ref_file and seg == 0:
            status: Any = "reference"
            ids: tuple[str, ...] = ()
            offset = None
        else:
            fit = [
                x for a, x, _ in prepared.by_segment.get(name, []) if a.anchor_id not in held_out
            ]
            origin = min((x.reading.native for x in fit), default=0.0)
            b = bounds(fit, Reading("", name, origin, 0.0))
            status, ids = b.status, b.anchors
            offset = (
                None
                if b.interval is None
                else (b.interval[0] + rec.origin - origin, b.interval[1] + rec.origin - origin)
            )
        out.append(
            ClockSegment(
                file_id=file_id,
                segment=seg,
                first_source_row=min(lines),
                last_source_row=max(lines),
                n_records=len(lines),
                status=status,
                anchor_ids=tuple(sorted(set(ids))),
                offset_s=offset,
            )
        )
    return tuple(out)


def _placement(
    rec: _Reconciler, key: _Key, role: Any, prepared: _Prepared, held_out: set[str]
) -> ClockPlacement:
    record = rec.records[key]
    seg = rec.seg(key)
    if record.native_seconds is None:
        return ClockPlacement(ref=record.ref, role=role, segment=seg, status="time_unreadable")
    if rec.is_reference(key):
        n, r = _native(record, rec.decl[key[0]])
        return ClockPlacement(
            ref=record.ref,
            role=role,
            segment=seg,
            status="reference",
            interval=_interval(n - r, n + r, rec.fmt),
        )
    b, excluded = rec.place(key, prepared, held_out)
    assert b is not None
    return ClockPlacement(
        ref=record.ref,
        role=role,
        segment=seg,
        status=b.status,
        interval=None
        if b.interval is None
        else _interval(b.interval[0] + rec.origin, b.interval[1] + rec.origin, rec.fmt),
        anchor_ids=tuple(sorted(set(b.anchors))),
        excluded_anchor_ids=excluded,
    )


def reconcile(
    records: Sequence[DeviceRecord],
    declarations: Mapping[str, DeviceLogDeclaration],
    *,
    reference_file_id: str,
    anchors: Sequence[ClockAnchorDeclaration],
    resets: Sequence[ClockResetDeclaration],
    targets: Sequence[DeviceRecordRef],
) -> ClocksPayload:
    """Place each target (and each held-out anchor record) on the reference clock.

    The caller has resolved every ref to a record of `records`. Anchors with the same id are
    passed through, so the method reports `ambiguous_anchors` on every segment they share,
    as the research proof does."""
    by_key = {_key(r.ref): r for r in records}
    rec = _Reconciler(by_key, declarations, reference_file_id, resets)
    prepared = rec.prepare(anchors)
    held_out = {a.anchor_id for a in anchors if a.role == "held_out"}
    placements = [_placement(rec, _key(t), "target", prepared, held_out) for t in targets]
    checks = []
    for a in anchors:
        if a.role != "held_out":
            continue
        ref, centre, radius = prepared.reference_of[a.anchor_id]
        allowed = _interval(centre - radius, centre + radius, rec.fmt)
        for r in a.records:
            if r == ref:
                continue
            p = _placement(rec, _key(r), "held_out", prepared, held_out)
            placements.append(p)
            status: Any = "unavailable"
            if p.interval is not None:
                overlap = (
                    p.interval.lower_s <= allowed.upper_s and allowed.lower_s <= p.interval.upper_s
                )
                status = "consistent" if overlap else "inconsistent"
            checks.append(
                HeldOutCheck(
                    anchor_id=a.anchor_id,
                    placed=r,
                    reference=ref,
                    reference_interval=allowed,
                    status=status,
                )
            )
    targets_placed = placements[: len(targets)]
    pairs = [
        ClockOrder(
            left=x.ref,
            right=y.ref,
            relation=order(
                None if x.interval is None else (x.interval.lower_s, x.interval.upper_s),
                None if y.interval is None else (y.interval.lower_s, y.interval.upper_s),
                PRODUCT_ORDER_TOLERANCE,
            ),
        )
        for x, y in combinations(targets_placed, 2)
    ]
    return ClocksPayload(
        reference=ClockReference(file_id=reference_file_id, segment=0, time_format=rec.fmt),
        anchors=tuple(anchors),
        resets=tuple(resets),
        segments=_segments(rec, prepared, held_out),
        placements=tuple(placements),
        held_out_checks=tuple(checks),
        order=tuple(pairs),
        limits=LIMITS,
    )
