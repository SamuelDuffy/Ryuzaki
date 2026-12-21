"""The unified examiner report and its retained exports (FF12).

- `POST /v1/cases/{case_id}/examiner-reports`: issue a report of the selected findings. Every
  cited record is resolved through the shared citation resolver (`citations.resolve_citation`)
  and packaged once through the RP09 exhibit builder (`exhibit_package.build_package`), with
  only the originals, previews, redacted copies and note text the examiner opted in to. The ZIP
  (`report.json`, `report.html`, `citations.json`, `exhibit/…`, `SHA256SUMS`; see
  `transport_examiner_report`) passes the offline verifier (`report_verify`) before it is kept,
  is written once (never overwritten) under `<case>/examiner-reports/`, and is recorded
  (`examiner_report_issued`: report id, snapshot, report and ZIP SHA-256, counts) before the
  record is returned. A citation that no longer resolves refuses the report (409
  `citations_unavailable`) unless `accept_unavailable` lists it with its reason.
- `GET  .../examiner-reports`: the retained export records, newest first.
- `GET  .../examiner-reports/{report_id}`: reopen one. The kept ZIP is hashed again and compared
  with the trail entry that recorded it (`verified`, `changed` or `missing`); only a verified
  report returns its retained `report.json`. Each cited record is resolved again now, so a ref
  that expired since (deleted, replaced, revoked) is listed with its reason, beside the report
  exactly as it was issued.
- `GET  .../examiner-reports/{report_id}/download?part=zip|html`: the exact retained bytes
  (the ZIP, or the `report.html` inside it), only after the same integrity check (409
  `report_changed` otherwise), and recorded (`examiner_report_downloaded`).

Retention: issuing and downloading are exports (`export`; `share` when the report carries
originals, derivatives or note text), so the case's policy is enforced first. Nothing here is
computed: findings are the examiner's assertions. No message text is copied, and nothing but
ids, counts and hashes reaches the logs or the trail. While an ER07 review session is active
these routes are refused by the session guard.
"""

from __future__ import annotations

import json
import logging
import secrets
from typing import Annotated, Any, Literal

from fastapi import Path as PathParam
from fastapi import Query, Response
from pydantic import ValidationError
from ryuzaki_core.ingest.image_preview import PREVIEW_REVISION
from ryuzaki_core.schemas.artifacts import ArtifactRef
from ryuzaki_core.schemas.citations import CITATION_SCHEMA_VERSION
from ryuzaki_core.schemas.evidence import DIGEST_ID_PATTERN
from ryuzaki_core.schemas.findings import CaseFinding

from . import report_verify
from .audit import canonical, sha256_hex
from .cases import (
    CaseIdPath,
    CaseStore,
    Store,
    _audit_failed,
    _get,
    _write_atomic,
    _write_new,
    cases_router,
)
from .citations import resolve_citation
from .errors import ApiError, error_responses, not_found
from .evidence_events import case_snapshot
from .examiner_report_html import RENDERER_REVISION, render
from .exhibit_package import _approved_copies, _plan_item, _review, _select, _zip, build_package
from .exhibit_verify import _read_zip
from .exhibit_viewer import VIEWER_REVISION
from .findings import stored_findings
from .lab import RetentionAck, enforce_retention
from .log_redaction import SafeStr
from .routes import Services, Svc
from .transport import ExportAuditRef
from .transport_examiner_report import (
    REPORTS_MAX,
    ExaminerReportDocument,
    ExaminerReportIssued,
    ExaminerReportList,
    ExaminerReportPlan,
    ExaminerReportPlanIn,
    ExaminerReportRecord,
    ExaminerReportReopened,
    ExaminerReportRequest,
    ReportExhibitLink,
    ReportFinding,
    ReportInclusions,
    ReportIntegrity,
    ReportMethod,
    ReportPlanRecord,
    ReportRecord,
)
from .transport_exhibit import EXHIBIT_ITEMS_MAX, ExhibitPackageRequest, PackageCheck

log = logging.getLogger("ryuzaki_api.examiner_report")

ReportIdPath = Annotated[str, PathParam(pattern=DIGEST_ID_PATTERN)]

LIMITS = (
    "Investigator findings with their cited records. A finding is the examiner's assertion: "
    "nothing in this report is computed, scored or inferred. Each record is a reference "
    "(exhibit, SHA-256, reading revision and position) resolved through the shared citation "
    "resolver when the report was issued; a record that did not resolve is listed with its "
    "reason. Originals, previews, redacted copies and note text are present only where the "
    "examiner opted in; message text is never copied into the report. Review states, tags and "
    "notes are the examiner's records. The hashes show that the files are unchanged since the "
    "report was issued; they are not a signature. Compare the ZIP's SHA-256 with the case "
    "history entry that recorded the report."
)


