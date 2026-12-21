"""Examiner boundary review of one account's messages (roadmap Phase 06, EXPERIMENTAL).

- `GET /v1/cases/{case_id}/boundary-review?account_ref=`: the account's messages of its exhibit
  in verified order (refs, times, token counts; never text), the segments the examiner's saved
  marks cut it into with their coverage, and the saved groups, each with its status now.
- `PUT /v1/cases/{case_id}/boundary-review/marks`: replace the account's boundary marks
  (segmentation). Groups are not touched.
- `PUT /v1/cases/{case_id}/boundary-review/groups`: replace the account's style groups
  (grouping). Marks are not touched.

Every mark and group is an examiner observation (`examiner_assertion`); there is no model,
prediction or multi-author conclusion here, and nothing feeds a comparison or report. The marks
and the groups carry separate revisions: a save names the revision it edited (else 409
`boundary_review_conflict`). A new or moved mark must lie between two adjacent messages of the
current sequence (422 `not_adjacent`); a new group member must be the first message of a
current segment that meets the coverage floor (422 `segment_missing` / `insufficient_segment`).
Kept marks and members are not re-checked, so a revised source never blocks editing: they are
reported `stale` / `segment_missing`.

Storage: `<case>/boundary_review.json` (written atomically under the case store's lock).
Every save is recorded (`boundary_marks_saved`, `style_groups_saved`) with the account ref,
revision, counts and a SHA-256, never a reason. If the trail can't be written the previous file
is restored and nothing is saved (500).
"""

from __future__ import annotations

import json
import logging
import secrets
from typing import Annotated, Any

from fastapi import Query, Response
from pydantic import ValidationError
from ryuzaki_core.boundary_review import build_sequence, ref_key
from ryuzaki_core.schemas.boundary_review import (
    BoundaryMark,
    BoundaryMarks,
    BoundarySequence,
    StyleGroup,
    StyleGroups,
)
from ryuzaki_core.schemas.evidence import DIGEST_ID_PATTERN, CaseSnapshot

from .audit import canonical, sha256_hex
from .cases import CaseIdPath, CaseStore, Store, _audit_failed, _get, _write_atomic, cases_router
from .errors import ApiError, error_responses
from .evidence_events import _status, load_scope, resolve_scope
from .log_redaction import SafeStr
from .routes import Services, Svc
from .transport import EvidenceSourceStatus
from .transport_boundary_review import (
    BoundaryMarksSave,
    BoundaryReviewResponse,
    StyleGroupsSave,
)

log = logging.getLogger("ryuzaki_api.boundary_review")


# -- storage ----------------------------------------------------------------------------------


def _path(store: CaseStore, case_id: str) -> Any:
    return store._case_dir(case_id) / "boundary_review.json"


def _read_raw(store: CaseStore, case_id: str) -> bytes | None:
    try:
        return bytes(_path(store, case_id).read_bytes())
    except FileNotFoundError:
        return None


def _stored(store: CaseStore, case_id: str) -> dict[str, Any]:
    raw = _read_raw(store, case_id)
    if raw is None:
        return {}
    try:
        accounts: dict[str, Any] = json.loads(raw)["accounts"]
    except (json.JSONDecodeError, KeyError, TypeError):
        log.warning("boundary review unreadable case=%s", SafeStr(case_id))
        raise ApiError(
            500, "internal_error", "The case's boundary review could not be read."
        ) from None
    return accounts


def _record_of(accounts: dict[str, Any], account_ref: str) -> dict[str, Any]:
    empty = {"marks": [], "marks_revision": 0, "groups": [], "groups_revision": 0}
    return {**empty, **accounts.get(account_ref, {})}


def _write_and_record(
    store: CaseStore,
    case_id: str,
    accounts: dict[str, Any],
    event: str,
    fields: dict[str, Any],
) -> None:
    """Write the new file, then the trail entry; restore the old file if the trail fails."""
    path = _path(store, case_id)
    previous = _read_raw(store, case_id)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    _write_atomic(path, json.dumps({"accounts": accounts}, ensure_ascii=False).encode())
    try:
        store.record(case_id, event, **fields)
    except OSError:
        if previous is None:
            path.unlink(missing_ok=True)
        else:
            _write_atomic(path, previous)
        raise _audit_failed() from None


