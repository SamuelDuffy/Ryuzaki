"""LE01 custody: an append-only, hash-chained custody log per case (schemas/custody.py).

Routes (case routes pass the ER07 review-session guard like every case route):

- `GET  /v1/cases/{case_id}/custody[?exhibit=E1]`: every item with its state and events.
- `POST /v1/cases/{case_id}/custody/items`: register an item (received into custody).
- `POST .../custody/items/{item_id}/transfers`: custody passes from one party to another.
- `POST .../custody/items/{item_id}/receipts`: the receiving party acknowledges a transfer.
- `POST .../custody/items/{item_id}/links`: the item's linked exhibits and requests change.
- `POST .../custody/items/{item_id}/corrections`: supersede an earlier event's fields.
- `GET  /v1/lab/custody`: every item of every case, with the awaiting-receipt count.

Every change names the log length it was made on (`base_seq`, else 409), so two people
recording at once cannot both append on the same view. The log file is only ever appended to:
the write is refused if the stored prefix would change. Every change is audited with ids,
codes, role labels and SHA-256 of the free text.

Storage: `<case>/lab/custody.json` (atomic, under the case store's lock; purged with the case).
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import Path as PathParam
from fastapi import Query, Response
from ryuzaki_core.custody import (
    check_correction,
    check_receipt,
    check_time,
    check_transfer,
    fold,
    is_append,
    seal,
    verify_chain,
)
from ryuzaki_core.schemas.custody import (
    CUSTODY_EVENTS_MAX,
    CUSTODY_ITEM_ID_PATTERN,
    CustodyEvent,
)

from .audit import sha256_hex
from .cases import CaseIdPath, CaseStore, Store, _audit_failed, _get, _write_atomic, cases_router
from .cases import exhibit_ids as case_exhibits
from .errors import ApiError, error_responses, not_found
from .lab import _lab_dir, _requests, lab_router
from .log_redaction import SafeStr
from .review_blinding import active_session
from .transport import CASE_FILE_ID_PATTERN
from .transport_custody import (
    CustodyCorrection,
    CustodyItemOut,
    CustodyLogOut,
    CustodyQueueResponse,
    CustodyQueueRow,
    CustodyReceipt,
    CustodyRegister,
    CustodyRelink,
    CustodyTransfer,
)

log = logging.getLogger("ryuzaki_api.custody")

ItemIdPath = Annotated[str, PathParam(pattern=CUSTODY_ITEM_ID_PATTERN)]
_FILE = "custody.json"
_ERR = error_responses(400, 404, 409, 422, 500)


def _events(store: CaseStore, case_id: str) -> list[CustodyEvent]:
    path = _lab_dir(store, case_id) / _FILE
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return []
    try:
        return [CustodyEvent.model_validate(r) for r in json.loads(raw)["events"]]
    except (ValueError, KeyError, TypeError):
        log.warning("custody log unreadable case=%s", SafeStr(case_id))
        raise ApiError(500, "internal_error", "The case's custody log could not be read.") from None


def _append(
    store: CaseStore,
    case_id: str,
    before: list[CustodyEvent],
    fields: dict[str, Any],
    event: str,
    **audit: Any,
) -> CustodyEvent:
    """Seal one event onto the log, write it, then the trail entry (restoring the file if the
    trail cannot be written). Call under the store's lock."""
    if len(before) >= CUSTODY_EVENTS_MAX:
        raise ApiError(409, "custody_log_full", "A case's custody log holds at most 20000 events.")
    new = seal(CustodyEvent, {"case_id": case_id, **fields}, before)
    after = [*before, new]
    if not is_append(before, after):  # pragma: no cover - seal only appends
        raise ApiError(500, "internal_error", "The custody log is append-only.")
    path = _lab_dir(store, case_id) / _FILE
    try:
        previous: bytes | None = path.read_bytes()
    except FileNotFoundError:
        previous = None
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    data = json.dumps({"events": [e.model_dump(mode="json") for e in after]}, ensure_ascii=False)
    _write_atomic(path, data.encode())
    try:
        store.record(
            case_id,
            event,
            custody_item_id=new.item_id,
            custody_event_id=new.event_id,
            actor_role=new.actor_role,
            **{k: v for k, v in audit.items() if v is not None},
        )
    except OSError:
        if previous is None:
            path.unlink(missing_ok=True)
        else:
            _write_atomic(path, previous)
        raise _audit_failed() from None
    log.info(
        "custody event case=%s item=%s kind=%s",
        SafeStr(case_id),
        SafeStr(new.item_id),
        SafeStr(new.kind),
    )
    return new