# -- storage ----------------------------------------------------------------------------------


def _dir(store: CaseStore, case_id: str) -> Any:
    return store._case_dir(case_id) / "examiner-reports"


def _index_path(store: CaseStore, case_id: str) -> Any:
    return _dir(store, case_id) / "index.json"


def _zip_path(store: CaseStore, case_id: str, report_id: str) -> Any:
    return _dir(store, case_id) / f"{report_id}.zip"


def _records(store: CaseStore, case_id: str) -> list[dict[str, Any]]:
    try:
        raw = _index_path(store, case_id).read_bytes()
    except FileNotFoundError:
        return []
    try:
        records: list[dict[str, Any]] = json.loads(raw)["reports"]
    except (json.JSONDecodeError, KeyError, TypeError):
        log.warning("examiner reports unreadable case=%s", SafeStr(case_id))
        raise ApiError(500, "internal_error", "The case's reports could not be read.") from None
    return records


def _find(store: CaseStore, case_id: str, report_id: str) -> ExaminerReportRecord:
    rec = next((r for r in _records(store, case_id) if r["report_id"] == report_id), None)
    if rec is None:
        raise not_found()
    return ExaminerReportRecord.model_validate(rec)


# -- building ---------------------------------------------------------------------------------


def _picked(store: CaseStore, case_id: str, finding_ids: list[str]) -> list[dict[str, Any]]:
    """The selected findings' kept records, in the given order (call under the lock)."""
    if len(set(finding_ids)) != len(finding_ids):
        raise ApiError(422, "invalid_selection", "A finding is selected twice.")
    by_id = {r["finding"]["finding_id"]: r for r in stored_findings(store, case_id)}
    if any(f not in by_id for f in finding_ids):
        raise ApiError(409, "finding_not_found", "A selected finding is no longer in the case.")
    return [by_id[f] for f in finding_ids]


def _cited_by(findings: list[CaseFinding]) -> dict[str, list[int]]:
    out: dict[str, list[int]] = {}
    for n, f in enumerate(findings, 1):
        for r in f.refs:
            out.setdefault(r.artifact_id(), []).append(n)
    return out


def _cited(findings: list[CaseFinding]) -> list[ArtifactRef]:
    seen: set[str] = set()
    refs: list[ArtifactRef] = []
    for f in findings:
        for r in f.refs:
            if r.artifact_id() not in seen:
                seen.add(r.artifact_id())
                refs.append(r)
    return refs


def _package_request(body: ExaminerReportRequest, snapshot_id: str, refs: list[ArtifactRef]) -> Any:
    try:
        return ExhibitPackageRequest(
            snapshot_id=snapshot_id,
            items=refs,
            include_originals=body.include_originals,
            include_previews=body.include_previews,
            include_redacted=body.include_redacted,
            include=["note_text"] if body.include_note_text else [],
        )
    except ValidationError:
        raise ApiError(
            422,
            "report_too_large",
            f"A report cites at most {EXHIBIT_ITEMS_MAX} distinct records.",
        ) from None


