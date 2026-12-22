"""FF13 integrity in the UI: case and deployment log verification, with portable reports.

Routes:

- `GET  /v1/integrity`: the deployment check. The audit trail's chain, its file against the head
  this service last wrote, and every case's custody and lifecycle logs. Read only.
- `POST /v1/integrity/check {anchor?}`: the same, compared with a report saved earlier (the
  anchor), recorded in the trail as `integrity_checked`.
- `POST /v1/integrity/package {anchor?}`: a ZIP with `report.json`, the audit trail as stored
  and `VERIFY.txt`; verify it offline with `python -m ryuzaki_api.integrity_verify`. Recorded.
- `GET|POST /v1/cases/{case_id}/integrity[/check|/package]`: one case. Its entries in the trail
  (count, range, digest), its custody log (also against the custody entries the trail holds),
  its lifecycle log and its originals (bytes, case record and the trail's intake entry). The
  case package holds the report, `custody.json` and `lifecycle.json`, not the deployment trail
  (which holds other cases' entries): supply that with `--audit-log`.

The chain checks are integrity_verify.py's, so the service and the offline verifier agree. The
report is canonical JSON with its own `report_sha256`; keeping one apart is what anchors a later
check (a hash chain alone cannot show that its newest entries were removed). Installation-level
signed checkpoints are a separately authorized path and are reported as unavailable.

Nothing here reads or returns message text, notes, names, parties or locations.
"""

from __future__ import annotations

import hashlib
import io
import os
import zipfile
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter
from fastapi.responses import Response

from . import integrity_verify as iv
from .audit import AUDIT_ENV
from .case_lifecycle import LIFECYCLE_FILE
from .cases import CaseIdPath, CaseStore, Store, _audit_failed, _get, artifact_entries, cases_router
from .errors import error_responses
from .routes import Services, Svc
from .settings import API_VERSION, CASES_DIR_ENV, default_cases_dir
from .transport_integrity import (
    AnchorCheck,
    AnchorLog,
    CaseTrail,
    ChainProblem,
    Checkpoint,
    CrossCheck,
    IntegrityCheckRequest,
    IntegrityReport,
    LogCheck,
    OriginalCheck,
    Originals,
    Persistence,
)

LAUNCH_ENV = "RYUZAKI_LAUNCH_MODE"
CHECKPOINT_REASON = (
    "No installation signing key is configured. Signed checkpoints of the log heads are a "
    "separately authorized path; until then, keep saved reports apart from this computer."
)
CUSTODY_FILE = Path("lab") / "custody.json"
_CUSTODY_EVENTS = frozenset(
    {
        "custody_item_registered",
        "custody_transferred",
        "custody_received",
        "custody_relinked",
        "custody_corrected",
    }
)
_ERR = error_responses(400, 404, 422, 500)

integrity_router = APIRouter(prefix="/v1/integrity", tags=["integrity"])


# -- building the report ----------------------------------------------------------------------