def _h(text: str | None) -> str | None:
    return None if text is None else sha256_hex(text)


def _refuse(code: str | None, what: str) -> None:
    if code is None:
        return
    status = 404 if code in ("unknown_item", "unknown_event") else 409
    if code in ("time_in_future", "field_not_correctable", "nothing_corrected"):
        status = 422
    raise ApiError(status, code, f"{what}: {code.replace('_', ' ')}.")


def _when(body_at: datetime | None, now: datetime) -> datetime:
    at = now if body_at is None else body_at
    if at.tzinfo is None:
        at = at.replace(tzinfo=UTC)
    _refuse(check_time(at, now), "Not recorded")
    return at


def _start(store: CaseStore, case_id: str, base_seq: int) -> list[CustodyEvent]:
    events = _events(store, case_id)
    if base_seq != len(events):
        raise ApiError(
            409,
            "custody_conflict",
            "The custody log changed after you read it. Reload to see the current record.",
        )
    return events


def _check_links(
    store: CaseStore, case: dict[str, Any], exhibits: list[str], requests: list[str]
) -> None:
    if len(set(exhibits)) != len(exhibits) or len(set(requests)) != len(requests):
        raise ApiError(422, "invalid_custody_links", "An exhibit or request is linked once.")
    unknown = sorted(set(exhibits) - case_exhibits(case))
    if unknown:
        raise ApiError(422, "unknown_exhibit", f"The case has no exhibit {unknown[0]}.")
    known = {r.request_id for r in _requests(store, case["case_id"])}
    missing = sorted(set(requests) - known)
    if missing:
        raise ApiError(422, "unknown_request", f"The case has no request {missing[0]}.")


def _next_id(events: list[CustodyEvent], prefix: str) -> str:
    if prefix == "C":
        return f"C{len({e.item_id for e in events}) + 1}"
    return f"K{len(events) + 1}"


def _log_out(
    store: CaseStore, case: dict[str, Any], events: list[CustodyEvent], exhibit: str | None
) -> CustodyLogOut:
    states = fold(events)
    problems = verify_chain(events)
    held = case_exhibits(case)
    requests = {r.request_id for r in _requests(store, case["case_id"])}
    superseded = {e.supersedes for e in events if e.kind == "corrected"}
    items = [
        CustodyItemOut(
            state=st,
            events=[e for e in events if e.item_id == st.item_id],
            superseded=sorted({e.event_id for e in events if e.item_id == st.item_id} & superseded),
            missing_exhibits=[x for x in st.exhibit_ids if x not in held],
            missing_requests=[x for x in st.request_ids if x not in requests],
        )
        for st in states.values()
        if exhibit is None or exhibit in st.exhibit_ids
    ]
    return CustodyLogOut(
        case_id=case["case_id"],
        base_seq=len(events),
        items=items,
        chain_intact=not problems,
        chain_problems=problems,
        n_awaiting_receipt=sum(1 for s in states.values() if s.status == "awaiting_receipt"),
    )


# -- routes -----------------------------------------------------------------------------------

_C = "/{case_id}/custody"


@cases_router.get(
    _C,
    response_model=CustodyLogOut,
    responses=error_responses(400, 404),
    summary="The case's custody log: every item's current state and its events",
)
def get_custody(
    case_id: CaseIdPath,
    response: Response,
    store: Store,
    exhibit: Annotated[
        str | None,
        Query(pattern=CASE_FILE_ID_PATTERN, description="Only items linked to this exhibit."),
    ] = None,
) -> CustodyLogOut:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    with store._lock:
        return _log_out(store, case, _events(store, case_id), exhibit)


