"""Acquisition recommendations for information gain (examination review ER06).

- `GET    /v1/cases/{case_id}/acquisitions`: every declared plan, each with its ranking
  computed now from the plan alone (`AcquisitionRanking`, derived_measurement from declared
  probabilities).
- `PUT    /v1/cases/{case_id}/acquisitions/{matrix_id}`: create or replace the plan of one ER04
  hypothesis matrix; `base_revision` is None for a new plan, else the revision edited (else
  409 `acquisitions_conflict`, the case-notes rule).
- `DELETE /v1/cases/{case_id}/acquisitions/{matrix_id}?base_revision=`: remove it.

A plan is the examiner's declaration: a prior for each hypothesis of the matrix (exactly those
hypotheses), candidate acquisitions with costs, authorization and outcome probabilities, and
the sensitivity sweep. A candidate's `test_id` must name a test of the matrix. The matrix's
revision at save time is recorded; if its hypotheses change later the ranking is inconclusive
(`hypotheses_changed`) until the plan is saved again.

Nothing is acted on: the ranking is information for the examiner, who decides. Storage:
`<case>/acquisitions.json` (0600, atomic, under the case store's lock; deleted with the case).
Every change is recorded (`acquisitions_saved`, `acquisitions_deleted`) with ids, counts and the
plan's SHA-256, never its text. If the trail can't be written the previous file is restored
and nothing is saved (500).
"""

from __future__ import annotations

import json
import logging
from typing import Annotated, Any

from fastapi import Path as PathParam
from fastapi import Query, Response
from pydantic import ValidationError
from textstyle_core.acquisitions import rank_plan
from textstyle_core.schemas.acquisitions import AcquisitionPlan
from textstyle_core.schemas.evidence import DIGEST_ID_PATTERN

from .audit import canonical, sha256_hex
from .cases import CaseIdPath, CaseStore, Store, _audit_failed, _get, _write_atomic, cases_router
from .errors import ApiError, error_responses, not_found
from .hypotheses import stored_matrices
from .log_redaction import SafeStr
from .transport_acquisitions import (
    AcquisitionPlanIn,
    AcquisitionPlanOut,
    AcquisitionPlansResponse,
    AcquisitionPlanUpdate,
)

log = logging.getLogger("textstyle_api.acquisitions")

MatrixIdPath = Annotated[str, PathParam(pattern=DIGEST_ID_PATTERN)]


# -- storage ----------------------------------------------------------------------------------


def _path(store: CaseStore, case_id: str) -> Any:
    return store._case_dir(case_id) / "acquisitions.json"


def _read_raw(store: CaseStore, case_id: str) -> bytes | None:
    try:
        return bytes(_path(store, case_id).read_bytes())
    except FileNotFoundError:
        return None


def _stored(store: CaseStore, case_id: str) -> list[dict[str, Any]]:
    raw = _read_raw(store, case_id)
    if raw is None:
        return []
    try:
        records: list[dict[str, Any]] = json.loads(raw)["plans"]
    except (json.JSONDecodeError, KeyError, TypeError):
        log.warning("acquisitions unreadable case=%s", SafeStr(case_id))
        raise ApiError(
            500, "internal_error", "The case's acquisition inputs could not be read."
        ) from None
    return records


def _sha(plan: AcquisitionPlan) -> str:
    return sha256_hex(canonical(plan.model_dump(mode="json")))


def _invalid(msg: str) -> ApiError:
    return ApiError(422, "invalid_acquisitions", f"The acquisition inputs are not usable: {msg}.")


def _plan(
    case_id: str, matrix_id: str, matrix: dict[str, Any], body: AcquisitionPlanIn
) -> AcquisitionPlan:
    m = matrix["matrix"]
    hids = [h["hypothesis_id"] for h in m["hypotheses"]]
    if sorted(p.hypothesis_id for p in body.priors) != sorted(hids):
        raise _invalid("the priors must name each hypothesis of the matrix once")
    tests = {t["test_id"] for t in m["tests"]}
    for c in body.candidates:
        if c.test_id is not None and c.test_id not in tests:
            raise _invalid(f"{c.candidate_id} names unknown test {c.test_id}")
    try:
        return AcquisitionPlan(
            case_id=case_id,
            matrix_id=matrix_id,
            matrix_revision=matrix["revision"],
            **body.model_dump(),
        )
    except ValidationError as e:
        # The validator's messages name entry ids only; pydantic's own name the constraint.
        msg = str(e.errors()[0].get("msg", "invalid")).removeprefix("Value error, ")
        raise _invalid(msg) from None


