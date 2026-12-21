"""Cross-platform eligibility (roadmap Phase 10): ordered specifications, eligibility
diagnostics and an enrollment record. EXPERIMENTAL. No score of any kind.

- `GET /v1/cases/{case_id}/cross-platform`: the active specifications, the enrollment record
  and the supported directions (none).
- `POST .../cross-platform/specs`: declare an ordered specification (known side, questioned
  side, each a whole message exhibit pinned to its revision, an account, a platform and a
  register). Any change is a new specification; known A with questioned B is not B with A.
- `DELETE .../cross-platform/specs/{spec_id}`: withdraw one (kept in the audit trail).
- `GET .../cross-platform/specs/{spec_id}/eligibility`: the diagnostics on the current
  snapshot, as an `AnalysisResult` (`cross_platform_eligibility`, `derived_measurement`).
- `POST .../cross-platform/enrollment/specimens` and `.../units`: add a pseudonymous specimen
  or an ordered unit to the enrollment record; `DELETE .../enrollment/{entry_id}` withdraws one.

Provenance reuses the ER09 dependency graph (`exhibit_sources`: duplicates, stored derivatives,
declared links) and the Phase 03 copy detection (`find_reuse` over the two sides' messages).
Production scores, thresholds and the comparison pipeline are not imported or changed.

Everything lives in `<case_id>/cross_platform.json` (deleted with the case). Message text is
read only inside the request for the copy check and dropped; no text, file name, account name
or enrollment key is returned in an error, logged or audited.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Any

from fastapi import Path as PathParam
from fastapi import Response
from ryuzaki_core.cross_platform import (
    CROSS_PLATFORM_REVISION,
    DIRECTIONS,
    FORMAT_PLATFORM,
    MINIMUM_MESSAGES,
    WITHHELD,
    StoredUnit,
    direction_checks,
    eligibility_of,
    enrollment_record,
)
from ryuzaki_core.ingest import PARSER_VERSION
from ryuzaki_core.reuse import REUSE_REVISION, find_reuse
from ryuzaki_core.schemas.cross_platform import (
    CROSS_PLATFORM_FEATURE,
    SPECIMENS_MAX,
    SPECS_MAX,
    UNITS_MAX,
    CrossPlatformEligibilityPayload,
    CrossPlatformEligibilityResponse,
    CrossPlatformEligibilityResult,
    CrossPlatformOverview,
    CrossPlatformSpec,
    CrossPlatformSpecRequest,
    DirectionRef,
    EligibilityDiagnostic,
    EnrollmentRecord,
    EnrollmentSpecimen,
    EnrollmentSpecimenRequest,
    EnrollmentUnitRequest,
    SpecSide,
)
from ryuzaki_core.schemas.evidence import (
    DIGEST_ID_PATTERN,
    CaseSnapshot,
    CoverageCount,
    SnapshotSource,
    digest_id,
)

from .audit import canonical, sha256_hex
from .case_manifest import resolve_ref
from .cases import CaseIdPath, CaseStore, Store, _audit_failed, _get, _write_atomic, cases_router
from .dependencies import exhibit_sources
from .errors import ApiError, error_responses
from .evidence_events import _load, case_snapshot, resolve_scope
from .reuse import REUSE_PARAMS
from .routes import Services, Svc

IdPath = Annotated[str, PathParam(pattern=DIGEST_ID_PATTERN)]
LIMITS = (
    "Eligibility only. Platforms and registers are the examiner's declarations, checked against "
    "the exhibit format where it names a platform. Provenance follows recorded duplicates, "
    "derivatives and declared links, and a bounded copy search between the two sides: an "
    "unrecorded common origin is not detected. Material counts messages whose text would enter "
    "style scoring. Nothing here compares the writing or says who wrote it."
)


# -- storage ----------------------------------------------------------------------------------


def _path(store: CaseStore, case_id: str) -> Path:
    return store._case_dir(case_id) / "cross_platform.json"


def _read(store: CaseStore, case_id: str) -> dict[str, list[dict[str, Any]]]:
    try:
        raw = _path(store, case_id).read_bytes()
    except FileNotFoundError:
        return {"specs": [], "specimens": [], "units": []}
    out: dict[str, list[dict[str, Any]]] = json.loads(raw)
    return out


def _write(store: CaseStore, case_id: str, data: dict[str, list[dict[str, Any]]]) -> None:
    try:
        _write_atomic(_path(store, case_id), json.dumps(data).encode())
    except OSError:
        raise ApiError(500, "storage_failed", "The record could not be saved.") from None


def _audit(store: CaseStore, case_id: str, event: str, **fields: Any) -> int:
    try:
        seq: int = store.record(case_id, event, **fields)["seq"]
    except OSError:
        raise _audit_failed() from None
    return seq


def _active(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [e for e in entries if e.get("withdrawn_seq") is None]


def _spec(entry: dict[str, Any]) -> CrossPlatformSpec:
    return CrossPlatformSpec.model_validate(
        {k: v for k, v in entry.items() if k != "withdrawn_seq"}
    )


def _record(data: dict[str, list[dict[str, Any]]]) -> EnrollmentRecord:
    specimens = [
        EnrollmentSpecimen.model_validate({k: v for k, v in e.items() if k != "withdrawn_seq"})
        for e in _active(data["specimens"])
    ]
    live = {s.specimen_id for s in specimens}
    units = [
        StoredUnit(
            e["unit_id"], e["added_seq"], e["known_specimen_id"], e["questioned_specimen_id"]
        )
        for e in _active(data["units"])
        if {e["known_specimen_id"], e["questioned_specimen_id"]} <= live
    ]
    return enrollment_record(specimens, units)


def _supported() -> tuple[DirectionRef, ...]:
    return tuple(
        DirectionRef(known_platform=a, questioned_platform=b) for a, b in sorted(DIRECTIONS)
    )


# -- eligibility ------------------------------------------------------------------------------

DETAIL = {
    "platform_declared_only": "The exhibit format names no platform: the declaration stands alone.",
    "platform_matches_format": "The declared platform matches the exhibit format.",
    "platform_conflicts_format": "The declared platform differs from the exhibit format's.",
    "exhibit_missing": "The exhibit is no longer in the case.",
    "exhibit_changed": "The exhibit's bytes or reading changed since the declaration.",
    "exhibit_unreadable": "The exhibit can't be read.",
    "account_not_found": "The account has no message in this exhibit.",
    "insufficient_messages": "Fewer than {m} messages whose text would enter style scoring.",
    "material_sufficient": "At least {m} messages whose text would enter style scoring.",
    "copy_family_overlap": (
        "Exact or normalized passages occur on both sides (cross-posted or copied text): "
        "remove them and declare a new specification."
    ),
    "copy_check_incomplete": "The copy search stopped at its work limit: copies not ruled out.",
    "provenance_clear": "No exact or normalized passage shared; {n} near-copy candidate(s).",
    "same_exhibit": "Both sides come from one exhibit.",
    "same_account": "Both sides name the same account.",
    "shared_source": (
        "Both exhibits depend on one upstream source (identical bytes, a derivative or a "
        "declared link)."
    ),
}


def _diag(
    category: str,
    code: str,
    passed: bool,
    side: str,
    sources: tuple[str, ...],
    count: int | None = None,
) -> EligibilityDiagnostic:
    detail = DETAIL[code].format(m=MINIMUM_MESSAGES, n=count)
    return EligibilityDiagnostic.model_validate(
        {
            "category": category,
            "code": code,
            "passed": passed,
            "side": side,
            "sources": sources,
            "count": count,
            "detail": detail,
        }
    )


def _sides(spec: CrossPlatformSpec) -> tuple[tuple[str, SpecSide], ...]:
    return (("known", spec.known), ("questioned", spec.questioned))


def _format_checks(
    spec: CrossPlatformSpec, current: dict[str, SnapshotSource]
) -> list[EligibilityDiagnostic]:
    """The declared platform against the platform the exhibit format names (if any)."""
    out: list[EligibilityDiagnostic] = []
    for side, s in _sides(spec):
        src = current.get(s.exhibit.file_id)
        if src is None:
            continue
        implied = FORMAT_PLATFORM.get(src.importer)
        if implied is None:
            code, ok = "platform_declared_only", True
        elif implied == s.platform:
            code, ok = "platform_matches_format", True
        else:
            code, ok = "platform_conflicts_format", False
        # A declaration the exhibit contradicts is a provenance failure, not a direction one.
        category = "direction" if ok else "provenance"
        out.append(_diag(category, code, ok, side, (s.exhibit.file_id,)))
    return out


def _pin_checks(
    spec: CrossPlatformSpec, current: dict[str, SnapshotSource]
) -> list[EligibilityDiagnostic]:
    """Each side's exhibit is still in the case at the revision the specification pinned."""
    out: list[EligibilityDiagnostic] = []
    for side, s in _sides(spec):
        src = current.get(s.exhibit.file_id)
        if src is None:
            out.append(_diag("provenance", "exhibit_missing", False, side, (s.exhibit.file_id,)))
        elif (src.file_sha256, src.parse_revision) != (
            s.exhibit.file_sha256,
            s.exhibit.parse_revision,
        ):
            out.append(_diag("provenance", "exhibit_changed", False, side, (s.exhibit.file_id,)))
    return out


