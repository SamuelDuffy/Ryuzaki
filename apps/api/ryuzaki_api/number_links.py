"""Reviewed number-to-alias links of a case (competitor gap 11, `number-link-v1`).

- `GET /v1/cases/{case_id}/number-links`: every link (proposed, confirmed, rejected, revoked)
  with its scope, source records, rationale, history and controls, and every earlier export
  with its state. Numbers and account labels are case content, so a non-empty answer is
  recorded first as `content_viewed` (kind `number_links`, the count only).
- `POST /number-links {alias, sources, number, scope, rationale}`: propose a link. Every source
  is a CDR row ref (reader `carrier_cdr_csv`, `RecordLocator`) that goes through `resolve_ref`,
  and the row must hold the number (served or other party) under the same `CdrNumberKey`. The
  alias must be an account of a message exhibit of this case. A live link with the same number,
  alias and an overlapping window is 409 `link_exists`.
- `POST /number-links/{link_id}/decisions {op, reason?, note?}`: `confirm` or `reject` a
  proposal, or `revoke` a confirmed link (a reason code is required). Any other transition is
  409 `link_state_conflict`. Nothing is deleted.
- `POST /number-links/export {link_ids?}`: the confirmed links (others are counted, never
  exported), recorded as an export and audited `case_exported` (`export_kind: number_links`).

A proposal is not an assertion; only a confirmed link is, and confirming merges nothing (see
`ryuzaki_core.schemas.number_links`). Revoking keeps both identities, the rationale and the
history, drops the link from exports and correlation, and invalidates every earlier export
that held it. Links live in `<case_id>/number_links.json` (deleted with the case). The trail
holds ids, codes and SHA-256 of the number and the alias; notes stay in the case file. All
routes are refused during an ER07 review session.
"""

from __future__ import annotations

import json
from typing import Annotated, Any

from fastapi import Path as PathParam
from fastapi import Response
from ryuzaki_core.cdr import number_key
from ryuzaki_core.number_links import LIMITS, LinkView, controls, export_state, next_status
from ryuzaki_core.number_links import overlaps as scopes_overlap
from ryuzaki_core.schemas.artifacts import ArtifactRef
from ryuzaki_core.schemas.cdr import CdrNumberKey, CdrRecord
from ryuzaki_core.schemas.evidence import DIGEST_ID_PATTERN, digest_id
from ryuzaki_core.schemas.number_links import (
    NUMBER_LINKS_MAX,
    ExportedNumberLink,
    NumberLink,
    NumberLinkAlias,
    NumberLinkDecideRequest,
    NumberLinkExport,
    NumberLinkExportRequest,
    NumberLinkExportResponse,
    NumberLinkOp,
    NumberLinkProposeRequest,
    NumberLinkRationale,
    NumberLinkScope,
    NumberLinkSource,
    NumberLinksResponse,
    SourceRole,
)

from .audit import canonical, sha256_hex
from .case_manifest import resolve_ref
from .cases import (
    CaseIdPath,
    CaseStore,
    Store,
    _audit_failed,
    _get,
    _write_atomic,
    artifact_entries,
    cases_router,
)
from .cdr import CDR_READER, _read_exhibit
from .errors import ApiError, error_responses
from .evidence_events import artifact_source, snapshot_source
from .routes import Services, Svc

_FILE = "number_links.json"
LinkIdPath = Annotated[str, PathParam(pattern=DIGEST_ID_PATTERN)]


# -- storage ----------------------------------------------------------------------------------


def _read(store: CaseStore, case_id: str) -> dict[str, Any]:
    try:
        raw = (store._case_dir(case_id) / _FILE).read_bytes()
    except FileNotFoundError:
        return {"links": [], "exports": []}
    data: dict[str, Any] = json.loads(raw)
    return data


def _write(store: CaseStore, case_id: str, data: dict[str, Any]) -> None:
    _write_atomic(store._case_dir(case_id) / _FILE, json.dumps(data, sort_keys=True).encode())


def confirmed_links(store: CaseStore, case: dict[str, Any]) -> list[dict[str, Any]]:
    """The case's confirmed links whose sources still resolve, as stored (cross-case
    correlation and exports); never a proposal, a rejected or a revoked link."""
    links = _read(store, case["case_id"])["links"]
    return [k for k in links if k["status"] == "confirmed" and _resolves(case, k)]