def _build(
    body: ExaminerReportRequest,
    svc: Services,
    store: CaseStore,
    case: dict[str, Any],
    picked: list[dict[str, Any]],
    report_id: str,
    issued_at: str,
) -> tuple[ExaminerReportDocument, dict[str, bytes]]:
    findings = [CaseFinding.model_validate(r["finding"]) for r in picked]
    refs = _cited(findings)
    cited = {r.artifact_id() for r in refs}
    if any(a not in cited for a in (*body.include_originals, *body.include_previews)):
        raise ApiError(422, "include_not_cited", "An included item is not cited by the report.")
    resolved = [resolve_citation(svc, store, case, r, i) for i, r in enumerate(refs)]
    n_unavailable = sum(c.status != "available" for c in resolved)
    if n_unavailable and not body.accept_unavailable:
        raise ApiError(
            409,
            "citations_unavailable",
            f"{n_unavailable} cited record(s) no longer resolve in the case. Issue the report "
            "with them listed, or edit the findings first.",
        )
    snapshot = case_snapshot(case)
    built = build_package(_package_request(body, snapshot.snapshot_id, refs), svc, store, case)
    items = {it.artifact_id: it for it in built.manifest.items}
    cited_by = _cited_by(findings)
    records: list[ReportRecord] = []
    for c, ref in zip(resolved, refs, strict=True):
        it = items[ref.artifact_id()]
        records.append(
            ReportRecord(
                index=it.index,
                artifact_id=it.artifact_id,
                ref=ref,
                status=c.status,
                reason=c.reason,
                detail=c.detail,
                artifact_kind=c.artifact_kind or it.kind,
                opens_with=c.opens_with,
                cited_by=cited_by[it.artifact_id],
                review=it.review,
                original=it.original,
                derivatives=[d for d in it.derivatives if d.included],
                viewer_anchor=f"viewer.html#item-{it.index}",
            )
        )
    index_of = {r.artifact_id: r.index for r in records}
    pol = built.manifest.policy
    doc = ExaminerReportDocument(
        report_id=report_id,
        issued_at=issued_at,
        case_id=case["case_id"],
        case_name=case["name"],
        snapshot=snapshot,
        findings=[
            ReportFinding(
                number=n,
                finding=f,
                revision=rec["revision"],
                saved_at=rec["saved_at"],
                record_indexes=[index_of[r.artifact_id()] for r in f.refs],
            )
            for n, (f, rec) in enumerate(zip(findings, picked, strict=True), 1)
        ],
        records=records,
        n_unavailable=n_unavailable,
        method=ReportMethod(
            renderer_revision=RENDERER_REVISION,
            citation_contract=CITATION_SCHEMA_VERSION,
            exhibit_package_version=built.manifest.package_version,
            export=built.manifest.method.export,
            preview_revision=PREVIEW_REVISION,
            viewer_revision=VIEWER_REVISION,
        ),
        inclusions=ReportInclusions(
            note_text=body.include_note_text,
            n_notes=sum(len(r.review.notes) for r in records),
            n_originals=pol.n_originals,
            n_previews=pol.n_previews,
            n_redacted=pol.n_redacted,
            contains_message_text=pol.contains_message_text,
            excluded=pol.excluded,
        ),
        exhibit=ReportExhibitLink(
            manifest_sha256=built.manifest_sha256,
            package_version=built.manifest.package_version,
            n_items=len(built.manifest.items),
        ),
        limits=LIMITS,
    )
    dump = doc.model_dump(mode="json")
    exhibit = {f"exhibit/{name}": data for name, data in built.files.items()}
    files = {
        "report.json": canonical(dump).encode("utf-8"),
        "citations.json": canonical([r["ref"] for r in dump["records"]]).encode("utf-8"),
        **exhibit,
    }
    files["report.html"] = render(dump, exhibit)
    files["SHA256SUMS"] = "".join(f"{sha256_hex(files[n])}  {n}\n" for n in sorted(files)).encode(
        "ascii"
    )
    return doc, files


def _retention_action(body: ExaminerReportRequest) -> Literal["export", "share"]:
    shares = (
        body.include_originals
        or body.include_previews
        or body.include_redacted
        or body.include_note_text
    )
    return "share" if shares else "export"


# -- integrity --------------------------------------------------------------------------------


def _recorded_sha(store: CaseStore, case_id: str, rec: ExaminerReportRecord) -> str | None:
    """The ZIP's SHA-256 as the hash-chained trail recorded it at issue."""
    for e in store.history(case_id):
        if e.get("event") == "examiner_report_issued" and e.get("report_id") == rec.report_id:
            v = e.get("package_sha256")
            return str(v) if v else None
    return None


def _integrity(
    store: CaseStore, case_id: str, rec: ExaminerReportRecord
) -> tuple[ReportIntegrity, bytes | None]:
    recorded = _recorded_sha(store, case_id, rec)
    try:
        data: bytes | None = _zip_path(store, case_id, rec.report_id).read_bytes()
    except FileNotFoundError:
        data = None
    if data is None:
        return (
            ReportIntegrity(
                status="missing",
                recorded_sha256=recorded,
                stored_sha256=None,
                detail="The retained report is no longer kept with the case.",
            ),
            None,
        )
    stored = sha256_hex(data)
    if recorded is None or stored != recorded or stored != rec.package_sha256:
        return (
            ReportIntegrity(
                status="changed",
                recorded_sha256=recorded,
                stored_sha256=stored,
                detail="The retained report's bytes differ from the SHA-256 recorded in the "
                "case history when it was issued.",
            ),
            None,
        )
    return (
        ReportIntegrity(
            status="verified",
            recorded_sha256=recorded,
            stored_sha256=stored,
            detail="The retained report has the SHA-256 recorded in the case history.",
        ),
        data,
    )


def _member(data: bytes, name: str) -> bytes:
    read = _read_zip(data)
    if name not in read.files:
        raise ApiError(500, "internal_error", "The retained report could not be read.")
    out: bytes = read.files[name]
    return out