def _material_and_copies(
    svc: Services, store: CaseStore, case: dict[str, Any], spec: CrossPlatformSpec
) -> tuple[list[EligibilityDiagnostic], bool]:
    """Account presence, message counts and the copy check between the two sides. Returns the
    diagnostics and whether the copy search was partial."""
    out: list[EligibilityDiagnostic] = []
    texts: list[str] = []
    side_of: list[str] = []
    readable = True
    for side, s in _sides(spec):
        fid = s.exhibit.file_id
        loaded = _load(
            svc, store, case["case_id"], next(x for x in case["files"] if x["file_id"] == fid)
        )
        if loaded.problem is not None or loaded.parsed is None:
            readable = False
            out.append(_diag("provenance", "exhibit_unreadable", False, side, (fid,)))
            continue
        events = [e for e in loaded.events if e.account.account_ref == s.account_ref]
        if not events:
            out.append(_diag("provenance", "account_not_found", False, side, (fid,)))
        n = sum(e.text.eligible for e in events)
        ok = n >= MINIMUM_MESSAGES
        code = "material_sufficient" if ok else "insufficient_messages"
        out.append(_diag("material", code, ok, side, (fid,), n))
        by_row = {m.index: m.text for m in loaded.parsed.messages}
        for e in events:
            texts.append(by_row[e.ref.row_index])
            side_of.append(side)
    if not readable or "known" not in side_of or "questioned" not in side_of:
        return out, False
    f = find_reuse(texts, REUSE_PARAMS, None)
    del texts  # text stays inside the request
    both = {"known", "questioned"}
    shared = sum(1 for g in f.groups if {side_of[o.doc] for o in g.occurrences} == both)
    near = sum(1 for h in f.hits if h.match_class == "near_copy" and side_of[h.a] != side_of[h.b])
    partial = bool(f.work.partial_reasons)
    files = (spec.known.exhibit.file_id, spec.questioned.exhibit.file_id)
    if shared:
        out.append(_diag("provenance", "copy_family_overlap", False, "both", files, shared))
    elif partial:
        out.append(_diag("provenance", "copy_check_incomplete", False, "both", files))
    else:
        out.append(_diag("provenance", "provenance_clear", True, "both", files, near))
    return out, partial