def _accounts(case: dict[str, Any]) -> dict[str, set[str]]:
    return {
        f["file_id"]: {s["speaker"] for s in f["preview"].get("speakers", [])}
        for f in case["files"]
    }


def _view(k: dict[str, Any]) -> LinkView:
    return LinkView(
        k["link_id"],
        k["status"],
        (k["number"]["compared"], k["number"]["status"]),
        NumberLinkAlias.model_validate(k["alias"]),
        NumberLinkScope.model_validate(k["scope"]),
    )


def _resolves(case: dict[str, Any], k: dict[str, Any]) -> bool:
    """Whether the alias exhibit and every source row's exhibit are still this revision."""
    files = {f["file_id"]: snapshot_source(f) for f in case["files"]}
    arts = {a["file_id"]: artifact_source(a) for a in artifact_entries(case)}
    if k["alias"]["file_id"] not in files:
        return False
    for s in k["sources"]:
        src = arts.get(s["ref"]["file_id"])
        if src is None or (src.file_sha256, src.parse_revision) != (
            s["ref"]["file_sha256"],
            s["ref"]["parse_revision"],
        ):
            return False
    return True


def _link_out(case: dict[str, Any], k: dict[str, Any], views: list[LinkView]) -> NumberLink:
    return NumberLink(
        link_id=k["link_id"],
        status=k["status"],
        assertion=k["status"] == "confirmed",
        number=CdrNumberKey.model_validate(k["number"]),
        alias=NumberLinkAlias.model_validate(k["alias"]),
        scope=NumberLinkScope.model_validate(k["scope"]),
        sources=tuple(NumberLinkSource.model_validate(s) for s in k["sources"]),
        rationale=NumberLinkRationale.model_validate(k["rationale"]),
        history=tuple(NumberLinkOp.model_validate(o) for o in k["history"]),
        controls=controls(_view(k), views, _accounts(case), not _resolves(case, k)),
    )


def _audit_fields(k: dict[str, Any]) -> dict[str, Any]:
    return {
        "number_link_id": k["link_id"],
        "number_link_basis": k["rationale"]["basis"],
        "a_file_id": k["alias"]["file_id"],
        "account_sha256": sha256_hex(k["alias"]["account"]),
        "number_sha256": sha256_hex(k["number"]["compared"]),
        "n_items": len(k["sources"]),
    }


# -- sources ----------------------------------------------------------------------------------


def _source(
    record: CdrRecord, ref: ArtifactRef, number: str
) -> tuple[CdrNumberKey, NumberLinkSource] | None:
    side: SourceRole
    for side, p in (("served", record.served), ("other_party", record.other)):
        if p is None:
            continue
        key = number_key(p)
        if key.compared == number:
            return key, NumberLinkSource(ref=ref, role=side, written=p.original[:120])
    return None


def _checked_sources(
    svc: Services, store: CaseStore, case: dict[str, Any], body: NumberLinkProposeRequest
) -> tuple[CdrNumberKey, list[NumberLinkSource]]:
    entries = {a["file_id"]: a for a in artifact_entries(case) if a["reader"] == CDR_READER}
    rows: dict[str, tuple[CdrRecord, ...]] = {}
    key: CdrNumberKey | None = None
    out: list[NumberLinkSource] = []
    seen: set[str] = set()
    for i, ref in enumerate(body.sources):
        resolve_ref(svc, store, case, ref)
        entry = entries.get(ref.file_id)
        if entry is None or ref.locator.kind != "record" or ref.derivative is not None:
            raise ApiError(422, "source_not_cdr_row", f"sources[{i}]: not a call record row.")
        if ref.artifact_id() in seen:
            raise ApiError(422, "duplicate_source", f"sources[{i}]: this row is already cited.")
        seen.add(ref.artifact_id())
        if ref.file_id not in rows:
            _, read, _ = _read_exhibit(store, case["case_id"], entry)
            if read is None:
                raise ApiError(
                    409, "source_unavailable", f"sources[{i}]: the export can't be read."
                )
            rows[ref.file_id] = read.records
        records = rows[ref.file_id]
        idx = ref.locator.record_index
        if idx >= len(records):
            raise ApiError(422, "source_not_cdr_row", f"sources[{i}]: no such row.")
        got = _source(records[idx], ref, body.number)
        if got is None:
            raise ApiError(
                422, "number_not_in_source", f"sources[{i}]: this row does not hold the number."
            )
        if key is not None and got[0] != key:
            raise ApiError(
                422, "sources_disagree", f"sources[{i}]: the number is compared differently here."
            )
        key = got[0]
        out.append(got[1])
    assert key is not None
    return key, out