def _write_and_record(
    store: CaseStore,
    case_id: str,
    records: list[dict[str, Any]],
    event: str,
    plan: AcquisitionPlan,
    revision: int,
) -> None:
    """Write the new file, then the trail entry; restore the old file if the trail fails."""
    path = _path(store, case_id)
    previous = _read_raw(store, case_id)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    _write_atomic(path, json.dumps({"plans": records}, ensure_ascii=False).encode())
    try:
        store.record(
            case_id,
            event,
            matrix_id=plan.matrix_id,
            matrix_revision=plan.matrix_revision,
            plan_revision=revision,
            plan_sha256=_sha(plan),
            n_hypotheses=len(plan.priors),
            n_candidates=len(plan.candidates),
            n_authorized=sum(1 for c in plan.candidates if c.authorized),
        )
    except OSError:
        if previous is None:
            path.unlink(missing_ok=True)
        else:
            _write_atomic(path, previous)
        raise _audit_failed() from None


def _index(records: list[dict[str, Any]], matrix_id: str) -> int | None:
    return next((i for i, r in enumerate(records) if r["plan"]["matrix_id"] == matrix_id), None)


def _conflict() -> ApiError:
    return ApiError(
        409,
        "acquisitions_conflict",
        "These acquisition inputs were changed in another tab or window after you opened them. "
        "Reload to see the current inputs, then add your changes.",
    )


# -- output -----------------------------------------------------------------------------------


def _out(record: dict[str, Any], matrices: dict[str, dict[str, Any]]) -> AcquisitionPlanOut:
    plan = AcquisitionPlan.model_validate(record["plan"])
    m = matrices.get(plan.matrix_id)
    hids = [h["hypothesis_id"] for h in m["matrix"]["hypotheses"]] if m else None
    ranking = rank_plan(
        plan, plan_revision=record["revision"], plan_sha256=_sha(plan), matrix_hypothesis_ids=hids
    )
    return AcquisitionPlanOut(
        plan=plan,
        revision=record["revision"],
        created_at=record["created_at"],
        saved_at=record["saved_at"],
        matrix_revision_now=m["revision"] if m else None,
        ranking=ranking,
    )


def _matrices(store: CaseStore, case_id: str) -> dict[str, dict[str, Any]]:
    return {r["matrix"]["matrix_id"]: r for r in stored_matrices(store, case_id)}


# -- routes -----------------------------------------------------------------------------------


@cases_router.get(
    "/{case_id}/acquisitions",
    response_model=AcquisitionPlansResponse,
    responses=error_responses(400, 404),
    summary="Declared acquisition inputs and their information-gain ranking (from declared "
    "probabilities, not evidence)",
)
def list_acquisitions(
    case_id: CaseIdPath, response: Response, store: Store
) -> AcquisitionPlansResponse:
    response.headers["Cache-Control"] = "no-store"
    _get(store, case_id)
    with store._lock:
        records = _stored(store, case_id)
        matrices = _matrices(store, case_id)
    return AcquisitionPlansResponse(plans=[_out(r, matrices) for r in records])


@cases_router.put(
    "/{case_id}/acquisitions/{matrix_id}",
    response_model=AcquisitionPlanOut,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Declare a hypothesis matrix's acquisition inputs (recorded as counts and a hash)",
)
def save_acquisitions(
    case_id: CaseIdPath,
    matrix_id: MatrixIdPath,
    body: AcquisitionPlanUpdate,
    response: Response,
    store: Store,
) -> AcquisitionPlanOut:
    response.headers["Cache-Control"] = "no-store"
    _get(store, case_id)
    with store._lock:
        matrices = _matrices(store, case_id)
        if matrix_id not in matrices:
            raise not_found()
        plan = _plan(case_id, matrix_id, matrices[matrix_id], body.inputs)
        records = _stored(store, case_id)
        i = _index(records, matrix_id)
        current = None if i is None else records[i]["revision"]
        if body.base_revision != current:
            raise _conflict()
        now = store.now().isoformat()
        revision = (current or 0) + 1
        record = {
            "plan": plan.model_dump(mode="json"),
            "revision": revision,
            "created_at": now if i is None else records[i]["created_at"],
            "saved_at": now,
        }
        if i is None:
            records.append(record)
        else:
            records[i] = record
        _write_and_record(store, case_id, records, "acquisitions_saved", plan, revision)
    log.info("acquisitions saved case=%s", SafeStr(case_id))
    return _out(record, matrices)


@cases_router.delete(
    "/{case_id}/acquisitions/{matrix_id}",
    status_code=204,
    responses=error_responses(400, 404, 409, 500),
    summary="Delete a hypothesis matrix's acquisition inputs (refused if saved elsewhere since)",
)
def delete_acquisitions(
    case_id: CaseIdPath,
    matrix_id: MatrixIdPath,
    store: Store,
    base_revision: Annotated[int, Query(ge=1)],
) -> Response:
    _get(store, case_id)
    with store._lock:
        records = _stored(store, case_id)
        i = _index(records, matrix_id)
        if i is None:
            raise not_found()
        if records[i]["revision"] != base_revision:
            raise _conflict()
        plan = AcquisitionPlan.model_validate(records[i]["plan"])
        rest = records[:i] + records[i + 1 :]
        _write_and_record(
            store, case_id, rest, "acquisitions_deleted", plan, records[i]["revision"]
        )
    log.info("acquisitions deleted case=%s", SafeStr(case_id))
    return Response(status_code=204, headers={"Cache-Control": "no-store"})
