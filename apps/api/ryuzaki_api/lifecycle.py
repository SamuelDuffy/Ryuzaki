"""LE03: legal holds per case, the purge scope review, purge, restore and destroy.

Routes (case routes pass the ER07 review-session guard like every case route):

- `GET  /v1/cases/{case_id}/holds`: the case's holds, lifecycle log and expiry state.
- `POST /v1/cases/{case_id}/holds`: place a hold (basis, reference).
- `POST /v1/cases/{case_id}/holds/{hold_id}/release`: release it (reason).
- `GET  /v1/cases/{case_id}/purge-scope`: what a purge would remove, by area, with its digest.
- `POST /v1/cases/{case_id}/purge`: purge after review (scope digest and the case name typed
  again). Refused while any hold is active or an intake batch is open.
- `GET  /v1/lab/holds`: every case's holds and expiry, and the purged cases.
- `POST /v1/lab/purged/{case_id}/restore`: back into the store once every file matches the
  manifest written at purge time (missing, changed or unexpected files refuse it).
- `POST /v1/lab/purged/{case_id}/destroy`: erase a purged case, confirmed by its name.

Nothing is deleted silently. While a hold is active the case store refuses to delete the case
or an exhibit and retention expiry skips it (cases.py records each refusal); a case with a
lifecycle record is never deleted by expiry and waits for an explicit purge. A purge only moves
the case to the purged area (`<cases>/_purged/<case_id>/`), restorable until it is destroyed.
Every step is recorded: in the case's own hash-chained lifecycle log and in the audit trail
(ids, codes, role labels, counts and digests; the hold reference and the case name as SHA-256
or not at all).
"""

from __future__ import annotations

import json
import logging
import os
import shutil
from pathlib import Path
from typing import Annotated, Any

from fastapi import Path as PathParam
from fastapi import Response
from ryuzaki_core.custody import verify_chain
from ryuzaki_core.lifecycle import active_holds, holds, next_hold_id, parity, scope_digest
from ryuzaki_core.schemas.lifecycle import HOLD_ID_PATTERN, LifecycleEvent, PurgeManifest

from .audit import sha256_hex
from .case_lifecycle import (
    LifecycleUnreadable,
    append_lifecycle,
    area,
    has_lifecycle,
    inventory,
    read_lifecycle,
)
from .cases import CaseIdPath, CaseStore, Store, _audit_failed, _get, cases_router
from .cases import exhibit_ids as case_exhibits
from .errors import ApiError, error_responses, not_found
from .intake import Runner
from .lab import lab_router
from .log_redaction import SafeStr
from .review_blinding import active_session
from .transport import CASE_ID_PATTERN
from .transport_custody import (
    HoldPlace,
    HoldRelease,
    HoldsQueueResponse,
    HoldsQueueRow,
    LifecycleOut,
    PurgeArea,
    PurgedCaseAction,
    PurgedCaseOut,
    PurgeRequest,
    PurgeScopeOut,
    RestoreOut,
)

log = logging.getLogger("ryuzaki_api.lifecycle")

HoldIdPath = Annotated[str, PathParam(pattern=HOLD_ID_PATTERN)]
PurgedIdPath = Annotated[str, PathParam(pattern=CASE_ID_PATTERN)]
PURGED_DIR = "_purged"
_AREAS = ("originals", "derivatives", "indexes", "intake_staging", "lab_records", "case_records")
_OPEN_BATCH = frozenset({"open", "processing"})


def _events(store: CaseStore, case_id: str) -> list[LifecycleEvent]:
    try:
        return read_lifecycle(store._case_dir(case_id))
    except LifecycleUnreadable:
        log.warning("lifecycle log unreadable case=%s", SafeStr(case_id))
        raise ApiError(
            500, "internal_error", "The case's lifecycle log could not be read."
        ) from None


def _expired(store: CaseStore, case: dict[str, Any]) -> bool:
    return store.delete_after(case) <= store.now()


def _out(store: CaseStore, case: dict[str, Any]) -> LifecycleOut:
    events = _events(store, case["case_id"])
    expired = _expired(store, case)
    return LifecycleOut(
        case_id=case["case_id"],
        base_seq=len(events),
        holds=holds(events),
        n_active=len(active_holds(events)),
        events=events,
        chain_intact=not verify_chain(events),
        case_delete_after=store.delete_after(case),
        expired=expired,
        due_for_purge=expired and not active_holds(events),
    )