# -- routes -----------------------------------------------------------------------------------


def _response(case: dict[str, Any], data: dict[str, Any]) -> NumberLinksResponse:
    views = [_view(k) for k in data["links"]]
    status = {k["link_id"]: k["status"] for k in data["links"]}
    links = tuple(_link_out(case, k, views) for k in data["links"])
    exports = []
    for e in data["exports"]:
        bad = export_state(e["link_ids"], status)
        exports.append(
            NumberLinkExport(
                export_id=e["export_id"],
                at=e["at"],
                export_sha256=e["export_sha256"],
                link_ids=tuple(e["link_ids"]),
                state="invalidated" if bad else "current",
                invalidated_by=bad,
            )
        )
    return NumberLinksResponse(
        case_id=case["case_id"], links=links, exports=tuple(exports), limits=LIMITS
    )


@cases_router.get(
    "/{case_id}/number-links",
    response_model=NumberLinksResponse,
    responses=error_responses(400, 404, 409, 500),
    summary="Reviewed number-to-alias links, their controls and exports (gap 11)",
)
def list_number_links(case_id: CaseIdPath, response: Response, store: Store) -> NumberLinksResponse:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    data = _read(store, case_id)
    out = _response(case, data)
    if out.links:
        try:
            store.record(case_id, "content_viewed", kind="number_links", n_shown=len(out.links))
        except OSError:
            raise _audit_failed() from None
    return out


@cases_router.post(
    "/{case_id}/number-links",
    status_code=201,
    response_model=NumberLink,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Propose a number-to-alias link from cited call record rows (not an assertion)",
)
def propose_number_link(
    case_id: CaseIdPath, body: NumberLinkProposeRequest, response: Response, svc: Svc, store: Store
) -> NumberLink:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    if body.alias.account not in _accounts(case).get(body.alias.file_id, set()):
        raise ApiError(422, "unknown_alias", "No such account in that message exhibit.")
    note = (body.rationale.note or "").strip() or None
    if body.rationale.basis == "other" and note is None:
        raise ApiError(422, "link_note_missing", "A basis of 'other' needs a short note.")
    key, sources = _checked_sources(svc, store, case, body)
    with store._lock:
        data = _read(store, case_id)
        if len(data["links"]) >= NUMBER_LINKS_MAX:
            raise ApiError(409, "too_many_links", "This case holds the most links it can.")
        for k in data["links"]:
            v = _view(k)
            if (
                v.status in ("proposed", "confirmed")
                and v.number == (key.compared, key.status)
                and v.alias == body.alias
                and scopes_overlap(v.scope, body.scope)
            ):
                raise ApiError(409, "link_exists", "This number and alias are already linked.")
        now = store.now()
        k = {
            "link_id": "",
            "status": "proposed",
            "number": key.model_dump(mode="json"),
            "alias": body.alias.model_dump(mode="json"),
            "scope": body.scope.model_dump(mode="json"),
            "sources": [s.model_dump(mode="json") for s in sources],
            "rationale": {**body.rationale.model_dump(mode="json"), "note": note},
            "history": [NumberLinkOp(op="propose", at=now, note=None).model_dump(mode="json")],
        }
        k["link_id"] = digest_id({**k, "case": case_id, "at": now.isoformat()})
        try:
            store.record(case_id, "number_link_proposed", **_audit_fields(k))
        except OSError:
            raise _audit_failed() from None
        data["links"].append(k)
        _write(store, case_id, data)
    return _link_out(case, k, [_view(x) for x in data["links"]])


