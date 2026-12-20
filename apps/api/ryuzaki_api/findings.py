"""Case findings (case-first redesign: Findings and Reports).

- `GET    /v1/cases/{case_id}/findings`: every finding, with each reference's status now.
- `POST   /v1/cases/{case_id}/findings`: record one (revision 1).
- `PUT    /v1/cases/{case_id}/findings/{finding_id}`: replace its entries; `base_revision` must
  be the revision the investigator edited (else 409 `finding_conflict`, the case-notes rule).
- `DELETE /v1/cases/{case_id}/findings/{finding_id}?base_revision=`: remove it.
- `POST   /v1/cases/{case_id}/findings/report`: the selected findings as one canonical JSON
  document (`findings-report-v1`), recorded (`findings_report_exported`) before it is returned.
  The case's retention policy is enforced first, as for every export (`?retention_ack=true`).

Storage: `<case>/findings.json` (0600, written atomically under the case store's lock, so it is
deleted and expired with the case). A finding is the investigator's assertion: nothing is
computed. Each save is validated as a whole `CaseFinding` (refs of this case, none repeated), and
every reference the save adds must resolve in the case now (RP01 `resolve_ref`, its codes);
references already kept are not re-checked, so an exhibit deleted later does not block editing:
the list reports it as `source_deleted`. A `from_lead_review` link is accepted only for a lead
review (AI-3) that is promoted now.

Every change is recorded (`finding_saved`, `finding_deleted`) with the finding id, revision,
reference count and the SHA-256 of the finding, never its text. If the trail can't be written
the previous file is restored and nothing is saved (500). While an ER07 review session is
active these routes are refused by the session guard (they read their own storage).
"""

from __future__ import annotations

import json
import logging
import secrets
from typing import Annotated, Any

from fastapi import Path as PathParam
from fastapi import Query, Response
from pydantic import ValidationError
from ryuzaki_core.schemas.evidence import DIGEST_ID_PATTERN
from ryuzaki_core.schemas.findings import CaseFinding

from .audit import canonical, sha256_hex
from .case_manifest import resolve_ref
from .cases import CaseIdPath, CaseStore, Store, _audit_failed, _get, _write_atomic, cases_router
from .errors import ApiError, error_responses, not_found
from .evidence_events import case_snapshot
from .hypotheses import source_statuses
from .lab import RetentionAck, enforce_retention
from .lead_reviews import _load as _load_lead_reviews
from .log_redaction import SafeStr
from .routes import Services, Svc
from .transport import ExportAuditRef
from .transport_findings import (
    FINDINGS_MAX,
    CaseFindingIn,
    CaseFindingOut,
    CaseFindingsResponse,
    CaseFindingUpdate,
    FindingsReportDocument,
    FindingsReportRequest,
    FindingsReportResponse,
)

log = logging.getLogger("ryuzaki_api.findings")

FindingIdPath = Annotated[str, PathParam(pattern=DIGEST_ID_PATTERN)]


# -- storage ----------------------------------------------------------------------------------


def _path(store: CaseStore, case_id: str) -> Any:
    return store._case_dir(case_id) / "findings.json"


def _read_raw(store: CaseStore, case_id: str) -> bytes | None:
    try:
        return bytes(_path(store, case_id).read_bytes())
    except FileNotFoundError:
        return None


def stored_findings(store: CaseStore, case_id: str) -> list[dict[str, Any]]:
    """The kept records `{finding, revision, created_at, saved_at}`, in creation order."""
    raw = _read_raw(store, case_id)
    if raw is None:
        return []
    try:
        records: list[dict[str, Any]] = json.loads(raw)["findings"]
    except (json.JSONDecodeError, KeyError, TypeError):
        log.warning("findings unreadable case=%s", SafeStr(case_id))
        raise ApiError(500, "internal_error", "The case's findings could not be read.") from None
    return records


def _finding(case_id: str, finding_id: str, body: CaseFindingIn) -> CaseFinding:
    try:
        return CaseFinding(case_id=case_id, finding_id=finding_id, **body.model_dump())
    except ValidationError as e:
        err = e.errors()[0]
        msg = str(err.get("msg", "invalid")).removeprefix("Value error, ")
        raise ApiError(422, "invalid_finding", f"The finding is not consistent: {msg}.") from None


