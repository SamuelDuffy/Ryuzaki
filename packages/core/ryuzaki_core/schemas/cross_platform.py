"""Cross-platform eligibility contracts (roadmap Phase 10, EXPERIMENTAL).

An ordered specification names KNOWN and QUESTIONED material (one exhibit and one account per
side), each with the platform and register the examiner declares. Direction is stored
explicitly: known on platform A with questioned on platform B is a different specification from
the reverse, and it is checked against its own direction entry and its own calibration.

Eligibility diagnostics say, each with a reason code and the material it was read from, whether
the platform pair and direction are supported, whether that direction has a calibration, whether
provenance fails (the same exhibit or account on both sides, a shared upstream source in the
ER09 dependency graph, or copied passages between the sides), and whether either side has too
little material. There is NO cross-platform score, likelihood ratio or categorical answer in any
contract here: no direction has passed the Phase 10 gates (docs/roadmap/10-cross-platform.md),
so `score_available` is always false and the payload has no field that could carry one.

The enrollment record supports new-data collection for that study: pseudonymous specimens with
the examiner's declarations of consent and of an independent linkage check, and ordered units
(known specimen, questioned specimen) counted per direction and truth cell against the planning
floor from the research handoff. Counts only: no bound, rate or score is computed.

Nothing here holds message text, file names or account names: refs, labels, codes and counts.
"""

from __future__ import annotations

import datetime as dt
from typing import Literal

from pydantic import Field, model_validator

from .artifacts import ArtifactRef, WholeLocator
from .evidence import DIGEST_ID_PATTERN, AnalysisResult, CaseSnapshot, _Frozen

CROSS_PLATFORM_FEATURE = "cross_platform_eligibility"
CROSS_PLATFORM_PAYLOAD_VERSION: Literal["cross-platform-eligibility-v1"] = (
    "cross-platform-eligibility-v1"
)
SPECS_MAX = 200
SPECIMENS_MAX = 2000
UNITS_MAX = 4000

Platform = Literal[
    "whatsapp",
    "telegram",
    "discord",
    "slack",
    "signal",
    "sms",
    "imessage",
    "email",
    "forum",
    "social_media",
    "other",
]
Register = Literal["chat", "email", "forum_post", "social_post", "sms", "other"]
Split = Literal["dev", "cal", "final"]
Truth = Literal["same_writer", "different_writer"]
Eligibility = Literal["unsupported", "ineligible", "insufficient", "eligible"]
"""`unsupported`: the direction, its register pair or its calibration is not supported (no
score). `ineligible`: a provenance check failed. `insufficient`: too little material on a side.
`eligible`: every check passed; a cross-platform score still does not exist."""
DiagnosticCategory = Literal["direction", "register", "calibration", "provenance", "material"]
DiagnosticSide = Literal["known", "questioned", "both", "method"]
DiagnosticCode = Literal[
    # direction
    "direction_supported",
    "direction_unsupported",
    "same_platform",
    "platform_matches_format",
    "platform_declared_only",
    "platform_conflicts_format",
    # register
    "register_supported",
    "register_unsupported",
    "register_shift",
    # calibration
    "calibration_available",
    "calibration_missing",
    # provenance
    "exhibit_missing",
    "exhibit_changed",
    "exhibit_unreadable",
    "account_not_found",
    "same_exhibit",
    "same_account",
    "shared_source",
    "copy_family_overlap",
    "copy_check_incomplete",
    "provenance_clear",
    # material
    "material_sufficient",
    "insufficient_messages",
]
SpecimenProblem = Literal[
    "consent_not_declared",
    "linkage_not_declared",
    "previously_scored_in_final",
    "insufficient_messages",
    "group_crosses_splits",
]
UnitProblem = Literal[
    "specimen_problem",
    "same_specimen",
    "same_platform",
    "crosses_splits",
    "shared_copy_family",
    "not_independent",
]
_KEY = r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,39}$"
"""A pseudonymous enrollment key or group label: never a name, handle or message."""


class DirectionRef(_Frozen):
    """An ordered platform direction: known on `known_platform`, questioned on
    `questioned_platform`. A->B and B->A are different directions."""

    known_platform: Platform
    questioned_platform: Platform


# -- the ordered specification ----------------------------------------------------------------


class SpecSide(_Frozen):
    """One side: a whole exhibit (pinned to its revision), one account in it, and the platform
    and register the examiner declares for it."""

    exhibit: ArtifactRef
    account_ref: str = Field(pattern=DIGEST_ID_PATTERN)
    platform: Platform
    writing_register: Register

    @model_validator(mode="after")
    def _check(self) -> SpecSide:
        if not isinstance(self.exhibit.locator, WholeLocator) or self.exhibit.derivative:
            raise ValueError("a side names a whole exhibit")
        return self


class CrossPlatformSpecRequest(_Frozen):
    """Declare an ordered specification. Any change is a new specification."""

    known: SpecSide
    questioned: SpecSide


