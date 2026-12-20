"""Original-first verification of agent-drafted leads (agent investigator slice 3, AI-3).

A reviewer verifies AI-1's `LeadDraft`s. The reviewer must open every cited original (the
existing artifact detail and viewer: "Open message", "Show cells", "Show image") before the
agent's interpretation is shown, and the server enforces it from the audit trail, the way ER07
sessions bind decisions to what was released:

- `POST .../lead-reviews/{id}/start` records `lead_review_started` (the round begins).
- Every audited content view (`content_viewed`: `evidence_message` with the cited row,
  `artifact_record` with the cited record, `artifact_image` of the cited image, each of exactly
  the cited exhibit hash and parse revision) recorded after that event opens that original.
- `POST .../reveal` answers 409 `originals_not_opened` until every cited original (observed
  facts, supporting and contrary refs alike) is opened in this round; then it records
  `lead_interpretation_revealed`. Only then do the reads carry the claim, uncertainty,
  alternative, discriminator and the role of each citation, and, for a v2 draft
  (`investigation-lead-v2`), the typed claim and each citation's observed detail. Before it, a
  review shows the question and the originals in exhibit order without their roles.
- `POST .../decision {round, decision, rationale}` needs the reveal of this round:
  `verified`, `rejected` or `unresolved`, with the reviewer's rationale. When a cited original
  no longer resolves, it cannot be opened: the reviewer may still reject or mark the lead
  unresolved (recorded with `opened_originals: false`), never verify it.
- `POST .../promote {round}` promotes the current round's verified lead. Nothing else
  promotes: a queued draft carries no review state (AI-1's `LeadDraft` has none), and no route
  decides or promotes for the reviewer.

Originals first outside the review. `GET .../investigations/{job_id}/lead-summaries` lists a
job's leads with no interpretation (ids, draft status, claim kind, cited-original count, review
state), and `POST .../investigations/{job_id}/leads/{lead_id}/review` queues the stored draft by
id, so the browser never holds a draft's prose. `POST .../lead-reviews {draft}` and
`GET .../investigations/{job_id}/leads` stay for one release, deprecated.

Invalidation. Each round is pinned to a case snapshot (the draft's at round 1). On every read
and before every action, a review whose pinned snapshot is no longer the case's, or whose
cited originals stopped resolving, is reopened: a new round begins pinned to the current
snapshot, its views, reveal, decision and promotion start over, and `lead_review_invalidated`
is recorded with the reason (`cited_artifact_changed` when a cited original is affected, else
`snapshot_changed`) and the affected artifact ids. Queueing a changed draft of the same job and
lead reopens it with `draft_changed`.

Storage: `<case>/lead_reviews.json` (0600, written atomically under the case store's lock).
The drafts and rationales are text kept with the case; the trail records ids, counts, digests
and the rationale's length and SHA-256, never text. If the trail can't be written the previous
file is restored (500).
"""

from __future__ import annotations

import json
import logging
import secrets
from collections.abc import Iterable
from datetime import datetime
from typing import Annotated, Any

from fastapi import Path as PathParam
from fastapi import Response
from ryuzaki_core.schemas.artifacts import (
    ArtifactRef,
    ImageLocator,
    MessageLocator,
    RecordLocator,
    ResolveStatus,
)
from ryuzaki_core.schemas.evidence import DIGEST_ID_PATTERN, exhibit_number
from ryuzaki_core.schemas.investigation import LEAD_ID_PATTERN, InvestigationJob, LeadDraft
from ryuzaki_core.schemas.investigation_v2 import LeadDraftV2, load_lead_draft

from .audit import sha256_hex
from .case_manifest import resolve_ref
from .cases import CaseIdPath, CaseStore, Store, _audit_failed, _get, _write_atomic, cases_router
from .errors import ApiError, error_responses, not_found
from .evidence_events import case_snapshot
from .log_redaction import SafeStr
from .routes import Services, Svc
from .transport_lead_reviews import (
    REVIEWS_MAX,
    CitationRole,
    LeadCitation,
    LeadDecisionIn,
    LeadDecisionOut,
    LeadInterpretation,
    LeadInvalidationOut,
    LeadOriginal,
    LeadReviewOut,
    LeadReviewQueueIn,
    LeadReviewsResponse,
    LeadReviewState,
    LeadRoundIn,
    LeadSummariesResponse,
    LeadSummary,
)