def _start(store: CaseStore, case_id: str, base_seq: int) -> list[LifecycleEvent]:
    events = _events(store, case_id)
    if base_seq != len(events):
        raise ApiError(
            409,
            "lifecycle_conflict",
            "The case's holds changed after you read them. Reload to see the current record.",
        )
    return events


def _append_and_record(
    store: CaseStore, case_id: str, fields: dict[str, Any], event: str, **audit: Any
) -> None:
    """Record in the trail first: if it cannot be written, the log is not changed."""
    try:
        store.record(case_id, event, **{k: v for k, v in audit.items() if v is not None})
    except OSError:
        raise _audit_failed() from None
    append_lifecycle(store._case_dir(case_id), {"case_id": case_id, **fields})


# -- holds ------------------------------------------------------------------------------------


@cases_router.get(
    "/{case_id}/holds",
    response_model=LifecycleOut,
    responses=error_responses(400, 404, 500),
    summary="The case's legal holds, lifecycle log and retention expiry",
)
def get_holds(case_id: CaseIdPath, response: Response, store: Store) -> LifecycleOut:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    with store._lock:
        return _out(store, case)


@cases_router.post(
    "/{case_id}/holds",
    status_code=201,
    response_model=LifecycleOut,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Place a legal hold: nothing of the case is deleted until it is released",
)
def place_hold(case_id: CaseIdPath, body: HoldPlace, store: Store) -> LifecycleOut:
    case = _get(store, case_id)
    with store._lock:
        events = _start(store, case_id, body.base_seq)
        hold_id = next_hold_id(events)
        if len(hold_id) > 4:
            raise ApiError(409, "holds_full", "A case holds at most 999 holds.")
        now = store.now()
        _append_and_record(
            store,
            case_id,
            {
                "kind": "hold_placed",
                "at": now,
                "actor_role": body.actor_role,
                "hold_id": hold_id,
                "basis": body.basis,
                "reference": body.reference,
            },
            "legal_hold_placed",
            hold_id=hold_id,
            hold_basis=body.basis,
            actor_role=body.actor_role,
            reference_sha256=sha256_hex(body.reference),
        )
        log.info("legal hold placed case=%s hold=%s", SafeStr(case_id), SafeStr(hold_id))
        return _out(store, case)


@cases_router.post(
    "/{case_id}/holds/{hold_id}/release",
    response_model=LifecycleOut,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Release a legal hold (the reason is recorded; the hold stays in the log)",
)
def release_hold(
    case_id: CaseIdPath, hold_id: HoldIdPath, body: HoldRelease, store: Store
) -> LifecycleOut:
    case = _get(store, case_id)
    with store._lock:
        events = _start(store, case_id, body.base_seq)
        hold = next((h for h in holds(events) if h.hold_id == hold_id), None)
        if hold is None:
            raise not_found()
        if not hold.active:
            raise ApiError(409, "hold_released", "That hold is already released.")
        _append_and_record(
            store,
            case_id,
            {
                "kind": "hold_released",
                "at": store.now(),
                "actor_role": body.actor_role,
                "hold_id": hold_id,
                "release_reason": body.release_reason,
            },
            "legal_hold_released",
            hold_id=hold_id,
            release_reason=body.release_reason,
            actor_role=body.actor_role,
        )
        log.info("legal hold released case=%s hold=%s", SafeStr(case_id), SafeStr(hold_id))
        return _out(store, case)


# -- purge ------------------------------------------------------------------------------------


def _scope(store: CaseStore, runner: Any, case: dict[str, Any]) -> PurgeScopeOut:
    case_id = case["case_id"]
    files = inventory(store._case_dir(case_id))
    by: dict[str, list[int]] = {a: [0, 0] for a in _AREAS}
    for f in files:
        acc = by[area(f.path)]
        acc[0] += 1
        acc[1] += f.size
    events = _events(store, case_id)
    open_batches = [b for b in runner.batches(case_id) if b["state"] in _OPEN_BATCH]
    return PurgeScopeOut(
        case_id=case_id,
        scope_sha256=scope_digest(files),
        n_files=len(files),
        n_bytes=sum(f.size for f in files),
        areas=[PurgeArea(area=a, n_files=n, n_bytes=b) for a, (n, b) in by.items()],
        n_exhibits=len(case_exhibits(case)),
        blocked_by=[h.hold_id for h in active_holds(events)],
        n_open_intake=len(open_batches),
        expired=_expired(store, case),
    )