_EVENT = {
    "confirm": "number_link_confirmed",
    "reject": "number_link_rejected",
    "revoke": "number_link_revoked",
}


@cases_router.post(
    "/{case_id}/number-links/{link_id}/decisions",
    response_model=NumberLink,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Confirm or reject a proposed link, or revoke a confirmed one (audited)",
)
def decide_number_link(
    case_id: CaseIdPath,
    link_id: LinkIdPath,
    body: NumberLinkDecideRequest,
    response: Response,
    store: Store,
) -> NumberLink:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    if body.op == "revoke" and body.reason is None:
        raise ApiError(422, "revoke_reason_missing", "Say why the link is revoked (reason).")
    if body.op != "revoke" and body.reason is not None:
        raise ApiError(422, "reason_not_applicable", "Only a revocation takes a reason.")
    with store._lock:
        data = _read(store, case_id)
        k = next((x for x in data["links"] if x["link_id"] == link_id), None)
        if k is None:
            raise ApiError(404, "link_not_found", "This case has no such link.")
        after = next_status(k["status"], body.op)
        if after is None:
            raise ApiError(
                409, "link_state_conflict", f"A {k['status']} link can't take '{body.op}'."
            )
        note = (body.note or "").strip() or None
        op = NumberLinkOp(op=body.op, at=store.now(), reason=body.reason, note=note)
        try:
            store.record(
                case_id,
                _EVENT[body.op],
                number_link_reason=body.reason,
                **_audit_fields(k),
            )
        except OSError:
            raise _audit_failed() from None
        k["status"] = after
        k["history"].append(op.model_dump(mode="json"))
        _write(store, case_id, data)
    return _link_out(case, k, [_view(x) for x in data["links"]])


@cases_router.post(
    "/{case_id}/number-links/export",
    response_model=NumberLinkExportResponse,
    responses=error_responses(400, 404, 422, 500),
    summary="Export the confirmed number-to-alias links (audited; revoked links never)",
)
def export_number_links(
    case_id: CaseIdPath, body: NumberLinkExportRequest, response: Response, store: Store
) -> NumberLinkExportResponse:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    with store._lock:
        data = _read(store, case_id)
        by_id = {k["link_id"]: k for k in data["links"]}
        usable = {k["link_id"] for k in confirmed_links(store, case)}
        wanted = body.link_ids or list(by_id)
        unknown = [i for i in wanted if i not in by_id]
        if unknown:
            raise ApiError(422, "link_not_found", "A requested link is not in this case.")
        chosen = [by_id[i] for i in dict.fromkeys(wanted) if i in usable]
        links = tuple(
            ExportedNumberLink(
                link_id=k["link_id"],
                number=CdrNumberKey.model_validate(k["number"]),
                alias=NumberLinkAlias.model_validate(k["alias"]),
                scope=NumberLinkScope.model_validate(k["scope"]),
                sources=tuple(NumberLinkSource.model_validate(s) for s in k["sources"]),
                basis=k["rationale"]["basis"],
                confidence=k["rationale"]["confidence"],
                confirmed_at=next(o["at"] for o in k["history"] if o["op"] == "confirm"),
            )
            for k in chosen
        )
        now = store.now()
        body_json = [x.model_dump(mode="json") for x in links]
        export_sha = sha256_hex(canonical({"case_id": case_id, "links": body_json}))
        export_id = digest_id({"case": case_id, "sha": export_sha, "at": now.isoformat()})
        try:
            store.record(
                case_id,
                "case_exported",
                export_kind="number_links",
                export_sha256=export_sha,
                n_items=len(links),
                package_includes=["number", "alias", "sources", "scope", "basis", "confidence"],
                contains_message_text=False,
            )
        except OSError:
            raise _audit_failed() from None
        data["exports"].append(
            {
                "export_id": export_id,
                "at": now.isoformat(),
                "export_sha256": export_sha,
                "link_ids": [x.link_id for x in links],
            }
        )
        _write(store, case_id, data)
    return NumberLinkExportResponse(
        export_id=export_id,
        case_id=case_id,
        at=now,
        links=links,
        n_not_exported=len(dict.fromkeys(wanted)) - len(links),
        export_sha256=export_sha,
        limits=LIMITS,
    )
