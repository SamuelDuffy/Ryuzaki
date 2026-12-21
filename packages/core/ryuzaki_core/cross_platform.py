"""Cross-platform eligibility and enrollment counting (roadmap Phase 10, EXPERIMENTAL). Pure.

No cross-platform score, likelihood ratio or categorical answer is computed here or anywhere
else: no direction has passed the Phase 10 gates, so `DIRECTIONS` is empty and every ordered
direction is unsupported, with its calibration missing. The checks still run, so an examiner
sees every reason a pair would not be eligible.

The enrollment checks are a port of the research lane's `validate` (Codex,
experiments/forensic_research/cross_platform/enrollment.py, not on main): consent and an
independent linkage check declared, previously scored material kept out of the final split,
enough messages, and author, thread, source and copy groups each within one split. The
research version stops at the first failure; this one lists every problem per specimen.
`tests/test_cross_platform_parity.py` checks both agree on the same synthetic rows.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from .schemas.cross_platform import (
    DiagnosticCategory,
    DirectionRef,
    Eligibility,
    EligibilityDiagnostic,
    EnrollmentCell,
    EnrollmentRecord,
    EnrollmentSpecimen,
    EnrollmentUnit,
    Platform,
    Register,
    SpecimenProblem,
    Truth,
    UnitProblem,
)

CROSS_PLATFORM_REVISION = "cross-platform-1"
MINIMUM_MESSAGES = 10
"""Per side and per specimen (the research lane's `minimum_messages`)."""
PLANNING_FLOOR = 150
"""Usable independent units per truth and direction cell before a power calculation revises it
(experiments/forensic_research/HANDOFF.md, Phase 10 row)."""
PLANNING_SOURCE = (
    "Research handoff, Phase 10: start planning at 150 usable independent units per truth and "
    "direction cell, then revise with a paired power calculation."
)
WITHHELD = (
    "No cross-platform score, likelihood ratio or categorical answer exists: no platform "
    "direction has passed the Phase 10 error, coverage, calibration and shortcut gates."
)

FORMAT_PLATFORM: Mapping[str, Platform] = {
    "whatsapp": "whatsapp",
    "telegram": "telegram",
    "discord": "discord",
    "slack": "slack",
    "email": "email",
}
"""The platform an importer format implies. A mapped CSV implies none (declared only)."""


@dataclass(frozen=True)
class DirectionSupport:
    """A direction validated for research use: the register pairs it covers and its own
    calibration (None = missing)."""

    registers: frozenset[tuple[Register, Register]]
    calibration_id: str | None


DIRECTIONS: dict[tuple[Platform, Platform], DirectionSupport] = {}
"""Supported ordered directions (known platform, questioned platform). Empty: none has passed
the Phase 10 gates. A->B and B->A are separate entries with separate calibrations."""

_UNSUPPORTED: tuple[DiagnosticCategory, ...] = ("direction", "register", "calibration")


def _diag(
    category: DiagnosticCategory,
    code: str,
    passed: bool,
    detail: str,
    side: str = "method",
    sources: Sequence[str] = (),
    count: int | None = None,
) -> EligibilityDiagnostic:
    return EligibilityDiagnostic.model_validate(
        {
            "category": category,
            "code": code,
            "passed": passed,
            "side": side,
            "sources": tuple(sources),
            "count": count,
            "detail": detail,
        }
    )


def direction_checks(
    known: Platform,
    questioned: Platform,
    known_register: Register,
    questioned_register: Register,
    directions: Mapping[tuple[Platform, Platform], DirectionSupport],
) -> list[EligibilityDiagnostic]:
    """Direction, register and calibration diagnostics of one ordered direction."""
    key = f"{known}->{questioned}"
    if known == questioned:
        return [
            _diag(
                "direction",
                "same_platform",
                False,
                "Both sides are on one platform: this is not a cross-platform question.",
                sources=(key,),
            )
        ]
    entry = directions.get((known, questioned))
    out = [
        _diag(
            "direction",
            "direction_supported",
            True,
            "This ordered direction is supported.",
            sources=(key,),
        )
        if entry
        else _diag(
            "direction",
            "direction_unsupported",
            False,
            "No supported entry exists for this ordered direction.",
            sources=(key,),
        )
    ]
    regs = f"{known_register}->{questioned_register}"
    if entry and (known_register, questioned_register) in entry.registers:
        out.append(
            _diag(
                "register",
                "register_supported",
                True,
                "This register pair is covered.",
                sources=(regs,),
            )
        )
    elif known_register != questioned_register:
        out.append(
            _diag(
                "register",
                "register_shift",
                False,
                "The register changes between the sides and no supported direction covers it.",
                sources=(regs,),
            )
        )
    else:
        out.append(
            _diag(
                "register",
                "register_unsupported",
                False,
                "No supported direction covers this register.",
                sources=(regs,),
            )
        )
    if entry and entry.calibration_id:
        out.append(
            _diag(
                "calibration",
                "calibration_available",
                True,
                "This direction has its own calibration.",
                sources=(entry.calibration_id,),
            )
        )
    else:
        out.append(
            _diag(
                "calibration",
                "calibration_missing",
                False,
                "No calibration exists for this direction; the reverse direction's never applies.",
                sources=(key,),
            )
        )
    return out


def eligibility_of(diagnostics: Iterable[EligibilityDiagnostic]) -> Eligibility:
    failed = {d.category for d in diagnostics if not d.passed}
    if failed & set(_UNSUPPORTED):
        return "unsupported"
    if "provenance" in failed:
        return "ineligible"
    if "material" in failed:
        return "insufficient"
    return "eligible"


# -- enrollment -------------------------------------------------------------------------------


def specimen_problems(
    specimens: Sequence[EnrollmentSpecimen], minimum_messages: int = MINIMUM_MESSAGES
) -> dict[str, tuple[SpecimenProblem, ...]]:
    """Every problem of every specimen, by specimen id (in order)."""
    split_of: dict[tuple[str, ...], set[str]] = defaultdict(set)
    for s in specimens:
        for g in _groups(s):
            split_of[g].add(s.split)
    out: dict[str, tuple[SpecimenProblem, ...]] = {}
    for s in specimens:
        p: list[SpecimenProblem] = []
        if not s.consent_declared:
            p.append("consent_not_declared")
        if not s.linkage_declared:
            p.append("linkage_not_declared")
        if s.previously_scored and s.split == "final":
            p.append("previously_scored_in_final")
        if s.n_messages < minimum_messages:
            p.append("insufficient_messages")
        if any(len(split_of[g]) > 1 for g in _groups(s)):
            p.append("group_crosses_splits")
        out[s.specimen_id] = tuple(p)
    return out


def _groups(s: EnrollmentSpecimen) -> tuple[tuple[str, ...], ...]:
    """The groups that must stay in one split (as the research lane keys them)."""
    return (
        ("author", s.author_key),
        ("thread", s.platform, s.thread_group),
        ("source", s.source_family),
        ("copy", s.copy_family),
    )


def unit_problems(
    known: EnrollmentSpecimen,
    questioned: EnrollmentSpecimen,
    problems: Mapping[str, Sequence[str]],
) -> list[UnitProblem]:
    """Why an ordered unit is not usable (independence across units is counted separately)."""
    out: list[UnitProblem] = []
    if problems.get(known.specimen_id) or problems.get(questioned.specimen_id):
        out.append("specimen_problem")
    if known.specimen_id == questioned.specimen_id:
        out.append("same_specimen")
    if known.platform == questioned.platform:
        out.append("same_platform")
    if known.split != questioned.split:
        out.append("crosses_splits")
    if known.copy_family == questioned.copy_family:
        out.append("shared_copy_family")
    return out


def truth_of(known: EnrollmentSpecimen, questioned: EnrollmentSpecimen) -> Truth:
    return "same_writer" if known.author_key == questioned.author_key else "different_writer"


@dataclass(frozen=True)
class StoredUnit:
    unit_id: str
    added_seq: int
    known_specimen_id: str
    questioned_specimen_id: str


def enrollment_record(
    specimens: Sequence[EnrollmentSpecimen],
    units: Sequence[StoredUnit],
    minimum_messages: int = MINIMUM_MESSAGES,
) -> EnrollmentRecord:
    """Specimens with their problems, units with theirs, and the usable independent units per
    direction and truth cell. A unit reusing a specimen already counted in its cell is not
    independent and is not counted."""
    problems = specimen_problems(specimens, minimum_messages)
    by_id = {s.specimen_id: s for s in specimens}
    used: dict[tuple[Platform, Platform, Truth], set[str]] = defaultdict(set)
    counts: dict[tuple[Platform, Platform, Truth], int] = defaultdict(int)
    out_units: list[EnrollmentUnit] = []
    for u in units:
        k, q = by_id[u.known_specimen_id], by_id[u.questioned_specimen_id]
        truth = truth_of(k, q)
        cell = (k.platform, q.platform, truth)
        p = unit_problems(k, q, problems)
        if not p and used[cell] & {k.specimen_id, q.specimen_id}:
            p.append("not_independent")
        if not p:
            used[cell] |= {k.specimen_id, q.specimen_id}
            counts[cell] += 1
        elif k.platform != q.platform:
            counts.setdefault(cell, 0)
        out_units.append(
            EnrollmentUnit(
                unit_id=u.unit_id,
                added_seq=u.added_seq,
                known_specimen_id=k.specimen_id,
                questioned_specimen_id=q.specimen_id,
                direction=DirectionRef(known_platform=k.platform, questioned_platform=q.platform),
                truth=truth,
                usable=not p,
                problems=tuple(p),
            )
        )
    cells = tuple(
        EnrollmentCell(
            direction=DirectionRef(known_platform=a, questioned_platform=b),
            truth=t,
            n_usable=n,
            planning_floor=PLANNING_FLOOR,
            n_remaining=max(0, PLANNING_FLOOR - n),
        )
        for (a, b, t), n in sorted(counts.items())
    )
    return EnrollmentRecord(
        specimens=tuple(
            s.model_copy(update={"problems": problems[s.specimen_id]}) for s in specimens
        ),
        units=tuple(out_units),
        cells=cells,
        planning_floor=PLANNING_FLOOR,
        planning_source=PLANNING_SOURCE,
        minimum_messages=minimum_messages,
    )
