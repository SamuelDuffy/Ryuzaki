"""Saved per-device clock declarations and their use under an explicit policy (BT01 follow-up,
experimental).

- `POST /v1/cases/{case_id}/clock-declarations`: save the next version of one device log's
  clock declaration (reference log, model, drift bound, anchors, resets, records to place).
  It must resolve and fit against the case as it is now; a body equal to the device's latest
  version is returned unchanged. Versions are numbered per device, content-hashed and never
  edited. Audited with the device, version and hash only.
- `GET /v1/cases/{case_id}/clock-declarations`: every saved version.
- `GET /v1/cases/{case_id}/clocks/declared?policy=latest_saved`: each device's latest version
  fitted over the current snapshot, for the combined timeline's experimental lane. `policy` is
  required: saved declarations are used only when asked for. A declaration whose logs changed,
  were removed or cannot be read is listed `unavailable` with a fixed reason, never refitted
  on other bytes.

Errors use the repository envelope; no request value, column name or cell is echoed.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import Query, Response
from ryuzaki_core.schemas.clock_fit import SavedClockDeclaration
from ryuzaki_core.schemas.evidence import DIGEST_ID_PATTERN, exhibit_number

from .audit import canonical, sha256_hex
from .cases import CaseIdPath, Store, _audit_failed, _get, cases_router
from .clocks import load_logs, run_fit, sources_of
from .device_logs import check_pin
from .errors import ApiError, error_responses
from .transport_clocks import (
    CaseDeclaredClocksResponse,
    ClockDeclarationList,
    ClockDeclarationSaved,
    ClockDeclarationSaveRequest,
    ClockPolicy,
    DeclaredClockItem,
)

CLOCK_DECLARATIONS_MAX = 500
"""Most saved versions one case keeps (all devices together)."""


def _saved(case: dict[str, Any]) -> list[SavedClockDeclaration]:
    out = [SavedClockDeclaration.model_validate(d) for d in case.get("clock_declarations", [])]
    return sorted(out, key=lambda d: (exhibit_number(d.device_file_id), -d.version))


@cases_router.post(
    "/{case_id}/clock-declarations",
    status_code=201,
    response_model=ClockDeclarationSaved,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Save the next version of a device's clock declaration (experimental)",
)
def save_clock_declaration(
    case_id: CaseIdPath, body: ClockDeclarationSaveRequest, response: Response, store: Store
) -> ClockDeclarationSaved:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    snapshot = check_pin(case, body.snapshot_id)
    loaded = load_logs(store, case_id, case)
    decl = body.declaration
    if decl.device_file_id not in loaded:
        raise ApiError(422, "unknown_file", "The device names no device log of this case.")
    run_fit(decl, case_id, snapshot, loaded)  # resolves every ref and checks the anchors
    stored = decl.model_dump(mode="json")
    try:
        entry, created = store.add_clock_declaration(
            case_id, stored, sha256_hex(canonical(stored)), CLOCK_DECLARATIONS_MAX
        )
    except FileNotFoundError:
        raise ApiError(404, "not_found", "Resource not found.") from None
    except OverflowError:
        raise ApiError(
            409,
            "too_many_declarations",
            f"A case keeps at most {CLOCK_DECLARATIONS_MAX} declaration versions.",
        ) from None
    except OSError:
        raise _audit_failed() from None
    if not created:
        response.status_code = 200
    return ClockDeclarationSaved(
        declaration=SavedClockDeclaration.model_validate(entry), created=created
    )


@cases_router.get(
    "/{case_id}/clock-declarations",
    response_model=ClockDeclarationList,
    responses=error_responses(400, 404),
    summary="Every saved version of the case's clock declarations (experimental)",
)
def list_clock_declarations(
    case_id: CaseIdPath, response: Response, store: Store
) -> ClockDeclarationList:
    response.headers["Cache-Control"] = "no-store"
    return ClockDeclarationList(declarations=_saved(_get(store, case_id)))


@cases_router.get(
    "/{case_id}/clocks/declared",
    response_model=CaseDeclaredClocksResponse,
    responses=error_responses(400, 404, 409, 422),
    summary="Saved clock declarations fitted under an explicit policy (experimental)",
)
def declared_clocks(
    case_id: CaseIdPath,
    response: Response,
    store: Store,
    policy: Annotated[
        ClockPolicy,
        Query(description="`latest_saved`: the latest version of each device's declaration."),
    ],
    snapshot_id: Annotated[str | None, Query(pattern=DIGEST_ID_PATTERN)] = None,
) -> CaseDeclaredClocksResponse:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    snapshot = check_pin(case, snapshot_id)
    loaded = load_logs(store, case_id, case)
    latest: dict[str, SavedClockDeclaration] = {}
    for d in _saved(case):
        latest.setdefault(d.device_file_id, d)
    items = []
    for d in latest.values():
        try:
            result = run_fit(d.body, case_id, snapshot, loaded)
        except ApiError as e:
            items.append(DeclaredClockItem(declaration=d, status="unavailable", reason=e.code))
            continue
        items.append(DeclaredClockItem(declaration=d, status="applied", result=result))
    return CaseDeclaredClocksResponse(
        snapshot=snapshot, policy=policy, sources=sources_of(loaded), items=items
    )
