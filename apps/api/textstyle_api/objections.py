"""The examiner's objection review of a case (examination review ER02: virtual opposing expert).

- `GET  /v1/cases/{case_id}/objections`: the kept objections with their decisions, and each cited
  exhibit's status now.
- `POST /v1/cases/{case_id}/objections/review`: run the rules (objection_rules) over what the
  case records now: its hypothesis matrices, its kept comparisons, its import coverage, the
  activity view with the examiner's declared coverage, the case-wide reuse search, and any
  style-change scans the examiner names. Results are recomputed from the case's bytes here, as
  the export does; nothing is taken from the client but parameters.
- `PUT  /v1/cases/{case_id}/objections/{objection_id}`: the examiner accepts, edits or dismisses
  one, with a reason. `base_revision` must be the revision decided on (else 409
  `objections_conflict`). An edit's new cited exhibits must resolve in the case (RP01
  `resolve_ref`, its codes: a fabricated exhibit id is refused).

A review keeps every earlier decision: an objection proposed again keeps its id and decision,
with its statement refreshed (`changed_since_decision` says so); one no longer proposed stays,
marked not current. Storage: `<case>/objections.json` (0600, atomic, under the case store's lock,
deleted with the case). Reasons and edits are examiner text kept in case storage only. The trail
records `objections_reviewed` (counts) and `objection_decided` (id, rule, state, revision and the
SHA-256 of the reason); if it can't be written the previous file is restored (500).
"""

from __future__ import annotations

import json
import logging
from typing import Annotated, Any

from fastapi import Path as PathParam
from fastapi import Response
from pydantic import ValidationError
from textstyle_core.schemas.evidence import DIGEST_ID_PATTERN
from textstyle_core.schemas.hypotheses import HypothesisMatrix
from textstyle_core.schemas.objections import (
    Objection,
    ObjectionReview,
    ObjectionState,
    check_exhibits,
)

from .activity import case_heatmap
from .audit import canonical, sha256_hex
from .case_manifest import resolve_ref
from .cases import CaseIdPath, CaseStore, Store, _audit_failed, _get, _write_atomic, cases_router
from .errors import ApiError, error_responses, not_found
from .evidence_events import (
    case_snapshot,
    coverage_result,
    load_scope,
    resolve_scope,
    scoped_events,
)
from .hypotheses import source_statuses, stored_matrices
from .log_redaction import SafeStr
from .objection_rules import RULES_REVISION, ReviewInputs, propose
from .reuse import case_reuse
from .routes import Services, Svc
from .style_change import case_style_change
from .timeline import _cached_load
from .transport_objections import (
    OBJECTIONS_KEPT,
    ObjectionDecisionIn,
    ObjectionOut,
    ObjectionReviewIn,
    ObjectionReviewRun,
    ObjectionsResponse,
)

log = logging.getLogger("textstyle_api.objections")

ObjectionIdPath = Annotated[str, PathParam(pattern=DIGEST_ID_PATTERN)]
_STATE: dict[str, ObjectionState] = {
    "accept": "accepted",
    "edit": "edited",
    "dismiss": "dismissed",
}


# -- storage ----------------------------------------------------------------------------------


def _path(store: CaseStore, case_id: str) -> Any:
    return store._case_dir(case_id) / "objections.json"


def _read_raw(store: CaseStore, case_id: str) -> bytes | None:
    try:
        return bytes(_path(store, case_id).read_bytes())
    except FileNotFoundError:
        return None


def _stored(store: CaseStore, case_id: str) -> dict[str, Any]:
    raw = _read_raw(store, case_id)
    if raw is None:
        return {"last_review": None, "objections": []}
    try:
        body: dict[str, Any] = json.loads(raw)
        body["objections"]
    except (json.JSONDecodeError, KeyError, TypeError):
        log.warning("objections unreadable case=%s", SafeStr(case_id))
        raise ApiError(500, "internal_error", "The case's objections could not be read.") from None
    return body


def _write_and_record(
    store: CaseStore, case_id: str, body: dict[str, Any], event: str, **fields: Any
) -> None:
    """Write the new file, then the trail entry; restore the old file if the trail fails."""
    path = _path(store, case_id)
    previous = _read_raw(store, case_id)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    _write_atomic(path, json.dumps(body, ensure_ascii=False).encode())
    try:
        store.record(case_id, event, **fields)
    except OSError:
        if previous is None:
            path.unlink(missing_ok=True)
        else:
            _write_atomic(path, previous)
        raise _audit_failed() from None