@cases_router.post(
    _C + "/items",
    status_code=201,
    response_model=CustodyLogOut,
    responses=_ERR,
    summary="Register an item into custody (who handed it over, holder, location, condition)",
)
def register_custody_item(
    case_id: CaseIdPath, body: CustodyRegister, store: Store
) -> CustodyLogOut:
    case = _get(store, case_id)
    with store._lock:
        case = store._fresh(case)
        events = _start(store, case_id, body.base_seq)
        _check_links(store, case, body.exhibit_ids, body.request_ids)
        now = store.now()
        at = _when(body.at, now)
        new_item = _next_id(events, "C")
        if len(new_item) > 5:
            raise ApiError(409, "custody_items_full", "A case holds at most 9999 custody items.")
        _append(
            store,
            case_id,
            events,
            {
                "event_id": _next_id(events, "K"),
                "item_id": new_item,
                "kind": "registered",
                "at": at,
                "recorded_at": now,
                "actor_role": body.actor_role,
                "description": body.description,
                "item_kind": body.item_kind,
                "exhibit_ids": body.exhibit_ids,
                "request_ids": body.request_ids,
                "from_party": body.from_party,
                "to_party": body.to_party,
                "location": body.location,
                "reason": "intake",
                "condition": body.condition,
            },
            "custody_item_registered",
            reason_code="intake",
            custody_condition=body.condition,
            n_exhibits=len(body.exhibit_ids),
            n_requests=len(body.request_ids),
            description_sha256=sha256_hex(body.description),
            from_party_sha256=_h(body.from_party),
            to_party_sha256=sha256_hex(body.to_party),
            location_sha256=sha256_hex(body.location),
        )
        return _log_out(store, case, _events(store, case_id), None)


def _state(events: list[CustodyEvent], item_id: str) -> Any:
    st = fold(events).get(item_id)
    if st is None:
        raise not_found()
    return st


@cases_router.post(
    _C + "/items/{item_id}/transfers",
    response_model=CustodyLogOut,
    responses=_ERR,
    summary="Record a transfer of custody (from, to, time, reason, condition, location)",
)
def transfer_custody(
    case_id: CaseIdPath, item_id: ItemIdPath, body: CustodyTransfer, store: Store
) -> CustodyLogOut:
    case = _get(store, case_id)
    with store._lock:
        events = _start(store, case_id, body.base_seq)
        st = _state(events, item_id)
        now = store.now()
        at = _when(body.at, now)
        _refuse(check_transfer(st, body.from_party, at), "Transfer not recorded")
        _append(
            store,
            case_id,
            events,
            {
                "event_id": _next_id(events, "K"),
                "item_id": item_id,
                "kind": "transferred",
                "at": at,
                "recorded_at": now,
                "actor_role": body.actor_role,
                "from_party": body.from_party,
                "to_party": body.to_party,
                "location": body.location,
                "reason": body.reason,
                "condition": body.condition,
            },
            "custody_transferred",
            reason_code=body.reason,
            custody_condition=body.condition,
            from_party_sha256=sha256_hex(body.from_party),
            to_party_sha256=sha256_hex(body.to_party),
            location_sha256=sha256_hex(body.location),
        )
        return _log_out(store, case, _events(store, case_id), None)


@cases_router.post(
    _C + "/items/{item_id}/receipts",
    response_model=CustodyLogOut,
    responses=_ERR,
    summary="Acknowledge receipt of a transfer (the condition on receipt)",
)
def receive_custody(
    case_id: CaseIdPath, item_id: ItemIdPath, body: CustodyReceipt, store: Store
) -> CustodyLogOut:
    case = _get(store, case_id)
    with store._lock:
        events = _start(store, case_id, body.base_seq)
        st = _state(events, item_id)
        now = store.now()
        at = _when(body.at, now)
        _refuse(check_receipt(st, events, body.acknowledges, at), "Receipt not recorded")
        _append(
            store,
            case_id,
            events,
            {
                "event_id": _next_id(events, "K"),
                "item_id": item_id,
                "kind": "received",
                "at": at,
                "recorded_at": now,
                "actor_role": body.actor_role,
                "acknowledges": body.acknowledges,
                "condition": body.condition,
            },
            "custody_received",
            acknowledges_event_id=body.acknowledges,
            custody_condition=body.condition,
        )
        return _log_out(store, case, _events(store, case_id), None)