# -- routes -----------------------------------------------------------------------------------


@cases_router.post(
    "/{case_id}/examiner-reports/plan",
    response_model=ExaminerReportPlan,
    responses=error_responses(400, 404, 409, 422),
    summary="The cited records of the selected findings: resolved now, and what can be included",
)
def plan_examiner_report(
    case_id: CaseIdPath, body: ExaminerReportPlanIn, response: Response, svc: Svc, store: Store
) -> ExaminerReportPlan:
    """Metadata only: nothing is recorded and no content is returned (the findings' text is
    read by the findings list)."""
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    with store._lock:
        findings = [
            CaseFinding.model_validate(r["finding"])
            for r in _picked(store, case_id, body.finding_ids)
        ]
        refs = _cited(findings)
        snapshot_id = case_snapshot(case).snapshot_id
        sel = _select(
            svc, store, case, ExhibitPackageRequest.model_construct(items=refs, range=None)
        )
        rv = _review(store, case_id, sel.ids)
        copies = _approved_copies(store, case_id)
        cited_by = _cited_by(findings)
        records = [
            ReportPlanRecord(
                citation=resolve_citation(svc, store, case, ref, i),
                cited_by=cited_by[ref.artifact_id()],
                plan=_plan_item(it, rv, copies),
            )
            for i, (ref, it) in enumerate(zip(refs, sel.items, strict=True))
        ]
    return ExaminerReportPlan(
        snapshot_id=snapshot_id,
        records=records,
        n_unavailable=sum(r.citation.status != "available" for r in records),
    )


@cases_router.post(
    "/{case_id}/examiner-reports",
    response_model=ExaminerReportIssued,
    status_code=201,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Issue an examiner report of the selected findings (verified, retained, recorded)",
)
def issue_examiner_report(
    case_id: CaseIdPath,
    body: ExaminerReportRequest,
    response: Response,
    svc: Svc,
    store: Store,
    retention_ack: RetentionAck = False,
) -> ExaminerReportIssued:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    if len(set(body.finding_ids)) != len(body.finding_ids):
        raise ApiError(422, "invalid_selection", "A finding is selected twice.")
    enforce_retention(store, case_id, _retention_action(body), retention_ack)
    with store._lock:
        picked = _picked(store, case_id, body.finding_ids)
        if len(_records(store, case_id)) >= REPORTS_MAX:
            raise ApiError(409, "too_many_reports", f"A case keeps at most {REPORTS_MAX}.")
    report_id = secrets.token_hex(16)
    with store._lock:
        doc, files = _build(
            body,
            svc,
            store,
            case,
            picked,
            report_id,
            store.now().isoformat(),
        )
    zip_bytes = _zip(files)
    check = report_verify.verify_files(files, [], None, None)
    if not check["ok"]:
        log.warning("examiner report failed its own check case=%s", SafeStr(case_id))
        raise ApiError(500, "report_check_failed", "The report failed its own check.")
    report_sha = sha256_hex(files["report.json"])
    package_sha = sha256_hex(zip_bytes)
    inc = doc.inclusions
    record = ExaminerReportRecord(
        report_id=report_id,
        issued_at=doc.issued_at,
        snapshot_id=doc.snapshot.snapshot_id,
        file_name=f"ryuzaki-report-{case_id[:8]}-{package_sha[:12]}.zip",
        report_sha256=report_sha,
        package_sha256=package_sha,
        exhibit_manifest_sha256=doc.exhibit.manifest_sha256,
        n_bytes=len(zip_bytes),
        n_findings=len(doc.findings),
        n_records=len(doc.records),
        n_unavailable=doc.n_unavailable,
        note_text=inc.note_text,
        n_originals=inc.n_originals,
        n_previews=inc.n_previews,
        n_redacted=inc.n_redacted,
        contains_message_text=inc.contains_message_text,
        audit=ExportAuditRef(event="examiner_report_issued", seq=0, entry_sha256=""),
    )
    with store._lock:
        records = _records(store, case_id)
        _dir(store, case_id).mkdir(mode=0o700, parents=True, exist_ok=True)
        zpath, ipath = _zip_path(store, case_id, report_id), _index_path(store, case_id)
        previous = ipath.read_bytes() if ipath.exists() else None
        _write_new(zpath, zip_bytes)  # written once, never overwritten
        try:
            entry = store.record(
                case_id,
                "examiner_report_issued",
                report_id=report_id,
                snapshot_id=doc.snapshot.snapshot_id,
                export_sha256=report_sha,
                package_sha256=package_sha,
                n_items=len(doc.findings),
                n_cited=len(doc.records),
                n_originals=inc.n_originals,
                n_previews=inc.n_previews,
                n_redacted=inc.n_redacted,
                package_includes=["note_text"] if inc.note_text else [],
                contains_message_text=inc.contains_message_text,
            )
            record = record.model_copy(
                update={
                    "audit": ExportAuditRef(
                        event="examiner_report_issued",
                        seq=entry["seq"],
                        entry_sha256=entry["entry_sha256"],
                    )
                }
            )
            index = [*records, record.model_dump(mode="json")]
            _write_atomic(ipath, json.dumps({"reports": index}).encode())
        except OSError:
            zpath.unlink(missing_ok=True)
            if previous is not None:
                _write_atomic(ipath, previous)
            raise _audit_failed() from None
    log.info("examiner report issued case=%s", SafeStr(case_id))
    return ExaminerReportIssued(
        record=record, checks=[PackageCheck.model_validate(c) for c in check["checks"]]
    )