def _content_sha(o: dict[str, Any]) -> str:
    keep = ("statement", "proposed_test", "exhibits", "limitation", "basis")
    return sha256_hex(canonical({k: o.get(k) for k in keep}))


# -- inputs -----------------------------------------------------------------------------------


def _inputs(
    svc: Services, store: CaseStore, case: dict[str, Any], body: ObjectionReviewIn
) -> tuple[ReviewInputs, str]:
    """What the rules read, from the case's current state (module docstring)."""
    case_id = case["case_id"]
    snapshot, scope = resolve_scope(
        case, body.snapshot_id, None, None, start=None, end=None, undated="include"
    )
    sid = snapshot.snapshot_id
    inp = ReviewInputs(
        case_id=case_id,
        matrices=[
            (HypothesisMatrix.model_validate(r["matrix"]), int(r["revision"]))
            for r in stored_matrices(store, case_id)
        ],
        comparisons=list(case.get("comparisons", [])),
        sources={s.file_id: s for s in snapshot.sources},
    )
    if case["files"]:
        _loaded, available = load_scope(svc, store, case, scope, _cached_load)
        inp.events = scoped_events(available, scope)
        for x in available:
            fid = x.source.file_id
            _, fscope = resolve_scope(
                case, sid, [fid], None, start=None, end=None, undated="include"
            )
            mine = [e for e in inp.events if e.ref.file_id == fid]
            inp.coverage[fid] = coverage_result(snapshot, fscope, [x], [x], mine)
        try:
            inp.heatmap = case_heatmap(
                case_id,
                Response(),
                svc,
                store,
                coverage=body.coverage or None,
                snapshot_id=sid,
            ).result
        except ApiError as e:
            if e.code != "range_too_long":
                raise  # the declarations themselves are refused (400 / 422)
        inp.reuse = case_reuse(
            case_id,
            Response(),
            svc,
            store,
            undated="include",
            templates="include",
            snapshot_id=sid,
        ).result
    for t in body.style_change:
        inp.style_changes.append(
            case_style_change(
                case_id,
                Response(),
                svc,
                store,
                account_ref=t.account_ref,
                start=t.start,
                reference_end=t.reference_end,
                end=t.end,
                include_assumed=t.include_assumed,
                snapshot_id=sid,
            ).result
        )
    return inp, sid


# -- output -----------------------------------------------------------------------------------


def _out(
    svc: Services, store: CaseStore, case: dict[str, Any], rec: dict[str, Any]
) -> ObjectionOut:
    objection = Objection.model_validate(rec["objection"])
    review = ObjectionReview.model_validate(rec["review"])
    cited = review.exhibits if review.exhibits is not None else objection.exhibits
    decided = rec.get("decided_sha256")
    return ObjectionOut(
        objection=objection,
        review=review,
        revision=rec["revision"],
        current=rec["current"],
        proposed_at=rec["proposed_at"],
        reviewed_at=rec["reviewed_at"],
        decided_at=rec.get("decided_at"),
        changed_since_decision=decided is not None and decided != _content_sha(rec["objection"]),
        exhibits=source_statuses(svc, store, case, list(cited)),
    )


def _response(
    svc: Services, store: CaseStore, case: dict[str, Any], body: dict[str, Any]
) -> ObjectionsResponse:
    run = body.get("last_review")
    return ObjectionsResponse(
        rules_revision=RULES_REVISION,
        last_review=None if run is None else ObjectionReviewRun.model_validate(run),
        objections=[_out(svc, store, case, r) for r in body["objections"]],
    )


# -- routes -----------------------------------------------------------------------------------


@cases_router.get(
    "/{case_id}/objections",
    response_model=ObjectionsResponse,
    responses=error_responses(400, 404, 500),
    summary="The case's opposing-expert objections and the examiner's decisions on them",
)
def list_objections(
    case_id: CaseIdPath, response: Response, svc: Svc, store: Store
) -> ObjectionsResponse:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    with store._lock:
        body = _stored(store, case_id)
    return _response(svc, store, case, body)