@cases_router.post(
    _C + "/items/{item_id}/links",
    response_model=CustodyLogOut,
    responses=_ERR,
    summary="Change the exhibits and requests an item is linked to",
)
def relink_custody(
    case_id: CaseIdPath, item_id: ItemIdPath, body: CustodyRelink, store: Store
) -> CustodyLogOut:
    case = _get(store, case_id)
    with store._lock:
        case = store._fresh(case)
        events = _start(store, case_id, body.base_seq)
        _state(events, item_id)
        _check_links(store, case, body.exhibit_ids, body.request_ids)
        now = store.now()
        _append(
            store,
            case_id,
            events,
            {
                "event_id": _next_id(events, "K"),
                "item_id": item_id,
                "kind": "relinked",
                "at": now,
                "recorded_at": now,
                "actor_role": body.actor_role,
                "exhibit_ids": body.exhibit_ids,
                "request_ids": body.request_ids,
            },
            "custody_relinked",
            n_exhibits=len(body.exhibit_ids),
            n_requests=len(body.request_ids),
        )
        return _log_out(store, case, _events(store, case_id), None)


@cases_router.post(
    _C + "/items/{item_id}/corrections",
    response_model=CustodyLogOut,
    responses=_ERR,
    summary="Correct an earlier event by appending a superseding one (history is kept)",
)
def correct_custody(
    case_id: CaseIdPath, item_id: ItemIdPath, body: CustodyCorrection, store: Store
) -> CustodyLogOut:
    case = _get(store, case_id)
    fields = body.model_dump(
        exclude={"base_seq", "actor_role", "at", "supersedes", "correction_reason"}
    )
    with store._lock:
        events = _start(store, case_id, body.base_seq)
        _state(events, item_id)
        _refuse(check_correction(events, item_id, body.supersedes, fields), "Not corrected")
        now = store.now()
        if body.corrected_at is not None:
            fields["corrected_at"] = _when(body.corrected_at, now)
        _append(
            store,
            case_id,
            events,
            {
                "event_id": _next_id(events, "K"),
                "item_id": item_id,
                "kind": "corrected",
                "at": now,
                "recorded_at": now,
                "actor_role": body.actor_role,
                "supersedes": body.supersedes,
                "correction_reason": body.correction_reason,
                **{k: v for k, v in fields.items() if v is not None},
            },
            "custody_corrected",
            supersedes_event_id=body.supersedes,
            reason_code=body.correction_reason,
            changed=sorted(k for k, v in fields.items() if v is not None),
        )
        return _log_out(store, case, _events(store, case_id), None)


@lab_router.get(
    "/custody",
    response_model=CustodyQueueResponse,
    summary="Every custody item on this computer: holder, location, awaiting receipt",
)
def custody_queue(response: Response, store: Store) -> CustodyQueueResponse:
    response.headers["Cache-Control"] = "no-store"
    rows: list[CustodyQueueRow] = []
    broken = 0
    for view in store.list():  # the session view: a blinded case's name is withheld too
        case_id = view["case_id"]
        hide = active_session(store.raw(case_id)) is not None
        with store._lock:
            events = _events(store, case_id)
        if verify_chain(events):
            broken += 1
        for st in fold(events).values():
            rows.append(
                CustodyQueueRow(
                    case_id=case_id,
                    case_name=view["name"],
                    blinded=hide,
                    item_id=st.item_id,
                    item_kind=st.item_kind,
                    status=st.status,
                    description=None if hide else st.description,
                    holder=None if hide else st.holder,
                    location=None if hide else st.location,
                    condition=st.condition,
                    n_exhibits=len(st.exhibit_ids),
                    n_requests=len(st.request_ids),
                    pending_transfer_id=st.pending_transfer_id,
                    last_event_at=st.last_event_at,
                    n_events=st.n_events,
                    n_corrections=st.n_corrections,
                )
            )
    order = {"awaiting_receipt": 0, "in_custody": 1, "returned": 2}
    rows.sort(key=lambda r: (order[r.status], -r.last_event_at.timestamp(), r.case_id, r.item_id))
    return CustodyQueueResponse(
        rows=rows,
        n_items=len(rows),
        n_awaiting_receipt=sum(1 for r in rows if r.status == "awaiting_receipt"),
        n_returned=sum(1 for r in rows if r.status == "returned"),
        n_chain_broken=broken,
    )