def _conflict() -> ApiError:
    return ApiError(
        409,
        "boundary_review_conflict",
        "This review was changed in another tab or window after you opened it. "
        "Reload to see the current marks and groups, then add your changes.",
    )


# -- the sequence -----------------------------------------------------------------------------


def _sequence(
    svc: Services,
    store: CaseStore,
    case: dict[str, Any],
    account_ref: str,
    include_assumed: bool,
    snapshot_id: str | None,
    record: dict[str, Any],
) -> tuple[CaseSnapshot, list[EvidenceSourceStatus], BoundarySequence]:
    snapshot, scope = resolve_scope(
        case, snapshot_id, None, [account_ref], start=None, end=None, undated="include"
    )
    loaded, available = load_scope(svc, store, case, scope)
    owner = next(
        (x for x in available if any(e.account.account_ref == account_ref for e in x.events)),
        None,
    )
    if owner is None or owner.parsed is None:
        raise ApiError(409, "source_unavailable", "The account's exhibit can't be read.")
    texts = {m.index: m.text for m in owner.parsed.messages}
    events = [e for e in owner.events if e.account.account_ref == account_ref]
    sequence = build_sequence(
        [(e, texts[e.ref.row_index]) for e in events],
        account_ref=account_ref,
        file_id=owner.source.file_id,
        include_assumed=include_assumed,
        marks=[BoundaryMark.model_validate(m) for m in record["marks"]],
        groups=[StyleGroup.model_validate(g) for g in record["groups"]],
    )
    return snapshot, [_status(x) for x in loaded], sequence


def _response(
    snapshot: CaseSnapshot,
    sources: list[EvidenceSourceStatus],
    sequence: BoundarySequence,
    record: dict[str, Any],
) -> BoundaryReviewResponse:
    return BoundaryReviewResponse(
        snapshot=snapshot,
        sources=sources,
        sequence=sequence,
        marks_revision=record["marks_revision"],
        marks_saved_at=record.get("marks_saved_at"),
        groups_revision=record["groups_revision"],
        groups_saved_at=record.get("groups_saved_at"),
    )


def _invalid(code: str, e: ValidationError) -> ApiError:
    err = e.errors()[0]
    msg = str(err.get("msg", "invalid")).removeprefix("Value error, ")
    return ApiError(422, code, f"The review is not consistent: {msg}.")


# -- routes -----------------------------------------------------------------------------------


@cases_router.get(
    "/{case_id}/boundary-review",
    response_model=BoundaryReviewResponse,
    responses=error_responses(400, 404, 409, 422),
    summary="One account's ordered messages with the examiner's boundary marks and groups "
    "(experimental; no model output, no message text)",
)
def get_boundary_review(
    case_id: CaseIdPath,
    response: Response,
    svc: Svc,
    store: Store,
    account_ref: Annotated[str, Query(pattern=DIGEST_ID_PATTERN)],
    include_assumed: Annotated[
        bool, Query(description="Also order by times read as UTC from a zoneless source.")
    ] = False,
    snapshot_id: Annotated[str | None, Query(pattern=DIGEST_ID_PATTERN)] = None,
) -> BoundaryReviewResponse:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    with store._lock:
        record = _record_of(_stored(store, case_id), account_ref)
    snapshot, sources, sequence = _sequence(
        svc, store, case, account_ref, include_assumed, snapshot_id, record
    )
    return _response(snapshot, sources, sequence, record)