@cases_router.get(
    "/{case_id}/examiner-reports",
    response_model=ExaminerReportList,
    responses=error_responses(400, 404),
    summary="The case's issued examiner reports (immutable export records, newest first)",
)
def list_examiner_reports(
    case_id: CaseIdPath, response: Response, store: Store
) -> ExaminerReportList:
    response.headers["Cache-Control"] = "no-store"
    _get(store, case_id)
    with store._lock:
        records = _records(store, case_id)
    return ExaminerReportList(
        reports=[ExaminerReportRecord.model_validate(r) for r in reversed(records)]
    )


@cases_router.get(
    "/{case_id}/examiner-reports/{report_id}",
    response_model=ExaminerReportReopened,
    responses=error_responses(400, 404, 500),
    summary="Reopen an issued report: its integrity, the retained document, citations now",
)
def reopen_examiner_report(
    case_id: CaseIdPath, report_id: ReportIdPath, response: Response, svc: Svc, store: Store
) -> ExaminerReportReopened:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    with store._lock:
        rec = _find(store, case_id, report_id)
        integrity, data = _integrity(store, case_id, rec)
        doc = (
            ExaminerReportDocument.model_validate_json(_member(data, "report.json"))
            if data is not None
            else None
        )
        now = (
            [resolve_citation(svc, store, case, r.ref, i) for i, r in enumerate(doc.records)]
            if doc is not None
            else []
        )
    expired = 0
    if doc is not None:
        expired = sum(
            r.status == "available" and c.status != "available"
            for r, c in zip(doc.records, now, strict=True)
        )
    return ExaminerReportReopened(
        record=rec, integrity=integrity, document=doc, citations_now=now, n_expired=expired
    )


@cases_router.get(
    "/{case_id}/examiner-reports/{report_id}/download",
    responses={
        **error_responses(400, 404, 409, 500),
        200: {"content": {"application/zip": {}, "text/html": {}}},
    },
    summary="Download the exact retained report (ZIP, or its printable page), recorded",
)
def download_examiner_report(
    case_id: CaseIdPath,
    report_id: ReportIdPath,
    store: Store,
    part: Annotated[Literal["zip", "html"], Query()] = "zip",
    retention_ack: RetentionAck = False,
) -> Response:
    _get(store, case_id)
    with store._lock:
        rec = _find(store, case_id, report_id)
        integrity, data = _integrity(store, case_id, rec)
    if data is None:
        raise ApiError(
            409,
            "report_changed" if integrity.status == "changed" else "report_missing",
            integrity.detail,
        )
    action: Literal["export", "share"] = (
        "share"
        if rec.note_text or rec.n_originals or rec.n_previews or rec.n_redacted
        else "export"
    )
    enforce_retention(store, case_id, action, retention_ack)
    body = data if part == "zip" else _member(data, "report.html")
    try:
        store.record(
            case_id,
            "examiner_report_downloaded",
            report_id=report_id,
            package_sha256=rec.package_sha256,
            export_sha256=sha256_hex(body),
            format=part,
        )
    except OSError:
        raise _audit_failed() from None
    name = rec.file_name if part == "zip" else rec.file_name.removesuffix(".zip") + ".html"
    log.info("examiner report downloaded case=%s", SafeStr(case_id))
    headers = {
        "Cache-Control": "no-store",
        "Content-Disposition": f'attachment; filename="{name}"',
        "X-Content-Type-Options": "nosniff",
    }
    if part == "html":
        headers["Content-Security-Policy"] = (
            "default-src 'none'; img-src data:; style-src 'unsafe-inline'"
        )
    return Response(
        body,
        media_type="application/zip" if part == "zip" else "text/html; charset=utf-8",
        headers=headers,
    )
