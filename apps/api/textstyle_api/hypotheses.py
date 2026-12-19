"""Competing hypothesis matrices of a case (examination review ER04).

- `GET    /v1/cases/{case_id}/hypotheses`: every matrix, with each source ref's status now.
- `POST   /v1/cases/{case_id}/hypotheses`: create one (revision 1).
- `PUT    /v1/cases/{case_id}/hypotheses/{matrix_id}`: replace its entries; `base_revision`
  must be the revision the examiner edited (else 409 `hypotheses_conflict`, the case-notes rule).
- `DELETE /v1/cases/{case_id}/hypotheses/{matrix_id}?base_revision=`: remove it.

Storage: `<case>/hypotheses.json` (0600, written atomically under the case store's lock, so it
is deleted and expired with the case). The entries are examiner assertions: nothing is
computed or scored. Each save is validated as a whole `HypothesisMatrix` (consistent ids, roles
and cross-references, refs of this case only) and every source ref the save adds must resolve
in the case now (RP01 `resolve_ref`, its codes); refs already kept are not re-checked on save,
so an exhibit deleted later does not block editing: the list reports it as `source_deleted`.

Every change is recorded (`hypotheses_saved`, `hypotheses_deleted`) with the matrix id,
revision, entry counts and the SHA-256 of the matrix, never its text. If the trail can't be
written the previous file is restored and nothing is saved (500).
"""

from __future__ import annotations

import json
import logging
import secrets
from typing import Annotated, Any

from fastapi import Path as PathParam
from fastapi import Query, Response
from pydantic import ValidationError
from textstyle_core.schemas.artifacts import ArtifactRef, ResolveStatus
from textstyle_core.schemas.evidence import DIGEST_ID_PATTERN
from textstyle_core.schemas.hypotheses import HypothesisMatrix

from .audit import canonical, sha256_hex
from .case_manifest import resolve_ref
from .cases import CaseIdPath, CaseStore, Store, _audit_failed, _get, _write_atomic, cases_router
from .errors import ApiError, error_responses, not_found
from .log_redaction import SafeStr
from .routes import Services, Svc
from .transport_hypotheses import (
    MATRICES_MAX,
    HypothesisMatricesResponse,
    HypothesisMatrixIn,
    HypothesisMatrixOut,
    HypothesisMatrixUpdate,
    HypothesisSourceStatus,
)

log = logging.getLogger("textstyle_api.hypotheses")

MatrixIdPath = Annotated[str, PathParam(pattern=DIGEST_ID_PATTERN)]

_STATUS: dict[str, ResolveStatus] = {
    "ref_other_case": "ref_other_case",
    "source_deleted": "source_deleted",
    "revision_incompatible": "revision_incompatible",
    "source_unavailable": "source_unavailable",
    "locator_unsupported": "locator_unsupported",
    "ref_not_found": "locator_out_of_range",
}


# -- storage ----------------------------------------------------------------------------------


def _path(store: CaseStore, case_id: str) -> Any:
    return store._case_dir(case_id) / "hypotheses.json"


def _read_raw(store: CaseStore, case_id: str) -> bytes | None:
    try:
        return bytes(_path(store, case_id).read_bytes())
    except FileNotFoundError:
        return None


def stored_matrices(store: CaseStore, case_id: str) -> list[dict[str, Any]]:
    """The kept records `{matrix, revision, created_at, saved_at}`, in creation order."""
    raw = _read_raw(store, case_id)
    if raw is None:
        return []
    try:
        records: list[dict[str, Any]] = json.loads(raw)["matrices"]
    except (json.JSONDecodeError, KeyError, TypeError):
        log.warning("hypotheses unreadable case=%s", SafeStr(case_id))
        raise ApiError(500, "internal_error", "The case's hypotheses could not be read.") from None
    return records


def _matrix(case_id: str, matrix_id: str, body: HypothesisMatrixIn) -> HypothesisMatrix:
    try:
        return HypothesisMatrix(case_id=case_id, matrix_id=matrix_id, **body.model_dump())
    except ValidationError as e:
        # The validator's messages name entry ids only; pydantic's own name the constraint.
        err = e.errors()[0]
        msg = str(err.get("msg", "invalid")).removeprefix("Value error, ")
        raise ApiError(
            422, "invalid_hypotheses", f"The hypotheses are not consistent: {msg}."
        ) from None


def _check_new_refs(
    svc: Services,
    store: CaseStore,
    case: dict[str, Any],
    matrix: HypothesisMatrix,
    before: HypothesisMatrix | None,
) -> None:
    kept = {r.artifact_id() for r in before.sources()} if before else set()
    for r in matrix.sources():
        if r.artifact_id() not in kept:
            resolve_ref(svc, store, case, r)  # 409 / 422 / 404 with RP01's codes


def _write_and_record(
    store: CaseStore,
    case_id: str,
    records: list[dict[str, Any]],
    event: str,
    matrix: HypothesisMatrix,
    revision: int,
) -> None:
    """Write the new file, then the trail entry; restore the old file if the trail fails."""
    path = _path(store, case_id)
    previous = _read_raw(store, case_id)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    _write_atomic(path, json.dumps({"matrices": records}, ensure_ascii=False).encode())
    try:
        store.record(
            case_id,
            event,
            matrix_id=matrix.matrix_id,
            matrix_revision=revision,
            matrix_sha256=sha256_hex(canonical(matrix.model_dump(mode="json"))),
            n_hypotheses=len(matrix.hypotheses),
            n_observations=len(matrix.observations),
            n_tests=len(matrix.tests),
            n_uncertainties=len(matrix.uncertainties),
            n_sources=len({r.artifact_id() for r in matrix.sources()}),
        )
    except OSError:
        if previous is None:
            path.unlink(missing_ok=True)
        else:
            _write_atomic(path, previous)
        raise _audit_failed() from None