log = logging.getLogger("ryuzaki_api.lead_reviews")

ReviewIdPath = Annotated[str, PathParam(pattern=DIGEST_ID_PATTERN)]
LeadIdPath = Annotated[str, PathParam(pattern=LEAD_ID_PATTERN)]
JobIdPath = Annotated[str, PathParam(pattern=DIGEST_ID_PATTERN)]


def _job_record(store: CaseStore, case_id: str, job_id: str) -> dict[str, Any]:
    """A stored investigation job with its lead drafts (call under the store's lock). Imported
    here, not at module load, so the route order (and the OpenAPI spec) is unchanged."""
    from .investigations import _find, _records

    jobs = _records(store, case_id)
    return jobs[_find(jobs, job_id)]


_STATUS: dict[str, ResolveStatus] = {
    "ref_other_case": "ref_other_case",
    "source_deleted": "source_deleted",
    "revision_incompatible": "revision_incompatible",
    "source_unavailable": "source_unavailable",
    "locator_unsupported": "locator_unsupported",
    "ref_not_found": "locator_out_of_range",
}


# -- storage ----------------------------------------------------------------------------------


def _path(store: CaseStore, case_id: str) -> Any:
    return store._case_dir(case_id) / "lead_reviews.json"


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
        records: list[dict[str, Any]] = json.loads(raw)["reviews"]
    except (json.JSONDecodeError, KeyError, TypeError):
        log.warning("lead reviews unreadable case=%s", SafeStr(case_id))
        raise ApiError(
            500, "internal_error", "The case's lead reviews could not be read."
        ) from None
    return records


def _write_and_record(
    store: CaseStore, case_id: str, records: list[dict[str, Any]], event: str, **fields: Any
) -> None:
    """Write the new file, then the trail entry; restore the old file if the trail fails."""
    path = _path(store, case_id)
    previous = _read_raw(store, case_id)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    _write_atomic(path, json.dumps({"reviews": records}, ensure_ascii=False).encode())
    try:
        store.record(case_id, event, **fields)
    except OSError:
        if previous is None:
            path.unlink(missing_ok=True)
        else:
            _write_atomic(path, previous)
        raise _audit_failed() from None


def _record_only(store: CaseStore, case_id: str, event: str, **fields: Any) -> None:
    try:
        store.record(case_id, event, **fields)
    except OSError:
        raise _audit_failed() from None


def _ids(rec: dict[str, Any]) -> dict[str, Any]:
    return {
        "lead_review_id": rec["review_id"],
        "lead_id": rec["draft"]["lead_id"],
        "investigation_job_id": rec["draft"]["job_id"],
        "lead_round": rec["round"],
    }


# -- citations and views ----------------------------------------------------------------------


def _citations(draft: LeadDraft) -> list[tuple[CitationRole, ArtifactRef]]:
    return [
        *(("observed_fact", r) for r in draft.observed_facts),
        *(("supporting", r) for r in draft.supporting_refs),
        *(("contrary", r) for r in draft.contrary_refs),
    ]


def _originals(draft: LeadDraft) -> list[ArtifactRef]:
    """Each distinct cited ref once, in exhibit order (no role, no draft order)."""
    seen: dict[str, ArtifactRef] = {}
    for _, r in _citations(draft):
        seen.setdefault(r.artifact_id(), r)
    return sorted(
        seen.values(), key=lambda r: (exhibit_number(r.file_id), r.locator.kind, r.artifact_id())
    )


def _viewable(r: ArtifactRef) -> bool:
    return r.derivative is None and isinstance(
        r.locator, MessageLocator | RecordLocator | ImageLocator
    )


def _status(svc: Services, store: CaseStore, case: dict[str, Any], r: ArtifactRef) -> ResolveStatus:
    try:
        resolve_ref(svc, store, case, r)
    except ApiError as e:
        return _STATUS.get(e.code, "source_unavailable")
    return "ok"