def build_eligibility(
    svc: Services,
    store: CaseStore,
    case: dict[str, Any],
    snapshot: CaseSnapshot,
    spec: CrossPlatformSpec,
) -> CrossPlatformEligibilityResult:
    """Every diagnostic of one ordered specification on the current snapshot (no side effects,
    no score)."""
    current = {s.file_id: s for s in snapshot.sources}
    diags = direction_checks(
        spec.known.platform,
        spec.questioned.platform,
        spec.known.writing_register,
        spec.questioned.writing_register,
        DIRECTIONS,
    )
    diags += _format_checks(spec, current)
    pins = _pin_checks(spec, current)
    diags += pins
    kf, qf = spec.known.exhibit.file_id, spec.questioned.exhibit.file_id
    if kf == qf:
        diags.append(_diag("provenance", "same_exhibit", False, "both", (kf,)))
    if spec.known.account_ref == spec.questioned.account_ref:
        diags.append(_diag("provenance", "same_account", False, "both", (kf, qf)))
    partial = False
    if not pins:
        sources = exhibit_sources(store, case, snapshot)
        shared = tuple(sorted(set(sources[kf]) & set(sources[qf])))
        if kf != qf and shared:
            diags.append(_diag("provenance", "shared_source", False, "both", shared))
        more, partial = _material_and_copies(svc, store, case, spec)
        diags += more
    eligibility = eligibility_of(diags)
    failed = tuple(dict.fromkeys(d.code for d in diags if not d.passed))
    status: Any = "partial" if partial else "ready"
    reasons: tuple[str, ...] = ("copy_search_partial",) if partial else ()
    if pins:
        status, reasons = "unavailable", tuple(d.code for d in pins)
    _, scope = resolve_scope(
        case, None, [kf, qf] if not pins else None, None, start=None, end=None, undated="include"
    )
    return CrossPlatformEligibilityResult.seal(  # type: ignore[return-value]
        feature=CROSS_PLATFORM_FEATURE,
        feature_revision=CROSS_PLATFORM_REVISION,
        case_id=case["case_id"],
        snapshot_id=snapshot.snapshot_id,
        scope=scope,
        config_sha256=sha256_hex(
            canonical(
                {
                    "cross_platform": CROSS_PLATFORM_REVISION,
                    "minimum_messages": MINIMUM_MESSAGES,
                    "directions": [f"{a}->{b}" for a, b in sorted(DIRECTIONS)],
                    "reuse": REUSE_REVISION,
                    "parser_version": PARSER_VERSION,
                }
            )
        ),
        status=status,
        reasons=reasons,
        observation_class="derived_measurement",
        coverage=(
            CoverageCount(name="checks", count=len(diags), unit="checks"),
            CoverageCount(
                name="checks_failed",
                count=sum(not d.passed for d in diags),
                unit="checks",
                denominator=len(diags),
                denominator_name="checks",
            ),
            CoverageCount(name="reasons_failed", count=len(failed), unit="codes"),
        ),
        payload=CrossPlatformEligibilityPayload(
            spec=spec,
            eligibility=eligibility,
            diagnostics=tuple(diags),
            minimum_messages=MINIMUM_MESSAGES,
            withheld=WITHHELD,
            limits=LIMITS,
        ),
    )