def _check_new_refs(
    svc: Services,
    store: CaseStore,
    case: dict[str, Any],
    finding: CaseFinding,
    before: CaseFinding | None,
) -> None:
    kept = {r.artifact_id() for r in before.refs} if before else set()
    for r in finding.refs:
        if r.artifact_id() not in kept:
            resolve_ref(svc, store, case, r)  # 409 / 422 / 404 with RP01's codes


def _check_lead(
    svc: Services, store: CaseStore, finding: CaseFinding, before: CaseFinding | None
) -> None:
    """A lead link is accepted only for a review promoted now (call under the store's lock)."""
    rid = finding.from_lead_review
    if rid is None or (before is not None and before.from_lead_review == rid):
        return
    _, records = _load_lead_reviews(svc, store, finding.case_id)
    rec = next((r for r in records if r["review_id"] == rid), None)
    if rec is None or not rec.get("promoted") or rec["promoted"].get("round") != rec["round"]:
        raise ApiError(
            409,
            "lead_not_promoted",
            "A finding can start from a lead only after you verified and promoted it.",
        )


def _write_and_record(
    store: CaseStore,
    case_id: str,
    records: list[dict[str, Any]],
    event: str,
    finding: CaseFinding,
    revision: int,
) -> None:
    """Write the new file, then the trail entry; restore the old file if the trail fails."""
    path = _path(store, case_id)
    previous = _read_raw(store, case_id)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    _write_atomic(path, json.dumps({"findings": records}, ensure_ascii=False).encode())
    try:
        store.record(
            case_id,
            event,
            finding_id=finding.finding_id,
            finding_revision=revision,
            finding_sha256=sha256_hex(canonical(finding.model_dump(mode="json"))),
            n_sources=len(finding.refs),
        )
    except OSError:
        if previous is None:
            path.unlink(missing_ok=True)
        else:
            _write_atomic(path, previous)
        raise _audit_failed() from None


def _find(records: list[dict[str, Any]], finding_id: str) -> int:
    i = next((i for i, r in enumerate(records) if r["finding"]["finding_id"] == finding_id), None)
    if i is None:
        raise not_found()
    return i


def _check_base(record: dict[str, Any], base: int) -> None:
    if base != record["revision"]:
        raise ApiError(
            409,
            "finding_conflict",
            "This finding was changed in another tab or window after you opened it. "
            "Reload to see the current finding, then add your changes.",
        )


def _out(
    svc: Services, store: CaseStore, case: dict[str, Any], record: dict[str, Any]
) -> CaseFindingOut:
    finding = CaseFinding.model_validate(record["finding"])
    return CaseFindingOut(
        finding=finding,
        revision=record["revision"],
        created_at=record["created_at"],
        saved_at=record["saved_at"],
        sources=source_statuses(svc, store, case, finding.refs),
    )


# -- routes -----------------------------------------------------------------------------------


@cases_router.get(
    "/{case_id}/findings",
    response_model=CaseFindingsResponse,
    responses=error_responses(400, 404),
    summary="The case's findings (investigator assertions, never computed)",
)
def list_findings(
    case_id: CaseIdPath, response: Response, svc: Svc, store: Store
) -> CaseFindingsResponse:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    with store._lock:
        records = stored_findings(store, case_id)
    return CaseFindingsResponse(findings=[_out(svc, store, case, r) for r in records])


@cases_router.post(
    "/{case_id}/findings",
    response_model=CaseFindingOut,
    status_code=201,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Record a finding (recorded as counts and a hash, never its text)",
)
def create_finding(
    case_id: CaseIdPath, body: CaseFindingIn, response: Response, svc: Svc, store: Store
) -> CaseFindingOut:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    finding = _finding(case_id, secrets.token_hex(16), body)
    _check_new_refs(svc, store, case, finding, None)
    with store._lock:
        _check_lead(svc, store, finding, None)
        records = stored_findings(store, case_id)
        if len(records) >= FINDINGS_MAX:
            raise ApiError(409, "too_many_findings", f"A case keeps at most {FINDINGS_MAX}.")
        now = store.now().isoformat()
        record = {
            "finding": finding.model_dump(mode="json"),
            "revision": 1,
            "created_at": now,
            "saved_at": now,
        }
        _write_and_record(store, case_id, [*records, record], "finding_saved", finding, 1)
    log.info("finding recorded case=%s", SafeStr(case_id))
    return _out(svc, store, case, record)