def _record_view_ids(
    svc: Services, store: CaseStore, case: dict[str, Any], r: ArtifactRef
) -> set[str]:
    """A cited record's id, and the id of the same record as the artifact table refers to it
    (its locator with the reader's line, native id and time), which is the ref the detail view
    sends."""
    ids = {r.artifact_id()}
    loc = r.locator
    if isinstance(loc, RecordLocator):
        try:
            read = resolve_ref(svc, store, case, r)
        except ApiError:
            return ids
        e = read.records[loc.record_index]
        table = RecordLocator(
            record_index=e.record_index,
            source_line=e.source_line,
            native_record_id=e.native_record_id,
            native_time=e.native_time,
        )
        ids.add(r.model_copy(update={"locator": table}).artifact_id())
    return ids


def _opens(e: dict[str, Any], r: ArtifactRef, record_ids: set[str]) -> bool:
    """Whether a `content_viewed` event showed the content of the cited original `r`."""
    if e.get("event") != "content_viewed" or r.derivative is not None:
        return False
    if (e.get("file_id"), e.get("file_sha256"), e.get("parse_revision")) != (
        r.file_id,
        r.file_sha256,
        r.parse_revision,
    ):
        return False
    loc = r.locator
    if isinstance(loc, MessageLocator):
        return e.get("kind") == "evidence_message" and e.get("row_index") == loc.row_index
    if isinstance(loc, ImageLocator):
        # The image view shows the whole image; a cited region is an overlay on it.
        return e.get("kind") == "artifact_image"
    if isinstance(loc, RecordLocator):
        return e.get("kind") == "artifact_record" and e.get("artifact_id") in record_ids
    return False


def _round_events(
    history: list[dict[str, Any]], rec: dict[str, Any]
) -> tuple[int | None, bool, list[dict[str, Any]]]:
    """(the seq of this round's start, whether it was revealed, the events after the start)."""
    rid, rnd = rec["review_id"], rec["round"]
    start = None
    for i, e in enumerate(history):
        if (
            e.get("event") == "lead_review_started"
            and e.get("lead_review_id") == rid
            and e.get("lead_round") == rnd
        ):
            start = i
    if start is None:
        return None, False, []
    after = history[start + 1 :]
    revealed = any(
        e.get("event") == "lead_interpretation_revealed"
        and e.get("lead_review_id") == rid
        and e.get("lead_round") == rnd
        for e in after
    )
    return int(history[start]["seq"]), revealed, after


# -- invalidation -----------------------------------------------------------------------------


def _sync(
    svc: Services, store: CaseStore, case: dict[str, Any], records: list[dict[str, Any]]
) -> None:
    """Reopen every review whose round no longer matches the case (module docstring). Called
    under the store's lock; writes and records each reopening."""
    case_id = case["case_id"]
    snap = case_snapshot(case).snapshot_id
    for i, rec in enumerate(records):
        draft = load_lead_draft(rec["draft"])
        broken = sorted(
            r.artifact_id() for r in _originals(draft) if _status(svc, store, case, r) != "ok"
        )
        known = set(rec.get("round_broken", []))
        if snap == rec["round_snapshot_id"] and set(broken) <= known:
            continue
        changed = sorted(set(broken) - known)
        reason = "cited_artifact_changed" if changed else "snapshot_changed"
        _reopen(store, case_id, records, i, reason, changed, snap, broken)


def _reopen(
    store: CaseStore,
    case_id: str,
    records: list[dict[str, Any]],
    i: int,
    reason: str,
    changed: list[str],
    snap: str,
    broken: list[str],
) -> None:
    rec = records[i]
    rnd = rec["round"] + 1
    now = store.now().isoformat()
    records[i] = {
        **rec,
        "round": rnd,
        "round_snapshot_id": snap,
        "round_broken": broken,
        "promoted": None,
        "invalidations": [
            *rec["invalidations"],
            {"round": rnd, "reason": reason, "changed_artifact_ids": changed, "at": now},
        ],
    }
    _write_and_record(
        store,
        case_id,
        records,
        "lead_review_invalidated",
        **_ids(records[i]),
        invalidation_reason=reason,
        changed_artifact_ids=changed,
        lead_snapshot_id=snap,
    )
    log.info("lead review reopened case=%s reason=%s", SafeStr(case_id), SafeStr(reason))


# -- output -----------------------------------------------------------------------------------


