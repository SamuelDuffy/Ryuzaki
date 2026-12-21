"""Evidence-first review of case notes: the second pass of an investigation job.

- `GET  /v1/cases/{case_id}/investigations/{job_id}/notes-review`: the frozen evidence pass,
  the notes authorization and the reconciliation (ids, refs, states and digests only).
- `PUT  /v1/cases/{case_id}/investigations/{job_id}/notes-authorization`: the examiner's
  explicit permission for the second pass to read notes: a stated purpose
  (`reconcile_with_notes`), the sources (case notes, artifact notes, findings, hypotheses) and
  the exhibits (never wider than the job's). Recorded on the job and in the trail. It can be
  replaced until the reconciliation runs, then it is fixed (409 `reconciliation_already_run`).
- `POST /v1/cases/{case_id}/investigations/{job_id}/reconcile`: run the second pass once. It
  needs the frozen evidence pass (409 `evidence_pass_not_frozen`), the stored drafts to match
  the freeze (409 `evidence_pass_changed`) and an authorization (409 `notes_not_authorized`).

The evidence pass is AI-1's `POST .../run`; it freezes its findings when it ends
(`investigations.freeze_evidence_pass`). Notes are unreachable during it: its tools have no
notes method, and the notes tools refuse every call until the stored record holds the freeze
the pass was opened on (`investigation_notes_tools.py`). The agent has no route: only the
examiner authorizes, and the agent reads only what the stored authorization names.

Storage: the job's record in `<case>/investigations.json` gains `notes_authorization` and
`notes_reconciliation`. Audited: `investigation_notes_authorized` and
`investigation_notes_reconciled` with ids, sources, counts and digests, never a query, a note,
a finding's text or a lead's text.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import Response
from pydantic import ValidationError
from ryuzaki_core.schemas.evidence import digest_id
from ryuzaki_core.schemas.investigation import InvestigationJob
from ryuzaki_core.schemas.investigation_notes import (
    NOTES_ROLE,
    EvidencePassFreeze,
    NotesAuthorization,
    NotesReconciliation,
)
from ryuzaki_core.schemas.investigation_v2 import load_lead_draft

from .audit import canonical, sha256_hex
from .cases import CaseIdPath, Store, _get, cases_router
from .errors import ApiError, error_responses
from .investigation_reconcile import run_reconciliation
from .investigations import JobIdPath, _find, _records, _write
from .log_redaction import SafeStr
from .routes import Svc
from .transport_investigation_notes import InvestigationNotesReviewOut, NotesAuthorizationIn

log = logging.getLogger("ryuzaki_api.investigation_notes")


def _freeze(record: dict[str, Any]) -> tuple[EvidencePassFreeze | None, bool]:
    """The stored freeze (None when absent or not matching its digest) and whether the stored
    drafts still match it."""
    raw = record.get("freeze")
    if not raw:
        return None, False
    try:
        freeze = EvidencePassFreeze.model_validate(raw)
    except ValidationError:
        return None, False
    try:
        drafts = [load_lead_draft(x).draft_digest() for x in record.get("leads", [])]
    except ValidationError:
        return freeze, False
    return freeze, drafts == [x.draft_digest for x in freeze.leads]


def _out(job_id: str, record: dict[str, Any]) -> InvestigationNotesReviewOut:
    freeze, intact = _freeze(record)
    auth = record.get("notes_authorization")
    rec = record.get("notes_reconciliation")
    return InvestigationNotesReviewOut(
        job_id=job_id,
        freeze=freeze,
        freeze_intact=intact,
        authorization=NotesAuthorization.model_validate(auth) if auth else None,
        reconciliation=NotesReconciliation.model_validate(rec) if rec else None,
    )


@cases_router.get(
    "/{case_id}/investigations/{job_id}/notes-review",
    response_model=InvestigationNotesReviewOut,
    responses=error_responses(400, 404, 500),
    summary="A job's frozen evidence pass, notes authorization and reconciliation (no text)",
)
def get_notes_review(
    case_id: CaseIdPath, job_id: JobIdPath, response: Response, store: Store
) -> InvestigationNotesReviewOut:
    response.headers["Cache-Control"] = "no-store"
    _get(store, case_id)
    with store._lock:
        records = _records(store, case_id)
        record = records[_find(records, job_id)]
    return _out(job_id, record)


@cases_router.put(
    "/{case_id}/investigations/{job_id}/notes-authorization",
    response_model=InvestigationNotesReviewOut,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Authorize the second pass to read notes for a stated purpose and scope",
)
def put_notes_authorization(
    case_id: CaseIdPath,
    job_id: JobIdPath,
    body: NotesAuthorizationIn,
    response: Response,
    store: Store,
) -> InvestigationNotesReviewOut:
    response.headers["Cache-Control"] = "no-store"
    _get(store, case_id)
    with store._lock:
        records = _records(store, case_id)
        i = _find(records, job_id)
        record = records[i]
        job = InvestigationJob.model_validate(record["job"])
        if record.get("notes_reconciliation"):
            raise ApiError(
                409,
                "reconciliation_already_run",
                "This job's notes were already reconciled; its authorization is fixed.",
            )
        exhibits = body.exhibits or list(job.authorized_exhibits)
        if any(f not in job.authorized_exhibits for f in exhibits):
            raise ApiError(
                422,
                "notes_scope_too_wide",
                "Notes can be authorized only for the job's own exhibits.",
            )
        content = {
            "job_id": job.job_id,
            "case_id": job.case_id,
            "purpose": body.purpose,
            "role": NOTES_ROLE,
            "sources": body.sources,
            "exhibits": exhibits,
            "authorized_at": store.now().isoformat(),
        }
        try:
            auth = NotesAuthorization(authorization_id=digest_id(content), **content)
        except ValidationError:
            raise ApiError(
                422, "invalid_notes_authorization", "The notes authorization is not valid."
            ) from None
        records[i] = {**record, "notes_authorization": auth.model_dump(mode="json")}
        _write(
            store,
            case_id,
            records,
            "investigation_notes_authorized",
            investigation_id=job.job_id,
            authorization_id=auth.authorization_id,
            purpose=auth.purpose,
            role=auth.role,
            sources=list(auth.sources),
            n_exhibits=len(auth.exhibits),
        )
        record = records[i]
    log.info("investigation notes authorized case=%s", SafeStr(case_id))
    return _out(job_id, record)


@cases_router.post(
    "/{case_id}/investigations/{job_id}/reconcile",
    response_model=InvestigationNotesReviewOut,
    responses=error_responses(400, 404, 409, 500),
    summary="Reconcile the frozen evidence pass with the authorized notes, once",
)
def reconcile_notes(
    case_id: CaseIdPath, job_id: JobIdPath, response: Response, svc: Svc, store: Store
) -> InvestigationNotesReviewOut:
    response.headers["Cache-Control"] = "no-store"
    _get(store, case_id)
    with store._lock:
        records = _records(store, case_id)
        record = records[_find(records, job_id)]
    if record.get("notes_reconciliation"):
        raise ApiError(409, "reconciliation_already_run", "This job's notes were reconciled.")
    if not record.get("run") or not record.get("freeze"):
        raise ApiError(
            409,
            "evidence_pass_not_frozen",
            "Run the evidence pass first: notes are compared only with a frozen evidence pass.",
        )
    freeze, intact = _freeze(record)
    if freeze is None or not intact:
        raise ApiError(
            409,
            "evidence_pass_changed",
            "The stored evidence pass no longer matches its freeze; it cannot be reconciled.",
        )
    if not record.get("notes_authorization"):
        raise ApiError(
            409,
            "notes_not_authorized",
            "Authorize the notes this job may read, and for what purpose, first.",
        )
    job = InvestigationJob.model_validate(record["job"])
    auth = NotesAuthorization.model_validate(record["notes_authorization"])
    leads = [load_lead_draft(x) for x in record.get("leads", [])]

    def stored() -> dict[str, Any] | None:
        with store._lock:
            jobs = _records(store, case_id)
            return next((r for r in jobs if r["job"]["job_id"] == job_id), None)

    result = run_reconciliation(svc, store, job, freeze, leads, auth, stored)
    with store._lock:
        records = _records(store, case_id)
        i = _find(records, job_id)
        if records[i].get("notes_reconciliation"):
            raise ApiError(409, "reconciliation_already_run", "This job's notes were reconciled.")
        if records[i].get("notes_authorization") != record["notes_authorization"]:
            raise ApiError(
                409, "notes_authorization_changed", "The notes authorization changed; run again."
            )
        records[i] = {**records[i], "notes_reconciliation": result.model_dump(mode="json")}
        counts = result.counts()
        _write(
            store,
            case_id,
            records,
            "investigation_notes_reconciled",
            investigation_id=job.job_id,
            freeze_digest=result.freeze_digest,
            authorization_id=result.authorization_id,
            status=result.status,
            reason=result.reason,
            n_rows=len(result.rows),
            n_already_recorded=counts["already_recorded"],
            n_independently_supported=counts["independently_supported"],
            n_contradicted=counts["contradicted"],
            n_not_addressed=counts["not_addressed"],
            n_prior_records=result.n_prior_records,
            prior_records_digest=result.prior_records_digest,
            n_tool_calls=len(result.evidence_tool_calls),
            n_notes_tool_calls=len(result.notes_tool_calls),
            notes_tool_calls_sha256=sha256_hex(
                canonical([c.model_dump(mode="json") for c in result.notes_tool_calls])
            ),
            rows_digest=digest_id([r.model_dump(mode="json") for r in result.rows]),
        )
        record = records[i]
    log.info(
        "investigation notes reconciled case=%s status=%s",
        SafeStr(case_id),
        SafeStr(result.status),
    )
    return _out(job_id, record)