class CrossPlatformSpec(_Frozen):
    spec_id: str = Field(pattern=DIGEST_ID_PATTERN)
    known: SpecSide
    questioned: SpecSide
    direction: DirectionRef
    parser_version: str = Field(min_length=1, max_length=40)
    declared_seq: int = Field(ge=0)
    """Audit position of the declaration."""

    @model_validator(mode="after")
    def _check(self) -> CrossPlatformSpec:
        if (self.direction.known_platform, self.direction.questioned_platform) != (
            self.known.platform,
            self.questioned.platform,
        ):
            raise ValueError("the direction is known platform then questioned platform")
        return self


# -- eligibility ------------------------------------------------------------------------------


class EligibilityDiagnostic(_Frozen):
    """One check with its reason code, whether it passed, which side it read and the material
    (exhibit labels, or the method entry) it was read from."""

    category: DiagnosticCategory
    code: DiagnosticCode
    passed: bool
    side: DiagnosticSide
    sources: tuple[str, ...] = Field(default=(), max_length=50)
    count: int | None = Field(default=None, ge=0)
    detail: str = Field(min_length=1, max_length=300)


class CrossPlatformEligibilityPayload(_Frozen):
    """The eligibility feature's payload inside `AnalysisResult`. It has no score field."""

    payload_version: Literal["cross-platform-eligibility-v1"] = CROSS_PLATFORM_PAYLOAD_VERSION
    spec: CrossPlatformSpec
    eligibility: Eligibility
    diagnostics: tuple[EligibilityDiagnostic, ...]
    minimum_messages: int = Field(ge=1)
    score_available: Literal[False] = False
    withheld: str = Field(min_length=1, max_length=400)
    limits: str = Field(min_length=1, max_length=1200)


class CrossPlatformEligibilityResult(AnalysisResult):
    """`AnalysisResult` with the eligibility payload typed (same JSON and `result_id`)."""

    payload: CrossPlatformEligibilityPayload  # type: ignore[assignment]


class CrossPlatformEligibilityResponse(_Frozen):
    snapshot: CaseSnapshot
    result: CrossPlatformEligibilityResult


# -- enrollment (new-data collection) ---------------------------------------------------------


class EnrollmentSpecimenRequest(_Frozen):
    """A pseudonymous specimen from an independent enrollment process. The booleans are the
    examiner's declarations of that process's checks; they are recorded, not verified here."""

    author_key: str = Field(pattern=_KEY)
    platform: Platform
    writing_register: Register
    date: dt.date
    consent_declared: bool
    linkage_declared: bool
    """An independent check linked this writer's accounts on both platforms (not handle or
    style similarity)."""
    previously_scored: bool
    split: Split
    thread_group: str = Field(pattern=_KEY)
    source_family: str = Field(pattern=_KEY)
    copy_family: str = Field(pattern=_KEY)
    n_messages: int = Field(ge=0, le=1_000_000)


class EnrollmentSpecimen(EnrollmentSpecimenRequest):
    specimen_id: str = Field(pattern=DIGEST_ID_PATTERN)
    added_seq: int = Field(ge=0)
    problems: tuple[SpecimenProblem, ...] = ()


class EnrollmentUnitRequest(_Frozen):
    """An ordered unit: the known specimen, then the questioned specimen."""

    known_specimen_id: str = Field(pattern=DIGEST_ID_PATTERN)
    questioned_specimen_id: str = Field(pattern=DIGEST_ID_PATTERN)


class EnrollmentUnit(EnrollmentUnitRequest):
    unit_id: str = Field(pattern=DIGEST_ID_PATTERN)
    added_seq: int = Field(ge=0)
    direction: DirectionRef
    truth: Truth
    """Same pseudonymous key on both specimens = same writer (per the declared linkage)."""
    usable: bool
    problems: tuple[UnitProblem, ...] = ()

    @model_validator(mode="after")
    def _check(self) -> EnrollmentUnit:
        if self.usable == bool(self.problems):
            raise ValueError("a usable unit has no problem, an unusable one says why")
        return self


class EnrollmentCell(_Frozen):
    """Usable independent units in one direction and truth cell, against the planning floor."""

    direction: DirectionRef
    truth: Truth
    n_usable: int = Field(ge=0)
    planning_floor: int = Field(ge=1)
    n_remaining: int = Field(ge=0)


class EnrollmentRecord(_Frozen):
    specimens: tuple[EnrollmentSpecimen, ...]
    units: tuple[EnrollmentUnit, ...]
    cells: tuple[EnrollmentCell, ...]
    planning_floor: int = Field(ge=1)
    planning_source: str = Field(min_length=1, max_length=200)
    minimum_messages: int = Field(ge=1)


class CrossPlatformOverview(_Frozen):
    """The case's active specifications and its enrollment record."""

    specs: tuple[CrossPlatformSpec, ...]
    enrollment: EnrollmentRecord
    supported_directions: tuple[DirectionRef, ...]
    """Directions with a supported entry (none until a direction passes the Phase 10 gates)."""