# -- routes -----------------------------------------------------------------------------------


@cases_router.get(
    "/{case_id}/cross-platform",
    response_model=CrossPlatformOverview,
    responses=error_responses(400, 404),
    summary="Cross-platform specifications and enrollment record (experimental, no score)",
)
def cross_platform_overview(
    case_id: CaseIdPath, response: Response, store: Store
) -> CrossPlatformOverview:
    response.headers["Cache-Control"] = "no-store"
    _get(store, case_id)
    data = _read(store, case_id)
    return CrossPlatformOverview(
        specs=tuple(_spec(e) for e in _active(data["specs"])),
        enrollment=_record(data),
        supported_directions=_supported(),
    )


@cases_router.post(
    "/{case_id}/cross-platform/specs",
    status_code=201,
    response_model=CrossPlatformSpec,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Declare an ordered known/questioned cross-platform specification",
)
def declare_cross_platform_spec(
    case_id: CaseIdPath, body: CrossPlatformSpecRequest, svc: Svc, store: Store
) -> CrossPlatformSpec:
    case = _get(store, case_id)
    for s in (body.known, body.questioned):
        if not any(f["file_id"] == s.exhibit.file_id for f in case["files"]):
            raise ApiError(422, "not_message_exhibit", "Each side must be a message exhibit.")
        resolve_ref(svc, store, case, s.exhibit)
    with store._lock:
        data = _read(store, case_id)
        content = {
            "known": body.known.model_dump(mode="json"),
            "questioned": body.questioned.model_dump(mode="json"),
            "direction": {
                "known_platform": body.known.platform,
                "questioned_platform": body.questioned.platform,
            },
            "parser_version": PARSER_VERSION,
        }
        spec_id = digest_id(content)
        if any(e["spec_id"] == spec_id for e in _active(data["specs"])):
            raise ApiError(
                409, "already_declared", "This ordered specification is already declared."
            )
        if len(data["specs"]) >= SPECS_MAX:
            raise ApiError(409, "specs_full", "This case holds no more specifications.")
        seq = _audit(
            store,
            case_id,
            "cross_platform_spec_declared",
            spec_id=spec_id,
            file_id=body.known.exhibit.file_id,
            source_file_id=body.questioned.exhibit.file_id,
            direction=f"{body.known.platform}->{body.questioned.platform}",
        )
        entry = {"spec_id": spec_id, **content, "declared_seq": seq}
        data["specs"].append(entry)
        _write(store, case_id, data)
    return _spec(entry)


@cases_router.delete(
    "/{case_id}/cross-platform/specs/{spec_id}",
    status_code=204,
    responses=error_responses(400, 404, 500),
    summary="Withdraw a cross-platform specification (kept in the audit trail)",
)
def withdraw_cross_platform_spec(case_id: CaseIdPath, spec_id: IdPath, store: Store) -> Response:
    _get(store, case_id)
    with store._lock:
        data = _read(store, case_id)
        entry = next((e for e in _active(data["specs"]) if e["spec_id"] == spec_id), None)
        if entry is None:
            raise ApiError(404, "not_found", "No such specification.")
        entry["withdrawn_seq"] = _audit(
            store, case_id, "cross_platform_spec_withdrawn", spec_id=spec_id
        )
        _write(store, case_id, data)
    return Response(status_code=204)