def _find(records: list[dict[str, Any]], matrix_id: str) -> int:
    i = next((i for i, r in enumerate(records) if r["matrix"]["matrix_id"] == matrix_id), None)
    if i is None:
        raise not_found()
    return i


def _check_base(record: dict[str, Any], base: int) -> None:
    if base != record["revision"]:
        raise ApiError(
            409,
            "hypotheses_conflict",
            "These hypotheses were changed in another tab or window after you opened them. "
            "Reload to see the current entries, then add your changes.",
        )


# -- output -----------------------------------------------------------------------------------


def source_statuses(
    svc: Services, store: CaseStore, case: dict[str, Any], refs: list[ArtifactRef]
) -> list[HypothesisSourceStatus]:
    out: dict[str, HypothesisSourceStatus] = {}
    for r in refs:
        aid = r.artifact_id()
        if aid in out:
            continue
        try:
            resolve_ref(svc, store, case, r)
            status: ResolveStatus = "ok"
        except ApiError as e:
            status = _STATUS.get(e.code, "source_unavailable")
        out[aid] = HypothesisSourceStatus(artifact_id=aid, file_id=r.file_id, status=status)
    return list(out.values())


def _out(
    svc: Services, store: CaseStore, case: dict[str, Any], record: dict[str, Any]
) -> HypothesisMatrixOut:
    matrix = HypothesisMatrix.model_validate(record["matrix"])
    return HypothesisMatrixOut(
        matrix=matrix,
        revision=record["revision"],
        created_at=record["created_at"],
        saved_at=record["saved_at"],
        sources=source_statuses(svc, store, case, matrix.sources()),
    )


# -- routes -----------------------------------------------------------------------------------


@cases_router.get(
    "/{case_id}/hypotheses",
    response_model=HypothesisMatricesResponse,
    responses=error_responses(400, 404),
    summary="The case's competing hypothesis matrices (examiner assertions, never computed)",
)
def list_hypotheses(
    case_id: CaseIdPath, response: Response, svc: Svc, store: Store
) -> HypothesisMatricesResponse:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    with store._lock:
        records = stored_matrices(store, case_id)
    return HypothesisMatricesResponse(matrices=[_out(svc, store, case, r) for r in records])


@cases_router.post(
    "/{case_id}/hypotheses",
    response_model=HypothesisMatrixOut,
    status_code=201,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Create a hypothesis matrix (recorded as counts and a hash, never its text)",
)
def create_hypotheses(
    case_id: CaseIdPath, body: HypothesisMatrixIn, response: Response, svc: Svc, store: Store
) -> HypothesisMatrixOut:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    matrix = _matrix(case_id, secrets.token_hex(16), body)
    _check_new_refs(svc, store, case, matrix, None)
    with store._lock:
        records = stored_matrices(store, case_id)
        if len(records) >= MATRICES_MAX:
            raise ApiError(
                409, "too_many_matrices", f"A case keeps at most {MATRICES_MAX} matrices."
            )
        now = store.now().isoformat()
        record = {
            "matrix": matrix.model_dump(mode="json"),
            "revision": 1,
            "created_at": now,
            "saved_at": now,
        }
        _write_and_record(store, case_id, [*records, record], "hypotheses_saved", matrix, 1)
    log.info("hypotheses created case=%s", SafeStr(case_id))
    return _out(svc, store, case, record)


@cases_router.put(
    "/{case_id}/hypotheses/{matrix_id}",
    response_model=HypothesisMatrixOut,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Replace a hypothesis matrix's entries (refused if saved elsewhere since)",
)
def update_hypotheses(
    case_id: CaseIdPath,
    matrix_id: MatrixIdPath,
    body: HypothesisMatrixUpdate,
    response: Response,
    svc: Svc,
    store: Store,
) -> HypothesisMatrixOut:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    matrix = _matrix(case_id, matrix_id, body.matrix)
    with store._lock:
        records = stored_matrices(store, case_id)
        i = _find(records, matrix_id)
        _check_base(records[i], body.base_revision)
        before = HypothesisMatrix.model_validate(records[i]["matrix"])
        _check_new_refs(svc, store, case, matrix, before)
        revision = records[i]["revision"] + 1
        record = {
            **records[i],
            "matrix": matrix.model_dump(mode="json"),
            "revision": revision,
            "saved_at": store.now().isoformat(),
        }
        records[i] = record
        _write_and_record(store, case_id, records, "hypotheses_saved", matrix, revision)
    log.info("hypotheses saved case=%s", SafeStr(case_id))
    return _out(svc, store, case, record)


@cases_router.delete(
    "/{case_id}/hypotheses/{matrix_id}",
    status_code=204,
    responses=error_responses(400, 404, 409, 500),
    summary="Delete a hypothesis matrix (refused if saved elsewhere since)",
)
def delete_hypotheses(
    case_id: CaseIdPath,
    matrix_id: MatrixIdPath,
    store: Store,
    base_revision: Annotated[int, Query(ge=1)],
) -> Response:
    _get(store, case_id)
    with store._lock:
        records = stored_matrices(store, case_id)
        i = _find(records, matrix_id)
        _check_base(records[i], base_revision)
        matrix = HypothesisMatrix.model_validate(records[i]["matrix"])
        rest = records[:i] + records[i + 1 :]
        _write_and_record(
            store, case_id, rest, "hypotheses_deleted", matrix, records[i]["revision"]
        )
    log.info("hypotheses deleted case=%s", SafeStr(case_id))
    return Response(status_code=204, headers={"Cache-Control": "no-store"})