@cases_router.get(
    "/{case_id}/purge-scope",
    response_model=PurgeScopeOut,
    responses=error_responses(400, 404, 500),
    summary="What a purge of the case would remove, by area, and the digest to confirm it",
)
def purge_scope(
    case_id: CaseIdPath, response: Response, store: Store, runner: Runner
) -> PurgeScopeOut:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    with store._lock:
        return _scope(store, runner, store._fresh(case))


def _purged_root(store: CaseStore) -> Path:
    return store._root / PURGED_DIR


def _purged_dir(store: CaseStore, case_id: str) -> Path:
    store._case_dir(case_id)  # validates the id
    return _purged_root(store) / case_id


@cases_router.post(
    "/{case_id}/purge",
    response_model=PurgedCaseOut,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Purge the case after reviewing its scope (refused while held)",
)
def purge_case(
    case_id: CaseIdPath, body: PurgeRequest, store: Store, runner: Runner
) -> PurgedCaseOut:
    case = _get(store, case_id)
    with store._lock:
        case = store._fresh(case)
        raw = store.raw(case_id) or case
        if body.confirm_name != raw["name"]:
            raise ApiError(
                422, "confirmation_mismatch", "Type the case name exactly to confirm the purge."
            )
        scope = _scope(store, runner, case)
        if scope.blocked_by:
            store.check_no_hold(case_id, "purge")
        if scope.n_open_intake:
            raise ApiError(
                409, "intake_open", "Finish or cancel the case's open intake batches first."
            )
        if body.scope_sha256 != scope.scope_sha256:
            raise ApiError(
                409,
                "purge_scope_changed",
                "The case changed after you reviewed the purge scope. Review it again.",
            )
        target = _purged_dir(store, case_id)
        if target.exists():
            raise ApiError(409, "already_purged", "A purged copy of this case already exists.")
        _append_and_record(
            store,
            case_id,
            {
                "kind": "purged",
                "at": store.now(),
                "actor_role": body.actor_role,
                "purge_reason": body.purge_reason,
                "scope_sha256": scope.scope_sha256,
            },
            "case_purged",
            purge_reason=body.purge_reason,
            scope_sha256=scope.scope_sha256,
            actor_role=body.actor_role,
            n_items=scope.n_files,
            file_bytes=scope.n_bytes,
        )
        src = store._case_dir(case_id)
        manifest = PurgeManifest(
            case_id=case_id,
            purged_at=store.now(),
            actor_role=body.actor_role,
            purge_reason=body.purge_reason,
            scope_sha256=scope.scope_sha256,
            files=tuple(inventory(src)),
        )
        target.mkdir(mode=0o700, parents=True)
        os.replace(src, target / "case")
        (target / "manifest.json").write_text(manifest.model_dump_json(), encoding="utf-8")
        log.info("case purged case=%s", SafeStr(case_id))
        return _purged_out(manifest, raw["name"])


def _purged_out(m: PurgeManifest, name: str) -> PurgedCaseOut:
    return PurgedCaseOut(
        case_id=m.case_id,
        case_name=name,
        purged_at=m.purged_at,
        purge_reason=m.purge_reason,
        actor_role=m.actor_role,
        n_files=len(m.files),
        n_bytes=sum(f.size for f in m.files),
        scope_sha256=m.scope_sha256,
    )


def _read_purged(store: CaseStore, case_id: str) -> tuple[PurgeManifest, str]:
    d = _purged_dir(store, case_id)
    try:
        manifest = PurgeManifest.model_validate_json((d / "manifest.json").read_bytes())
    except FileNotFoundError:
        raise not_found() from None
    except ValueError:
        raise ApiError(500, "internal_error", "The purge manifest could not be read.") from None
    try:
        name = str(json.loads((d / "case" / "case.json").read_bytes())["name"])
    except (OSError, ValueError, KeyError):
        name = ""
    return manifest, name