@cases_router.put(
    "/{case_id}/findings/{finding_id}",
    response_model=CaseFindingOut,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Replace a finding's entries (refused if saved elsewhere since)",
)
def update_finding(
    case_id: CaseIdPath,
    finding_id: FindingIdPath,
    body: CaseFindingUpdate,
    response: Response,
    svc: Svc,
    store: Store,
) -> CaseFindingOut:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    finding = _finding(case_id, finding_id, body.finding)
    with store._lock:
        records = stored_findings(store, case_id)
        i = _find(records, finding_id)
        _check_base(records[i], body.base_revision)
        before = CaseFinding.model_validate(records[i]["finding"])
        _check_new_refs(svc, store, case, finding, before)
        _check_lead(svc, store, finding, before)
        revision = records[i]["revision"] + 1
        record = {
            **records[i],
            "finding": finding.model_dump(mode="json"),
            "revision": revision,
            "saved_at": store.now().isoformat(),
        }
        records[i] = record
        _write_and_record(store, case_id, records, "finding_saved", finding, revision)
    log.info("finding saved case=%s", SafeStr(case_id))
    return _out(svc, store, case, record)


@cases_router.delete(
    "/{case_id}/findings/{finding_id}",
    status_code=204,
    responses=error_responses(400, 404, 409, 500),
    summary="Delete a finding (refused if saved elsewhere since)",
)
def delete_finding(
    case_id: CaseIdPath,
    finding_id: FindingIdPath,
    store: Store,
    base_revision: Annotated[int, Query(ge=1)],
) -> Response:
    _get(store, case_id)
    with store._lock:
        records = stored_findings(store, case_id)
        i = _find(records, finding_id)
        _check_base(records[i], base_revision)
        finding = CaseFinding.model_validate(records[i]["finding"])
        rest = records[:i] + records[i + 1 :]
        _write_and_record(store, case_id, rest, "finding_deleted", finding, records[i]["revision"])
    log.info("finding deleted case=%s", SafeStr(case_id))
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@cases_router.post(
    "/{case_id}/findings/report",
    response_model=FindingsReportResponse,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="The selected findings as one canonical JSON report (recorded; never message text)",
)
def findings_report(
    case_id: CaseIdPath,
    body: FindingsReportRequest,
    svc: Svc,
    store: Store,
    retention_ack: RetentionAck = False,
) -> Response:
    case = _get(store, case_id)
    if len(set(body.finding_ids)) != len(body.finding_ids):
        raise ApiError(422, "invalid_selection", "A finding is selected twice.")
    enforce_retention(store, case_id, "export", retention_ack)
    with store._lock:
        records = stored_findings(store, case_id)
    by_id = {r["finding"]["finding_id"]: r for r in records}
    missing = [f for f in body.finding_ids if f not in by_id]
    if missing:
        raise ApiError(409, "finding_not_found", "A selected finding is no longer in the case.")
    doc = FindingsReportDocument(
        case_id=case_id,
        snapshot=case_snapshot(case),
        findings=[_out(svc, store, case, by_id[f]) for f in body.finding_ids],
    )
    digest = sha256_hex(canonical(doc.model_dump(mode="json")))
    try:
        entry = store.record(
            case_id,
            "findings_report_exported",
            snapshot_id=doc.snapshot.snapshot_id,
            export_sha256=digest,
            n_items=len(doc.findings),
        )
    except OSError:
        raise _audit_failed() from None
    out = FindingsReportResponse(
        document=doc,
        document_sha256=digest,
        audit=ExportAuditRef(
            event="findings_report_exported", seq=entry["seq"], entry_sha256=entry["entry_sha256"]
        ),
    )
    log.info("findings report exported case=%s", SafeStr(case_id))
    return Response(
        canonical(out.model_dump(mode="json")).encode(),
        media_type="application/json",
        headers={"Cache-Control": "no-store"},
    )