def _read(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def _log_check(
    key: str,
    log_id: Literal["audit_trail", "custody", "lifecycle"],
    data: bytes | None,
    case_id: str | None,
) -> tuple[LogCheck, list[dict[str, Any]]]:
    entries, why = iv.read_log(log_id, data or b"") if data else ([], None)
    na = CrossCheck(status="not_applicable", detail="No other record of this log to compare.")
    if entries is None:
        return (
            LogCheck(
                key=key,
                log_id=log_id,
                case_id=case_id,
                status="unreadable",
                unreadable_reason=why,
                n_entries=0,
                checked_from_seq=None,
                checked_to_seq=None,
                head_seq=None,
                head_sha256=None,
                intact_through_seq=None,
                first_problem_seq=None,
                n_problems=0,
                problems=[],
                cross_check=na,
            ),
            [],
        )
    c = iv.check_chain(log_id, entries)
    return (
        LogCheck(
            key=key,
            log_id=log_id,
            case_id=case_id,
            status=c["status"],
            unreadable_reason=None,
            n_entries=c["n_entries"],
            checked_from_seq=c["checked_from_seq"],
            checked_to_seq=c["checked_to_seq"],
            head_seq=c["head_seq"],
            head_sha256=c["head_sha256"],
            intact_through_seq=c["intact_through_seq"],
            first_problem_seq=c["first_problem_seq"],
            n_problems=c["n_problems"],
            problems=[ChainProblem.model_validate(p) for p in c["problems"]],
            cross_check=na,
        ),
        entries,
    )


def _persistence(svc: Services) -> Persistence:
    seq, sha = svc.audit.head()
    file = svc.audit.persistent
    compose = os.environ.get(LAUNCH_ENV) == "compose"
    env = os.environ.get(CASES_DIR_ENV)
    d = svc.settings.cases_dir
    source: Literal["environment", "default", "service"] = (
        "environment"
        if env and Path(env) == d
        else "default"
        if d == default_cases_dir()
        else "service"
    )
    if not file:
        label = (
            "In-memory launch: the audit trail is lost when the service stops and cannot be "
            "checked after a restart. Not for examination."
        )
    elif compose:
        label = (
            "Durable Compose path: the audit trail and the cases are on named volumes "
            "(audit, cases) and survive a container rebuild."
        )
    else:
        label = (
            "Durable: the audit trail is written to a file and verified when the service "
            "starts; cases are kept on this computer's disk."
        )
    return Persistence(
        audit_trail="file" if file else "memory",
        audit_controlled_by=AUDIT_ENV,
        service_head_seq=seq,
        service_head_sha256=sha,
        launch_mode="compose" if compose else "local",
        cases_dir_source=source,
        durable=file,
        fit_for_examination=file,
        label=label,
    )


def _audit(svc: Services) -> tuple[LogCheck, list[dict[str, Any]]]:
    check, entries = _log_check("audit_trail", "audit_trail", svc.audit.raw(), None)
    seq, sha = svc.audit.head()
    if not svc.audit.persistent:
        cross = CrossCheck(
            status="not_applicable",
            detail="Kept in memory by this service: there is no file to compare.",
        )
    elif check.head_seq == seq and check.head_sha256 == sha:
        cross = CrossCheck(
            status="consistent",
            detail=f"The file ends with the entry this service last wrote ({seq}).",
        )
    else:
        cross = CrossCheck(
            status="inconsistent",
            detail=f"The file ends at entry {check.head_seq}, but this service last wrote entry "
            f"{seq}: the file was truncated, rolled back, replaced or appended to by "
            "something else while the service ran.",
        )
    return check.model_copy(update={"cross_check": cross}), entries


def _custody_cross(
    check: LogCheck, entries: list[dict[str, Any]], trail: list[dict[str, Any]], case_id: str
) -> LogCheck:
    if check.status == "unreadable":
        return check
    recorded = [
        str(e.get("custody_event_id"))
        for e in trail
        if e.get("case_id") == case_id and e.get("event") in _CUSTODY_EVENTS
    ]
    held = {str(e.get("event_id")) for e in entries}
    missing = [k for k in recorded if k not in held]
    extra = sorted(held - set(recorded), key=lambda k: int(k[1:]) if k[1:].isdigit() else 0)
    if not recorded and not entries:
        return check
    if not missing and not extra:
        cross = CrossCheck(
            status="consistent",
            detail=f"The audit trail records the same {len(recorded)} custody events.",
        )
    else:
        parts = []
        if missing:
            parts.append(
                f"the audit trail records {len(missing)} custody event(s) the log does not "
                f"hold ({', '.join(missing[:10])}): the log was truncated or rolled back"
            )
        if extra:
            parts.append(
                f"the log holds {len(extra)} event(s) the trail never recorded "
                f"({', '.join(extra[:10])})"
            )
        text = "; ".join(parts)
        cross = CrossCheck(status="inconsistent", detail=text[0].upper() + text[1:] + ".")
    return check.model_copy(update={"cross_check": cross})


def _case_logs(
    store: CaseStore, case_id: str, trail: list[dict[str, Any]]
) -> list[tuple[LogCheck, list[dict[str, Any]]]]:
    root = store._case_dir(case_id)
    out = []
    custody, c_entries = _log_check(
        f"{case_id}/custody", "custody", _read(root / CUSTODY_FILE), case_id
    )
    out.append((_custody_cross(custody, c_entries, trail, case_id), c_entries))
    out.append(
        _log_check(f"{case_id}/lifecycle", "lifecycle", _read(root / LIFECYCLE_FILE), case_id)
    )
    return out


def _hash_file(path: Path) -> tuple[str, int] | None:
    h = hashlib.sha256()
    n = 0
    try:
        with path.open("rb") as f:
            while chunk := f.read(1 << 20):
                h.update(chunk)
                n += len(chunk)
    except FileNotFoundError:
        return None
    return h.hexdigest(), n


def _originals(store: CaseStore, case: dict[str, Any], trail: list[dict[str, Any]]) -> Originals:
    case_id = case["case_id"]
    intake: dict[str, str] = {}
    for e in trail:
        if e.get("case_id") == case_id and e.get("event") == "case_file_added":
            intake[str(e.get("file_id"))] = str(e.get("file_sha256"))
    rows: list[OriginalCheck] = []
    entries = [*case["files"], *artifact_entries(case)]
    for f in sorted(entries, key=lambda f: int(str(f["file_id"])[1:])):
        # Message exhibits keep the intake SHA-256 in their parse preview.
        fid = str(f["file_id"])
        want = str(f.get("sha256") or (f.get("preview") or {}).get("sha256") or "")
        got = _hash_file(store._file_path(case_id, fid))
        status: Literal["match", "bytes_changed", "missing", "trail_disagrees", "not_in_trail"]
        if got is None:
            status = "missing"
        elif got[0] != want:
            status = "bytes_changed"
        elif fid not in intake:
            status = "not_in_trail"
        elif intake[fid] != want:
            status = "trail_disagrees"
        else:
            status = "match"
        rows.append(
            OriginalCheck(
                file_id=fid,
                status=status,
                recorded_sha256=want,
                n_bytes=got[1] if got else None,
            )
        )
    return Originals(
        n_exhibits=len(rows), n_match=sum(r.status == "match" for r in rows), rows=rows
    )


def _case_trail(trail: list[dict[str, Any]], case_id: str, through: int | None) -> CaseTrail:
    mine = [
        [e["seq"], e.get("entry_sha256")]
        for e in trail
        if e.get("case_id") == case_id
        and isinstance(e.get("seq"), int)
        and through is not None
        and e["seq"] <= through
    ]
    return CaseTrail(
        n_entries=len(mine),
        first_seq=mine[0][0] if mine else None,
        last_seq=mine[-1][0] if mine else None,
        through_seq=through,
        entries_sha256=iv.entries_digest(mine),
    )


def _anchor(
    anchor: dict[str, Any] | None,
    scope: str,
    case_id: str | None,
    logs: list[tuple[LogCheck, list[dict[str, Any]]]],
) -> AnchorCheck | None:
    if anchor is None:
        return None

    def rejected(detail: str) -> AnchorCheck:
        return AnchorCheck(
            status="rejected", detail=detail, report_sha256=None, generated_at=None, logs=[]
        )

    if anchor.get("report_version") != iv.REPORT_VERSION:
        return rejected(f"The saved file is not an {iv.REPORT_VERSION} report.")
    if iv.report_digest(anchor) != anchor.get("report_sha256"):
        return rejected("The saved report was altered: its report_sha256 does not match.")
    if anchor.get("scope") != scope or anchor.get("case_id") != case_id:
        return rejected("The saved report is of another case or scope.")
    saved = {x.get("key"): x for x in anchor.get("logs", []) if isinstance(x, dict)}
    rows: list[AnchorLog] = []
    for check, entries in logs:
        old = saved.get(check.key)
        if old is None:
            continue
        r = iv.compare_head(check.log_id, entries, old.get("head_seq"), old.get("head_sha256"))
        rows.append(AnchorLog(key=check.key, **r))
    return AnchorCheck(
        status="accepted",
        detail=f"Compared with the report of {anchor.get('generated_at')}.",
        report_sha256=str(anchor.get("report_sha256")),
        generated_at=str(anchor.get("generated_at")),
        logs=rows,
    )


def _failures(
    logs: list[LogCheck], originals: Originals | None, anchor: AnchorCheck | None
) -> list[str]:
    out: list[str] = []
    for c in logs:
        name = _name(c)
        if c.status == "unreadable":
            out.append(f"{name}: unreadable ({c.unreadable_reason}).")
        elif c.status == "broken" and c.problems:
            p = c.problems[0]
            out.append(f"{name}: chain broken at entry {p.seq} (line {p.position}): {p.detail}.")
        if c.cross_check.status == "inconsistent":
            out.append(f"{name}: {c.cross_check.detail}")
    for r in originals.rows if originals else []:
        if r.status != "match":
            out.append(f"Original {r.file_id}: {_ORIGINAL_TEXT[r.status]}.")
    if anchor is not None:
        if anchor.status == "rejected":
            out.append(f"Saved report: {anchor.detail}")
        for a in anchor.logs:
            if a.status in iv.BAD_HEAD:
                out.append(f"Against the saved report, {a.key}: {a.detail}")
    return out


_ORIGINAL_TEXT = {
    "bytes_changed": "the stored bytes no longer match the SHA-256 recorded at intake",
    "missing": "the stored bytes are missing",
    "trail_disagrees": "the case record's SHA-256 differs from the audit trail's intake entry",
    "not_in_trail": "the audit trail holds no intake entry for it",
    "match": "matches",
}


def _name(c: LogCheck) -> str:
    return {
        "audit_trail": "Audit trail",
        "custody": "Custody log",
        "lifecycle": "Lifecycle log",
    }[c.log_id] + (f" of case {c.case_id}" if c.case_id else "")


def build_report(
    svc: Services, store: CaseStore, case: dict[str, Any] | None, anchor: dict[str, Any] | None
) -> tuple[IntegrityReport, dict[str, bytes]]:
    """The report and the log files it attests (as stored), for the package."""
    audit_check, trail = _audit(svc)
    pairs: list[tuple[LogCheck, list[dict[str, Any]]]] = [(audit_check, trail)]
    files: dict[str, bytes] = {}
    originals = case_trail = None
    case_id = case["case_id"] if case else None
    if case is not None:
        pairs += _case_logs(store, case["case_id"], trail)
        originals = _originals(store, case, trail)
        case_trail = _case_trail(trail, case["case_id"], audit_check.head_seq)
        root = store._case_dir(case["case_id"])
        for name, rel in (("custody.json", CUSTODY_FILE), ("lifecycle.json", LIFECYCLE_FILE)):
            data = _read(root / rel)
            if data is not None:
                files[name] = data
    else:
        for cid in sorted(store._ids()):
            pairs += [
                p for p in _case_logs(store, cid, trail) if p[0].n_entries or p[0].status != "empty"
            ]
        files["audit.jsonl"] = svc.audit.raw()
    logs = [c for c, _ in pairs]
    anchor_check = _anchor(anchor, "case" if case else "deployment", case_id, pairs)
    failures = _failures(logs, originals, anchor_check)
    body: dict[str, Any] = {
        "report_version": iv.REPORT_VERSION,
        "scope": "case" if case else "deployment",
        "case_id": case_id,
        "generated_at": store.now().isoformat(),
        "api_version": API_VERSION,
        "build_id": svc.code_version,
        "result": "fail" if failures else "pass",
        "n_failures": len(failures),
        "failures": failures,
        "persistence": _persistence(svc).model_dump(mode="json"),
        "logs": [c.model_dump(mode="json") for c in logs],
        "case_trail": case_trail.model_dump(mode="json") if case_trail else None,
        "originals": originals.model_dump(mode="json") if originals else None,
        "checkpoint": Checkpoint(status="unavailable", reason=CHECKPOINT_REASON).model_dump(),
        "anchor": anchor_check.model_dump(mode="json") if anchor_check else None,
        "proves": list(iv.PROVES),
        "does_not_prove": list(iv.DOES_NOT_PROVE),
    }
    body["report_sha256"] = iv.report_digest(body)
    return IntegrityReport.model_validate(body), files


def _record(svc: Services, store: CaseStore, report: IntegrityReport) -> None:
    fields: dict[str, Any] = {
        "integrity_scope": report.scope,
        "export_sha256": report.report_sha256,
        "integrity_result": report.result,
        "n_failures": report.n_failures,
    }
    if report.anchor is not None:
        fields["anchor_sha256"] = report.anchor.report_sha256
    try:
        if report.case_id is not None:
            store.record(report.case_id, "integrity_checked", **fields)
        else:
            svc.audit.append("integrity_checked", **fields)
    except OSError:
        raise _audit_failed() from None


_README = """Ryuzaki integrity verification package ({scope}).

report.json   the integrity report; report_sha256 covers every other field.
{files}
Verify offline (Python 3.11+, standard library only; integrity_verify.py can be copied out):

    python -m ryuzaki_api.integrity_verify THIS.zip [--anchor OLDER_REPORT.json]{extra}

A pass shows the logs are unbroken and still end with the heads this report attests. It is not a
signature: see "does_not_prove" in report.json. Keep a copy of report.json away from this
computer: a later check against it shows whether entries were removed since.
"""


def _package(report: IntegrityReport, files: dict[str, bytes]) -> bytes:
    body = report.model_dump(mode="json")
    names = {
        "audit.jsonl": "audit.jsonl   the deployment audit trail as stored (JSON lines)",
        "custody.json": "custody.json  the case's custody log as stored",
        "lifecycle.json": "lifecycle.json the case's lifecycle log (holds, purge) as stored",
    }
    readme = _README.format(
        scope=report.scope,
        files="".join(names[n] + "\n" for n in sorted(files)),
        extra=" [--audit-log audit.jsonl]" if report.scope == "case" else "",
    )
    entries = {
        "report.json": (iv.canonical(body) + "\n").encode(),
        "VERIFY.txt": readme.encode(),
        **files,
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name in sorted(entries):
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.external_attr = 0o644 << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, entries[name])
    return buf.getvalue()


def _zip_response(report: IntegrityReport, data: bytes) -> Response:
    who = report.case_id[:8] if report.case_id else "deployment"
    name = f"ryuzaki-integrity-{who}-{report.report_sha256[:12]}.zip"
    return Response(
        content=data,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "Cache-Control": "no-store",
            "X-Report-SHA256": report.report_sha256,
        },
    )