@lab_router.post(
    "/purged/{case_id}/restore",
    response_model=RestoreOut,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Restore a purged case once every file matches its purge manifest",
)
def restore_case(case_id: PurgedIdPath, body: PurgedCaseAction, store: Store) -> RestoreOut:
    with store._lock:
        manifest, name = _read_purged(store, case_id)
        if body.confirm_name != name:
            raise ApiError(
                422, "confirmation_mismatch", "Type the case name exactly to confirm the restore."
            )
        if store._case_dir(case_id).exists():
            raise ApiError(409, "case_exists", "A case with this id is already in the store.")
        src = _purged_dir(store, case_id) / "case"
        missing, changed, unexpected = parity(manifest.files, inventory(src))
        if missing or changed or unexpected:
            store._audit_safe(
                "case_restore_refused",
                case_id=case_id,
                actor_role=body.actor_role,
                n_missing=missing,
                n_changed=changed,
                n_unexpected=unexpected,
            )
            raise ApiError(
                409,
                "restore_parity_failed",
                f"The purged copy does not match its manifest ({missing} missing, {changed} "
                f"changed, {unexpected} unexpected). Nothing was restored; the refusal is "
                "recorded.",
            )
        try:
            store.record(
                case_id,
                "case_restored",
                actor_role=body.actor_role,
                n_items=len(manifest.files),
                scope_sha256=manifest.scope_sha256,
            )
        except OSError:
            raise _audit_failed() from None
        os.replace(src, store._case_dir(case_id))
        append_lifecycle(
            store._case_dir(case_id),
            {
                "case_id": case_id,
                "kind": "restored",
                "at": store.now(),
                "actor_role": body.actor_role,
            },
        )
        shutil.rmtree(_purged_dir(store, case_id), ignore_errors=True)
        log.info("case restored case=%s", SafeStr(case_id))
        return RestoreOut(case_id=case_id, restored=True, n_files=len(manifest.files))


@lab_router.post(
    "/purged/{case_id}/destroy",
    status_code=204,
    responses=error_responses(400, 404, 422, 500),
    summary="Erase a purged case permanently (confirmed by its name; recorded first)",
)
def destroy_purged(case_id: PurgedIdPath, body: PurgedCaseAction, store: Store) -> None:
    with store._lock:
        manifest, name = _read_purged(store, case_id)
        if body.confirm_name != name:
            raise ApiError(422, "confirmation_mismatch", "Type the case name exactly to confirm.")
        try:
            store.record(
                case_id,
                "purged_case_destroyed",
                actor_role=body.actor_role,
                n_items=len(manifest.files),
                scope_sha256=manifest.scope_sha256,
            )
        except OSError:
            raise _audit_failed() from None
        shutil.rmtree(_purged_dir(store, case_id), ignore_errors=True)
        log.info("purged case destroyed case=%s", SafeStr(case_id))


# -- overview ---------------------------------------------------------------------------------


@lab_router.get(
    "/holds",
    response_model=HoldsQueueResponse,
    summary="Every case's legal holds and expiry, and the purged cases awaiting restore or destroy",
)
def holds_queue(response: Response, store: Store) -> HoldsQueueResponse:
    response.headers["Cache-Control"] = "no-store"
    rows: list[HoldsQueueRow] = []
    for view in store.list():
        case_id = view["case_id"]
        raw = store.raw(case_id) or view
        with store._lock:
            events = _events(store, case_id) if has_lifecycle(store._case_dir(case_id)) else []
        act = active_holds(events)
        expired = _expired(store, raw)
        rows.append(
            HoldsQueueRow(
                case_id=case_id,
                case_name=view["name"],
                blinded=active_session(raw) is not None,
                n_active_holds=len(act),
                n_holds=len(holds(events)),
                active_hold_ids=[h.hold_id for h in act],
                oldest_active_since=min((h.placed_at for h in act), default=None),
                case_delete_after=store.delete_after(raw),
                expired=expired,
                due_for_purge=expired and not act,
            )
        )
    rows.sort(key=lambda r: (-r.n_active_holds, not r.due_for_purge, r.case_delete_after))
    purged: list[PurgedCaseOut] = []
    root = _purged_root(store)
    if root.is_dir():
        for d in sorted(root.iterdir()):
            if d.is_dir() and len(d.name) == 32:
                try:
                    m, name = _read_purged(store, d.name)
                except (ApiError, ValueError):
                    continue
                purged.append(_purged_out(m, name))
    purged.sort(key=lambda p: p.purged_at, reverse=True)
    return HoldsQueueResponse(
        rows=rows,
        purged=purged,
        n_held_cases=sum(1 for r in rows if r.n_active_holds),
        n_due_for_purge=sum(1 for r in rows if r.due_for_purge),
    )