def _state(
    rec: dict[str, Any], started: bool, revealed: bool, decision: dict[str, Any] | None
) -> LeadReviewState:
    if rec.get("promoted"):
        return "promoted"
    if decision is not None:
        d: LeadReviewState = decision["decision"]
        return d
    if revealed:
        return "interpretation_shown"
    if started:
        return "opening_originals"
    return "reopened" if rec["round"] > 1 else "not_started"


def _out(
    svc: Services,
    store: CaseStore,
    case: dict[str, Any],
    rec: dict[str, Any],
    history: list[dict[str, Any]],
) -> LeadReviewOut:
    draft = load_lead_draft(rec["draft"])
    start, revealed, after = _round_events(history, rec)
    originals = []
    for r in _originals(draft):
        ids = _record_view_ids(svc, store, case, r)
        originals.append(
            LeadOriginal(
                artifact_id=r.artifact_id(),
                ref=r,
                status=_status(svc, store, case, r),
                opened=start is not None and any(_opens(e, r, ids) for e in after),
            )
        )
    decisions = [LeadDecisionOut.model_validate(d) for d in rec["decisions"]]
    current = next((d for d in reversed(rec["decisions"]) if d["round"] == rec["round"]), None)
    v2 = draft if isinstance(draft, LeadDraftV2) else None
    interpretation = (
        LeadInterpretation(
            draft_status=draft.status,
            schema_version=draft.schema_version,
            claim=v2.claim if v2 else None,
            scoped_claim=draft.scoped_claim,
            uncertainty=draft.uncertainty,
            alternative_explanation=draft.alternative_explanation,
            discriminator=draft.discriminator,
            citations=[
                LeadCitation(
                    artifact_id=r.artifact_id(),
                    role=role,
                    observed=v2.observation_of(r.artifact_id()) if v2 else None,
                )
                for role, r in _citations(draft)
            ],
        )
        if revealed
        else None
    )
    promoted = rec.get("promoted")
    return LeadReviewOut(
        review_id=rec["review_id"],
        lead_id=draft.lead_id,
        job_id=draft.job_id,
        question=draft.question,
        queued_at=rec["queued_at"],
        round=rec["round"],
        state=_state(rec, start is not None, revealed, current),
        snapshot_id=rec["round_snapshot_id"],
        current_snapshot_id=case_snapshot(case).snapshot_id,
        draft_digest=rec["draft_digest"],
        originals=originals,
        n_opened=sum(o.opened for o in originals),
        interpretation=interpretation,
        decisions=decisions,
        invalidations=[LeadInvalidationOut.model_validate(x) for x in rec["invalidations"]],
        promoted_at=promoted["at"] if promoted else None,
    )


def _find(records: list[dict[str, Any]], review_id: str) -> int:
    i = next((i for i, r in enumerate(records) if r["review_id"] == review_id), None)
    if i is None:
        raise not_found()
    return i


def _check_round(rec: dict[str, Any], rnd: int) -> None:
    if rnd != rec["round"]:
        raise ApiError(
            409,
            "lead_round_conflict",
            "This lead was reopened after you began reviewing it: a cited exhibit or the case "
            "changed. Reload, open the originals again, then decide.",
        )