# -- deployment routes ------------------------------------------------------------------------


@integrity_router.get(
    "",
    response_model=IntegrityReport,
    responses=_ERR,
    summary="Verify the deployment audit trail and every case's custody and lifecycle logs",
)
def deployment_integrity(svc: Svc, store: Store, response: Response) -> IntegrityReport:
    response.headers["Cache-Control"] = "no-store"
    return build_report(svc, store, None, None)[0]


@integrity_router.post(
    "/check",
    response_model=IntegrityReport,
    responses=_ERR,
    summary="Verify the deployment against a saved report and record the check",
)
def deployment_check(
    body: IntegrityCheckRequest, svc: Svc, store: Store, response: Response
) -> IntegrityReport:
    response.headers["Cache-Control"] = "no-store"
    report, _ = build_report(svc, store, None, body.anchor)
    _record(svc, store, report)
    return report


@integrity_router.post(
    "/package",
    response_class=Response,
    responses={**_ERR, 200: {"content": {"application/zip": {}}}},
    summary="A portable verification package of the deployment (report and audit trail)",
)
def deployment_package(body: IntegrityCheckRequest, svc: Svc, store: Store) -> Response:
    report, files = build_report(svc, store, None, body.anchor)
    _record(svc, store, report)
    return _zip_response(report, _package(report, files))