@cases_router.get(
    "/{case_id}/cross-platform/specs/{spec_id}/eligibility",
    response_model=CrossPlatformEligibilityResponse,
    responses=error_responses(400, 404),
    summary="Eligibility diagnostics of one ordered specification (no score)",
)
def cross_platform_eligibility(
    case_id: CaseIdPath, spec_id: IdPath, response: Response, svc: Svc, store: Store
) -> CrossPlatformEligibilityResponse:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    entry = next(
        (e for e in _active(_read(store, case_id)["specs"]) if e["spec_id"] == spec_id), None
    )
    if entry is None:
        raise ApiError(404, "not_found", "No such specification.")
    snapshot = case_snapshot(case)
    return CrossPlatformEligibilityResponse(
        snapshot=snapshot, result=build_eligibility(svc, store, case, snapshot, _spec(entry))
    )


@cases_router.post(
    "/{case_id}/cross-platform/enrollment/specimens",
    status_code=201,
    response_model=EnrollmentRecord,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Add a pseudonymous specimen to the enrollment record",
)
def add_enrollment_specimen(
    case_id: CaseIdPath, body: EnrollmentSpecimenRequest, store: Store
) -> EnrollmentRecord:
    _get(store, case_id)
    with store._lock:
        data = _read(store, case_id)
        if len(data["specimens"]) >= SPECIMENS_MAX:
            raise ApiError(409, "enrollment_full", "This record holds no more specimens.")
        fields = body.model_dump(mode="json")
        specimen_id = digest_id({**fields, "n": len(data["specimens"])})
        seq = _audit(
            store,
            case_id,
            "cross_platform_enrollment_added",
            entry_id=specimen_id,
            entry_kind="specimen",
        )
        data["specimens"].append({**fields, "specimen_id": specimen_id, "added_seq": seq})
        _write(store, case_id, data)
    return _record(data)


@cases_router.post(
    "/{case_id}/cross-platform/enrollment/units",
    status_code=201,
    response_model=EnrollmentRecord,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Add an ordered unit (known specimen, questioned specimen) to the enrollment record",
)
def add_enrollment_unit(
    case_id: CaseIdPath, body: EnrollmentUnitRequest, store: Store
) -> EnrollmentRecord:
    _get(store, case_id)
    with store._lock:
        data = _read(store, case_id)
        live = {e["specimen_id"] for e in _active(data["specimens"])}
        if not {body.known_specimen_id, body.questioned_specimen_id} <= live:
            raise ApiError(422, "unknown_specimen", "Both specimens must be in the record.")
        if len(data["units"]) >= UNITS_MAX:
            raise ApiError(409, "enrollment_full", "This record holds no more units.")
        fields = body.model_dump(mode="json")
        unit_id = digest_id({**fields, "n": len(data["units"])})
        seq = _audit(
            store, case_id, "cross_platform_enrollment_added", entry_id=unit_id, entry_kind="unit"
        )
        data["units"].append({**fields, "unit_id": unit_id, "added_seq": seq})
        _write(store, case_id, data)
    return _record(data)


@cases_router.delete(
    "/{case_id}/cross-platform/enrollment/{entry_id}",
    response_model=EnrollmentRecord,
    responses=error_responses(400, 404, 500),
    summary="Withdraw a specimen or unit from the enrollment record (kept in the audit trail)",
)
def withdraw_enrollment_entry(
    case_id: CaseIdPath, entry_id: IdPath, store: Store
) -> EnrollmentRecord:
    _get(store, case_id)
    with store._lock:
        data = _read(store, case_id)
        hit = next(
            (
                (kind, e)
                for kind, key in (("specimen", "specimen_id"), ("unit", "unit_id"))
                for e in _active(data[f"{kind}s"])
                if e[key] == entry_id
            ),
            None,
        )
        if hit is None:
            raise ApiError(404, "not_found", "No such enrollment entry.")
        kind, entry = hit
        entry["withdrawn_seq"] = _audit(
            store,
            case_id,
            "cross_platform_enrollment_withdrawn",
            entry_id=entry_id,
            entry_kind=kind,
        )
        _write(store, case_id, data)
    return _record(data)