@cases_router.post(
    "/{case_id}/objections/review",
    response_model=ObjectionsResponse,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Propose objections by fixed rules over what the case records (no model, no text)",
)
def review_objections(
    case_id: CaseIdPath, body: ObjectionReviewIn, response: Response, svc: Svc, store: Store
) -> ObjectionsResponse:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    inp, sid = _inputs(svc, store, case, body)
    proposed = propose(inp)
    with store._lock:
        if case_snapshot(store._read(case_id) or case).snapshot_id != sid:
            raise ApiError(
                409, "snapshot_changed", "The case changed during the review: run it again."
            )
        kept = _stored(store, case_id)
        now = store.now().isoformat()
        old = {r["objection"]["objection_id"]: r for r in kept["objections"]}
        records: list[dict[str, Any]] = []
        n_new = 0
        for o in proposed:
            dumped = o.model_dump(mode="json")
            rec = old.pop(o.objection_id, None)
            if rec is None:
                n_new += 1
                rec = {
                    "review": ObjectionReview().model_dump(mode="json"),
                    "revision": 1,
                    "proposed_at": now,
                    "decided_at": None,
                    "decided_sha256": None,
                }
            records.append({**rec, "objection": dumped, "current": True, "reviewed_at": now})
        stale = [{**r, "current": False} for r in old.values()]
        n_not_current = len(stale)
        records = (records + stale)[:OBJECTIONS_KEPT]
        new_body = {
            "last_review": {
                "at": now,
                "snapshot_id": sid,
                "n_style_change": len(body.style_change),
            },
            "objections": records,
        }
        _write_and_record(
            store,
            case_id,
            new_body,
            "objections_reviewed",
            snapshot_id=sid,
            rules_revision=RULES_REVISION,
            n_objections=len(proposed),
            n_new=n_new,
            n_not_current=n_not_current,
        )
    log.info("objections reviewed case=%s n=%d", SafeStr(case_id), len(proposed))
    return _response(svc, store, case, new_body)


@cases_router.put(
    "/{case_id}/objections/{objection_id}",
    response_model=ObjectionOut,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Accept, edit or dismiss one objection, with a reason (recorded as a hash)",
)
def decide_objection(
    case_id: CaseIdPath,
    objection_id: ObjectionIdPath,
    body: ObjectionDecisionIn,
    response: Response,
    svc: Svc,
    store: Store,
) -> ObjectionOut:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    with store._lock:
        kept = _stored(store, case_id)
        i = next(
            (
                i
                for i, r in enumerate(kept["objections"])
                if r["objection"]["objection_id"] == objection_id
            ),
            None,
        )
        if i is None:
            raise not_found()
        rec = kept["objections"][i]
        if body.base_revision != rec["revision"]:
            raise ApiError(
                409,
                "objections_conflict",
                "This objection was decided in another tab or window after you opened it. "
                "Reload to see its current state.",
            )
        objection = Objection.model_validate(rec["objection"])
        edit = body.action == "edit"
        try:
            review = ObjectionReview(
                state=_STATE[body.action],
                reason=body.reason,
                statement=body.statement if edit else None,
                proposed_test=body.proposed_test if edit else None,
                exhibits=tuple(body.exhibits) if edit and body.exhibits is not None else None,
            )
            if review.exhibits is not None:
                check_exhibits(case_id, review.exhibits)
                if not review.exhibits and objection.limitation is None:
                    raise ValueError("an objection cites an exhibit or states a method limitation")
        except (ValidationError, ValueError) as e:
            msg = e.errors()[0]["msg"] if isinstance(e, ValidationError) else str(e)
            raise ApiError(
                422,
                "invalid_objection",
                f"The decision is not usable: {msg.removeprefix('Value error, ')}.",
            ) from None
        if review.exhibits is not None:
            known = {r.artifact_id() for r in objection.exhibits}
            for r in review.exhibits:
                if r.artifact_id() not in known:
                    resolve_ref(svc, store, case, r)  # 409 / 422 / 404 with RP01's codes
        revision = rec["revision"] + 1
        now = store.now().isoformat()
        rec = {
            **rec,
            "review": review.model_dump(mode="json"),
            "revision": revision,
            "decided_at": now,
            "decided_sha256": _content_sha(rec["objection"]),
        }
        kept["objections"][i] = rec
        _write_and_record(
            store,
            case_id,
            kept,
            "objection_decided",
            objection_id=objection_id,
            objection_rule=objection.rule,
            objection_state=review.state,
            objection_revision=revision,
            reason_sha256=sha256_hex(body.reason),
        )
    log.info("objection decided case=%s", SafeStr(case_id))
    return _out(svc, store, case, rec)