# -- case routes ------------------------------------------------------------------------------


@cases_router.get(
    "/{case_id}/integrity",
    response_model=IntegrityReport,
    responses=_ERR,
    summary="Verify one case: its trail entries, custody and lifecycle logs and originals",
)
def case_integrity(
    case_id: CaseIdPath, svc: Svc, store: Store, response: Response
) -> IntegrityReport:
    response.headers["Cache-Control"] = "no-store"
    return build_report(svc, store, _get(store, case_id), None)[0]


@cases_router.post(
    "/{case_id}/integrity/check",
    response_model=IntegrityReport,
    responses=_ERR,
    summary="Verify one case against a saved report and record the check",
)
def case_check(
    case_id: CaseIdPath, body: IntegrityCheckRequest, svc: Svc, store: Store, response: Response
) -> IntegrityReport:
    response.headers["Cache-Control"] = "no-store"
    report, _ = build_report(svc, store, _get(store, case_id), body.anchor)
    _record(svc, store, report)
    return report


@cases_router.post(
    "/{case_id}/integrity/package",
    response_class=Response,
    responses={**_ERR, 200: {"content": {"application/zip": {}}}},
    summary="A portable verification package of one case (report, custody and lifecycle logs)",
)
def case_package(
    case_id: CaseIdPath, body: IntegrityCheckRequest, svc: Svc, store: Store
) -> Response:
    report, files = build_report(svc, store, _get(store, case_id), body.anchor)
    _record(svc, store, report)
    return _zip_response(report, _package(report, files))