def _load(
    svc: Services, store: CaseStore, case_id: str
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """The case and its synced reviews (call under the store's lock)."""
    case = _get(store, case_id)
    records = _stored(store, case_id)
    _sync(svc, store, case, records)
    return case, records


def _one(
    svc: Services, store: CaseStore, case: dict[str, Any], rec: dict[str, Any]
) -> LeadReviewOut:
    return _out(svc, store, case, rec, store.history(case["case_id"]))


def _refs_ok(
    svc: Services, store: CaseStore, case: dict[str, Any], refs: Iterable[ArtifactRef]
) -> None:
    for r in refs:
        if not _viewable(r):
            raise ApiError(
                422,
                "citation_not_viewable",
                "Every cited original must be a message, a record or an image that the "
                "artifact detail can open.",
            )
        resolve_ref(svc, store, case, r)  # RP01's codes


# -- routes -----------------------------------------------------------------------------------


@cases_router.get(
    "/{case_id}/lead-reviews",
    response_model=LeadReviewsResponse,
    responses=error_responses(400, 404, 500),
    summary="Drafted leads under review (interpretation only after the originals are opened)",
)
def list_lead_reviews(
    case_id: CaseIdPath, response: Response, svc: Svc, store: Store
) -> LeadReviewsResponse:
    response.headers["Cache-Control"] = "no-store"
    with store._lock:
        case, records = _load(svc, store, case_id)
        history = store.history(case_id)
        return LeadReviewsResponse(
            snapshot_id=case_snapshot(case).snapshot_id,
            reviews=[_out(svc, store, case, r, history) for r in records],
        )


@cases_router.post(
    "/{case_id}/lead-reviews",
    response_model=LeadReviewOut,
    status_code=201,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Queue an agent-drafted lead for original-first review (deprecated: posts the draft)",
    deprecated=True,
)
def queue_lead_review(
    case_id: CaseIdPath, body: LeadReviewQueueIn, response: Response, svc: Svc, store: Store
) -> LeadReviewOut:
    """Deprecated for one release: the client sends the whole draft back, so it had to hold the
    agent's prose. Use `POST .../investigations/{job_id}/leads/{lead_id}/review`, which copies
    the stored draft on the server."""
    response.headers["Cache-Control"] = "no-store"
    return _queue(svc, store, case_id, body.draft, response)


@cases_router.post(
    "/{case_id}/investigations/{job_id}/leads/{lead_id}/review",
    response_model=LeadReviewOut,
    status_code=201,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Queue a job's stored lead draft for original-first review, by id",
)
def queue_lead_review_by_id(
    case_id: CaseIdPath,
    job_id: JobIdPath,
    lead_id: LeadIdPath,
    response: Response,
    svc: Svc,
    store: Store,
) -> LeadReviewOut:
    """The server copies the job's stored draft into the review queue: the browser never needs
    the draft's prose. Same checks, events and answers as queueing the draft itself (201 new,
    200 already queued)."""
    response.headers["Cache-Control"] = "no-store"
    with store._lock:
        _get(store, case_id)
        stored = _job_record(store, case_id, job_id).get("leads", [])
    raw = next((x for x in stored if x.get("lead_id") == lead_id), None)
    if raw is None:
        raise not_found()
    return _queue(svc, store, case_id, load_lead_draft(raw), response)


def _queue(
    svc: Services, store: CaseStore, case_id: str, draft: LeadDraft, response: Response
) -> LeadReviewOut:
    with store._lock:
        case, records = _load(svc, store, case_id)
        if draft.case_id != case_id:
            raise ApiError(422, "ref_other_case", "The lead belongs to another case.")
        snap = case_snapshot(case).snapshot_id
        if draft.snapshot_id != snap:
            raise ApiError(
                409,
                "lead_snapshot_stale",
                "The lead was drafted on an earlier state of the case. Run the investigation "
                "again on the current exhibits.",
            )
        _refs_ok(svc, store, case, _originals(draft))
        digest = draft.draft_digest()
        dump = draft.model_dump(mode="json")
        i = next(
            (
                i
                for i, r in enumerate(records)
                if (r["draft"]["job_id"], r["draft"]["lead_id"]) == (draft.job_id, draft.lead_id)
            ),
            None,
        )
        if i is not None:
            response.status_code = 200
            if records[i]["draft_digest"] != digest:
                records[i] = {**records[i], "draft": dump, "draft_digest": digest}
                changed = sorted(r.artifact_id() for r in _originals(draft))
                _reopen(store, case_id, records, i, "draft_changed", changed, snap, [])
            return _one(svc, store, case, records[i])
        if len(records) >= REVIEWS_MAX:
            raise ApiError(409, "too_many_lead_reviews", f"A case keeps at most {REVIEWS_MAX}.")
        rec = {
            "review_id": secrets.token_hex(16),
            "draft": dump,
            "draft_digest": digest,
            "queued_at": store.now().isoformat(),
            "round": 1,
            "round_snapshot_id": snap,
            "round_broken": [],
            "decisions": [],
            "invalidations": [],
            "promoted": None,
        }
        records.append(rec)
        _write_and_record(
            store,
            case_id,
            records,
            "lead_review_queued",
            **_ids(rec),
            lead_draft_digest=digest,
            lead_snapshot_id=snap,
            n_cited=len(_originals(draft)),
        )
        log.info("lead queued for review case=%s", SafeStr(case_id))
        return _one(svc, store, case, rec)


@cases_router.get(
    "/{case_id}/investigations/{job_id}/lead-summaries",
    response_model=LeadSummariesResponse,
    responses=error_responses(400, 404, 500),
    summary="A job's leads without their interpretation: ids, status, claim kind, review state",
)
def list_lead_summaries(
    case_id: CaseIdPath, job_id: JobIdPath, response: Response, svc: Svc, store: Store
) -> LeadSummariesResponse:
    """What the case's lead lists show outside the review pane (originals first): no claim,
    uncertainty, alternative, discriminator, claim subject or observed detail. The review
    state is the current round's, after the same invalidation check as the review reads."""
    response.headers["Cache-Control"] = "no-store"
    with store._lock:
        case, reviews = _load(svc, store, case_id)
        record = _job_record(store, case_id, job_id)
        history = store.history(case_id)
        by_lead = {(r["draft"]["job_id"], r["draft"]["lead_id"]): r for r in reviews}
        out = []
        for raw in record.get("leads", []):
            draft = load_lead_draft(raw)
            rec = by_lead.get((draft.job_id, draft.lead_id))
            state: LeadReviewState | None = None
            if rec is not None:
                start, revealed, _ = _round_events(history, rec)
                decision = next(
                    (d for d in reversed(rec["decisions"]) if d["round"] == rec["round"]), None
                )
                state = _state(rec, start is not None, revealed, decision)
            out.append(
                LeadSummary(
                    lead_id=draft.lead_id,
                    job_id=draft.job_id,
                    schema_version=draft.schema_version,
                    status=draft.status,
                    claim_kind=draft.claim.kind if isinstance(draft, LeadDraftV2) else None,
                    n_cited=len(_originals(draft)),
                    review_id=rec["review_id"] if rec else None,
                    review_state=state,
                    review_round=rec["round"] if rec else None,
                )
            )
        snap = InvestigationJob.model_validate(record["job"]).snapshot_id
        return LeadSummariesResponse(
            job_id=job_id, current=case_snapshot(case).snapshot_id == snap, leads=out
        )


@cases_router.get(
    "/{case_id}/lead-reviews/{review_id}",
    response_model=LeadReviewOut,
    responses=error_responses(400, 404, 500),
    summary="One drafted lead under review",
)
def get_lead_review(
    case_id: CaseIdPath, review_id: ReviewIdPath, response: Response, svc: Svc, store: Store
) -> LeadReviewOut:
    response.headers["Cache-Control"] = "no-store"
    with store._lock:
        case, records = _load(svc, store, case_id)
        return _one(svc, store, case, records[_find(records, review_id)])


@cases_router.post(
    "/{case_id}/lead-reviews/{review_id}/start",
    response_model=LeadReviewOut,
    responses=error_responses(400, 404, 409, 500),
    summary="Begin this round's review: originals opened from now on count",
)
def start_lead_review(
    case_id: CaseIdPath,
    review_id: ReviewIdPath,
    body: LeadRoundIn,
    response: Response,
    svc: Svc,
    store: Store,
) -> LeadReviewOut:
    response.headers["Cache-Control"] = "no-store"
    with store._lock:
        case, records = _load(svc, store, case_id)
        rec = records[_find(records, review_id)]
        _check_round(rec, body.round)
        start, _, _ = _round_events(store.history(case_id), rec)
        if start is None:
            draft = load_lead_draft(rec["draft"])
            _record_only(
                store, case_id, "lead_review_started", **_ids(rec), n_cited=len(_originals(draft))
            )
        return _one(svc, store, case, rec)


@cases_router.post(
    "/{case_id}/lead-reviews/{review_id}/reveal",
    response_model=LeadReviewOut,
    responses=error_responses(400, 404, 409, 500),
    summary="Show the agent's interpretation (refused until every cited original is opened)",
)
def reveal_lead_interpretation(
    case_id: CaseIdPath,
    review_id: ReviewIdPath,
    body: LeadRoundIn,
    response: Response,
    svc: Svc,
    store: Store,
) -> LeadReviewOut:
    response.headers["Cache-Control"] = "no-store"
    with store._lock:
        case, records = _load(svc, store, case_id)
        rec = records[_find(records, review_id)]
        _check_round(rec, body.round)
        out = _one(svc, store, case, rec)
        if out.interpretation is not None:
            return out
        if out.state in ("not_started", "reopened"):
            raise ApiError(409, "lead_review_not_started", "Begin the review first.")
        if out.n_opened < len(out.originals):
            raise ApiError(
                409,
                "originals_not_opened",
                f"Open each cited original first: {out.n_opened} of {len(out.originals)} "
                "opened in this review.",
            )
        _record_only(
            store,
            case_id,
            "lead_interpretation_revealed",
            **_ids(rec),
            n_cited=len(out.originals),
            n_opened=out.n_opened,
        )
        return _one(svc, store, case, rec)


@cases_router.post(
    "/{case_id}/lead-reviews/{review_id}/decision",
    response_model=LeadReviewOut,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Mark the lead verified, rejected or unresolved, with the reviewer's rationale",
)
def decide_lead(
    case_id: CaseIdPath,
    review_id: ReviewIdPath,
    body: LeadDecisionIn,
    response: Response,
    svc: Svc,
    store: Store,
) -> LeadReviewOut:
    response.headers["Cache-Control"] = "no-store"
    rationale = body.rationale.strip()
    if not rationale:
        raise ApiError(422, "rationale_required", "Give the reason for your decision.")
    with store._lock:
        case, records = _load(svc, store, case_id)
        i = _find(records, review_id)
        rec = records[i]
        _check_round(rec, body.round)
        out = _one(svc, store, case, rec)
        if out.state == "promoted":
            raise ApiError(409, "lead_promoted", "This lead was promoted in this round.")
        unavailable = any(o.status != "ok" for o in out.originals)
        if unavailable and body.decision == "verified":
            raise ApiError(
                409,
                "originals_unavailable",
                "A cited original can't be opened now, so this lead can't be verified.",
            )
        if not unavailable and out.interpretation is None:
            raise ApiError(
                409,
                "interpretation_not_shown",
                "Open each cited original and show the interpretation before deciding.",
            )
        decision = {
            "round": rec["round"],
            "decision": body.decision,
            "rationale": rationale,
            "decided_at": store.now().isoformat(),
            "draft_digest": rec["draft_digest"],
            "snapshot_id": rec["round_snapshot_id"],
            "opened_originals": not unavailable,
        }
        records[i] = {**rec, "decisions": [*rec["decisions"], decision]}
        _write_and_record(
            store,
            case_id,
            records,
            "lead_review_decided",
            **_ids(rec),
            lead_decision=body.decision,
            rationale_length=len(rationale),
            rationale_sha256=sha256_hex(rationale),
            lead_draft_digest=rec["draft_digest"],
            lead_snapshot_id=rec["round_snapshot_id"],
            n_cited=len(out.originals),
            n_opened=out.n_opened,
        )
        log.info("lead decided case=%s", SafeStr(case_id))
        return _one(svc, store, case, records[i])


@cases_router.post(
    "/{case_id}/lead-reviews/{review_id}/promote",
    response_model=LeadReviewOut,
    responses=error_responses(400, 404, 409, 500),
    summary="Promote a lead the reviewer verified in this round (the only way to promote)",
)
def promote_lead(
    case_id: CaseIdPath,
    review_id: ReviewIdPath,
    body: LeadRoundIn,
    response: Response,
    svc: Svc,
    store: Store,
) -> LeadReviewOut:
    response.headers["Cache-Control"] = "no-store"
    with store._lock:
        case, records = _load(svc, store, case_id)
        i = _find(records, review_id)
        rec = records[i]
        _check_round(rec, body.round)
        out = _one(svc, store, case, rec)
        if out.state == "promoted":
            return out
        if out.state != "verified":
            raise ApiError(
                409,
                "lead_not_verified",
                "Only a lead you verified in this review can be promoted.",
            )
        now: datetime = store.now()
        records[i] = {**rec, "promoted": {"round": rec["round"], "at": now.isoformat()}}
        _write_and_record(
            store,
            case_id,
            records,
            "lead_promoted",
            **_ids(rec),
            lead_draft_digest=rec["draft_digest"],
            lead_snapshot_id=rec["round_snapshot_id"],
        )
        log.info("lead promoted case=%s", SafeStr(case_id))
        return _one(svc, store, case, records[i])