@cases_router.put(
    "/{case_id}/boundary-review/marks",
    response_model=BoundaryReviewResponse,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Replace an account's boundary marks (examiner observations; groups untouched)",
)
def save_boundary_marks(
    case_id: CaseIdPath, body: BoundaryMarksSave, response: Response, svc: Svc, store: Store
) -> BoundaryReviewResponse:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    with store._lock:
        accounts = _stored(store, case_id)
        record = _record_of(accounts, body.account_ref)
        if body.base_revision != record["marks_revision"]:
            raise _conflict()
        kept = {m["mark_id"]: BoundaryMark.model_validate(m) for m in record["marks"]}
        try:
            marks = BoundaryMarks(
                case_id=case_id,
                account_ref=body.account_ref,
                marks=tuple(
                    BoundaryMark(
                        mark_id=m.mark_id or secrets.token_hex(16),
                        before=m.before,
                        after=m.after,
                        basis=m.basis,
                        reason=m.reason,
                    )
                    for m in body.marks
                ),
            )
        except ValidationError as e:
            raise _invalid("invalid_marks", e) from None
        _, _, sequence = _sequence(
            svc, store, case, body.account_ref, body.include_assumed, body.snapshot_id, record
        )
        adjacent = {
            (ref_key(a.ref), ref_key(b.ref))
            for a, b in zip(sequence.units, sequence.units[1:], strict=False)
        }
        for m in marks.marks:
            before = kept.get(m.mark_id)
            moved = before is None or (before.before, before.after) != (m.before, m.after)
            if moved and (ref_key(m.before), ref_key(m.after)) not in adjacent:
                raise ApiError(
                    422,
                    "not_adjacent",
                    "A boundary must lie between two adjacent messages of the current sequence.",
                )
        stored = [m.model_dump(mode="json") for m in marks.marks]
        revision = record["marks_revision"] + 1
        record = {
            **record,
            "marks": stored,
            "marks_revision": revision,
            "marks_saved_at": store.now().isoformat(),
        }
        accounts[body.account_ref] = record
        _write_and_record(
            store,
            case_id,
            accounts,
            "boundary_marks_saved",
            {
                "account_ref": body.account_ref,
                "file_id": sequence.file_id,
                "marks_revision": revision,
                "n_marks": len(stored),
                "marks_sha256": sha256_hex(canonical({"marks": stored})),
            },
        )
    log.info("boundary marks saved case=%s", SafeStr(case_id))
    snapshot, sources, sequence = _sequence(
        svc, store, case, body.account_ref, body.include_assumed, body.snapshot_id, record
    )
    return _response(snapshot, sources, sequence, record)


@cases_router.put(
    "/{case_id}/boundary-review/groups",
    response_model=BoundaryReviewResponse,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Replace an account's style groups (examiner observations; marks untouched)",
)
def save_style_groups(
    case_id: CaseIdPath, body: StyleGroupsSave, response: Response, svc: Svc, store: Store
) -> BoundaryReviewResponse:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    with store._lock:
        accounts = _stored(store, case_id)
        record = _record_of(accounts, body.account_ref)
        if body.base_revision != record["groups_revision"]:
            raise _conflict()
        kept_members = {
            ref_key(StyleGroup.model_validate(g).members[i])
            for g in record["groups"]
            for i in range(len(g["members"]))
        }
        try:
            groups = StyleGroups(
                case_id=case_id,
                account_ref=body.account_ref,
                groups=tuple(
                    StyleGroup(
                        group_id=g.group_id or secrets.token_hex(16),
                        label=g.label,
                        members=tuple(g.members),
                        reason=g.reason,
                    )
                    for g in body.groups
                ),
            )
        except ValidationError as e:
            raise _invalid("invalid_groups", e) from None
        _, _, sequence = _sequence(
            svc, store, case, body.account_ref, body.include_assumed, body.snapshot_id, record
        )
        starts = {ref_key(s.first_ref): s for s in sequence.segments}
        for g in groups.groups:
            for m in g.members:
                if ref_key(m) in kept_members:
                    continue
                seg = starts.get(ref_key(m))
                if seg is None:
                    raise ApiError(
                        422,
                        "segment_missing",
                        "A group member must be the first message of a current segment.",
                    )
                if seg.status != "sufficient":
                    raise ApiError(
                        422,
                        "insufficient_segment",
                        "A segment below the coverage floor stays ungrouped.",
                    )
        stored = [g.model_dump(mode="json") for g in groups.groups]
        revision = record["groups_revision"] + 1
        record = {
            **record,
            "groups": stored,
            "groups_revision": revision,
            "groups_saved_at": store.now().isoformat(),
        }
        accounts[body.account_ref] = record
        _write_and_record(
            store,
            case_id,
            accounts,
            "style_groups_saved",
            {
                "account_ref": body.account_ref,
                "file_id": sequence.file_id,
                "groups_revision": revision,
                "n_groups": len(stored),
                "n_members": sum(len(g["members"]) for g in stored),
                "groups_sha256": sha256_hex(canonical({"groups": stored})),
            },
        )
    log.info("style groups saved case=%s", SafeStr(case_id))
    snapshot, sources, sequence = _sequence(
        svc, store, case, body.account_ref, body.include_assumed, body.snapshot_id, record
    )
    return _response(snapshot, sources, sequence, record)
