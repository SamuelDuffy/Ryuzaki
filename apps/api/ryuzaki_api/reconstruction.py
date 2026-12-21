"""Conversation reconstruction (roadmap Phase 08, first slice).

- `GET /v1/cases/{case_id}/reconstruction?file_id=..`: overlapping exports of one conversation
  reconciled into a partial chronology (`conversation_reconstruction`, `derived_measurement`;
  payload `ReconstructionPayload`). Every occurrence keeps its Phase 01 `MessageRef`; records
  that join exhibits list the checks they rest on; conflicts, possible duplicates, undated and
  unresolved items stay visible. `insufficient` (`no_overlapping_exports`) when no two scoped
  exports share a grounded namespace: nothing is reconciled then.
- `POST /v1/cases/{case_id}/reconstruction/decisions {kind, refs, basis}`: the examiner joins
  (`same_record`) or separates (`distinct_records`) occurrences. Every ref goes through RP01
  `resolve_ref`. Audited `reconstruction_decided` with ids and codes only.
- `DELETE .../decisions/{decision_id}`: withdraw it (audited `reconstruction_withdrawn`).

Grounded formats (identity rules in `ryuzaki_core.reconstruction`): DiscordChatExporter
(`discord`, the channel id), Telegram Desktop supergroup and channel exports (`telegram`, the
chat id) and email (`email`, the Message-ID inside the thread root its headers state). Equal
message ids join only inside one such conversation. Telegram chats whose ids are numbered per
account, and Discord exports without a channel id, are `no_conversation_id`; every other format
(WhatsApp text exports included) is `format_not_supported`. Neither joins anything across
exhibits. The ER09 dependency graph supplies each exhibit's
distinct sources, so two copies of one export never count as two sources.

Message text is read only inside the request to compare contents (a digest that is never
returned) and dropped; no text, file name or account label is returned, logged or audited.
Decisions live in `<case_id>/reconstruction.json` (deleted with the case).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Any

from fastapi import Path as PathParam
from fastapi import Query, Response
from ryuzaki_core.ingest import PARSER_VERSION
from ryuzaki_core.ingest.projection import PROJECTION_REVISION
from ryuzaki_core.reconstruction import (
    GROUNDED_FORMATS,
    RECONSTRUCTION_REVISION,
    ObservedMessage,
    observed_messages,
    read_namespaces,
    reconstruct,
)
from ryuzaki_core.schemas.artifacts import ArtifactRef
from ryuzaki_core.schemas.evidence import (
    DIGEST_ID_PATTERN,
    CaseSnapshot,
    CoverageCount,
    SnapshotSource,
    digest_id,
)
from ryuzaki_core.schemas.reconstruction import (
    DECISIONS_MAX,
    RECONSTRUCTION_FEATURE,
    RECORDS_MAX,
    CaseReconstructionResponse,
    ReconstructionDecision,
    ReconstructionDecisionRequest,
    ReconstructionExhibit,
    ReconstructionPayload,
    ReconstructionResult,
)

from .audit import canonical, sha256_hex
from .case_manifest import resolve_ref
from .cases import CaseIdPath, CaseStore, Store, _audit_failed, _get, _write_atomic, cases_router
from .dependencies import exhibit_sources
from .errors import ApiError, error_responses
from .evidence_events import case_snapshot, load_scope, resolve_scope
from .routes import Services, Svc

DecisionIdPath = Annotated[str, PathParam(pattern=DIGEST_ID_PATTERN)]
FileIds = Annotated[
    list[str] | None, Query(description="Exhibits to reconcile (repeat); omit for all.")
]
LIMITS = (
    "A record joins exports only when the same message id appears in the same conversation, "
    "and the conversation is read from the export: a Discord channel id, a Telegram "
    "supergroup or channel id, or an email thread root from the message headers. Telegram "
    "chats whose ids are numbered per account, and formats without message ids (WhatsApp "
    "text exports), join nothing. Joined records list every check they rest on; a shared id "
    "whose content, time, account or reply target differs is shown as a conflict, not "
    "combined. Telegram times carry no zone, so two exports made in different zones show a "
    "time conflict. Equal content without a shared id is listed as a possible duplicate and "
    "never joined. Undated records are bounded only by the nearest dated rows of exports "
    "whose rows are in time order; a bound can be wrong when an undated row was moved in the "
    "export, which the export does not show. Missing messages are never created: a reply "
    "whose target is absent, or in another conversation, stays unresolved. This says how the "
    "exports relate, not who wrote anything."
)


# -- decisions --------------------------------------------------------------------------------


def _decisions_path(store: CaseStore, case_id: str) -> Path:
    return store._case_dir(case_id) / "reconstruction.json"


def read_decisions(store: CaseStore, case_id: str) -> list[dict[str, Any]]:
    try:
        raw = _decisions_path(store, case_id).read_bytes()
    except FileNotFoundError:
        return []
    out: list[dict[str, Any]] = json.loads(raw)
    return out


def _decision(entry: dict[str, Any], current: dict[str, SnapshotSource]) -> ReconstructionDecision:
    """A stored, not withdrawn, decision with its state against the current snapshot."""
    d = ReconstructionDecision.model_validate({**entry, "state": "active"})
    for r in d.refs:
        src = current.get(r.file_id)
        if src is None:
            return d.model_copy(update={"state": "stale", "stale_reason": "source_deleted"})
        if (src.file_sha256, src.parse_revision) != (r.file_sha256, r.parse_revision):
            return d.model_copy(update={"state": "stale", "stale_reason": "revision_incompatible"})
    return d


def _live_decisions(
    store: CaseStore, case_id: str, current: dict[str, SnapshotSource]
) -> list[ReconstructionDecision]:
    return [
        _decision(e, current)
        for e in read_decisions(store, case_id)
        if e.get("withdrawn_seq") is None
    ]


# -- observations -----------------------------------------------------------------------------


def _config_sha256() -> str:
    return sha256_hex(
        canonical(
            {
                "reconstruction": RECONSTRUCTION_REVISION,
                "grounded_formats": list(GROUNDED_FORMATS),
                "projection": PROJECTION_REVISION,
                "parser_version": PARSER_VERSION,
            }
        )
    )


def build_reconstruction(
    svc: Services,
    store: CaseStore,
    case: dict[str, Any],
    snapshot: CaseSnapshot,
    file_ids: list[str] | None,
) -> ReconstructionResult:
    """The reconstruction of the scoped message exhibits on the current snapshot."""
    case_id = case["case_id"]
    _, scope = resolve_scope(
        case, snapshot.snapshot_id, file_ids, None, start=None, end=None, undated="include"
    )
    loaded, available = (
        load_scope(svc, store, case, scope)
        if any(not scope.file_ids or f["file_id"] in scope.file_ids for f in case["files"])
        else ([], [])
    )
    current = {s.file_id: s for s in snapshot.sources}
    decisions = _live_decisions(store, case_id, current)
    exhibits: list[ReconstructionExhibit] = []
    msgs: list[ObservedMessage] = []
    shared: dict[str, int] = {}  # exhibits per grounded conversation (email: per thread)
    for x in loaded:
        if x.problem is not None:
            exhibits.append(
                ReconstructionExhibit(
                    file_id=x.source.file_id,
                    importer=x.source.importer,
                    state="unavailable",
                    n_messages=0,
                    n_native_ids=0,
                    source_order="undetermined",
                )
            )
            continue
        assert x.parsed is not None
        ns = read_namespaces(x.source.importer, x.parsed, x.data)
        msgs += observed_messages(x.parsed, x.events, ns)
        for name in ns.namespaces():
            shared[name] = shared.get(name, 0) + 1
        exhibits.append(
            ReconstructionExhibit(
                file_id=x.source.file_id,
                importer=x.source.importer,
                state=ns.state,
                namespace=ns.namespace,
                n_messages=len(x.events),
                n_native_ids=sum(e.native_message_id is not None for e in x.events),
                source_order="undetermined",
            )
        )
    reasons: list[str] = []
    status: Any = "ready"
    payload: ReconstructionPayload | None = None
    coverage: list[CoverageCount] = [
        CoverageCount(name="exhibits", count=len(loaded), unit="exhibits"),
        CoverageCount(name="observations", count=len(msgs), unit="messages"),
    ]
    if len(msgs) > RECORDS_MAX:
        status, reasons = "unavailable", ["too_many_records"]
    else:
        rec = reconstruct(msgs, decisions, exhibit_sources(store, case, snapshot))
        exhibits = [
            e.model_copy(update={"source_order": rec.source_order.get(e.file_id, "undetermined")})
            for e in exhibits
        ]
        c = rec.counts
        payload = ReconstructionPayload(
            exhibits=tuple(exhibits),
            records=rec.records,
            possible_duplicates=rec.possible_duplicates,
            order_conflicts=rec.order_conflicts,
            decisions=tuple(decisions),
            counts=c,
            limits=LIMITS,
        )
        coverage += [
            CoverageCount(name="records", count=c.n_records, unit="records"),
            CoverageCount(name="records_combined", count=c.n_combined, unit="records"),
            CoverageCount(name="records_conflict", count=c.n_conflict, unit="records"),
            CoverageCount(name="possible_duplicates", count=c.n_possible_duplicates, unit="groups"),
            CoverageCount(name="time_unknown", count=c.n_time_unknown, unit="records"),
            CoverageCount(name="replies_missing", count=c.n_replies_missing, unit="replies"),
        ]
        if not loaded:
            status, reasons = "insufficient", ["no_message_exhibits"]
        elif not any(n >= 2 for n in shared.values()):
            status, reasons = "insufficient", ["no_overlapping_exports"]
        elif len(available) < len(loaded):
            status, reasons = "partial", ["source_unavailable"]
    return ReconstructionResult.seal(  # type: ignore[return-value]
        feature=RECONSTRUCTION_FEATURE,
        feature_revision=RECONSTRUCTION_REVISION,
        case_id=case_id,
        snapshot_id=snapshot.snapshot_id,
        scope=scope,
        config_sha256=_config_sha256(),
        status=status,
        reasons=tuple(reasons),
        observation_class="derived_measurement",
        coverage=tuple(coverage),
        payload=payload,
    )


# -- routes -----------------------------------------------------------------------------------


@cases_router.get(
    "/{case_id}/reconstruction",
    response_model=CaseReconstructionResponse,
    responses=error_responses(400, 404, 409, 422),
    summary="Overlapping exports of one conversation as a partial chronology (no content)",
)
def case_reconstruction(
    case_id: CaseIdPath,
    response: Response,
    svc: Svc,
    store: Store,
    file_id: FileIds = None,
    snapshot_id: Annotated[str | None, Query(pattern=DIGEST_ID_PATTERN)] = None,
) -> CaseReconstructionResponse:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    snapshot, _ = resolve_scope(
        case, snapshot_id, file_id, None, start=None, end=None, undated="include"
    )
    return CaseReconstructionResponse(
        snapshot=snapshot, result=build_reconstruction(svc, store, case, snapshot, file_id)
    )


def _storage_failed() -> ApiError:
    return ApiError(500, "internal_error", "Could not save the decision.")


@cases_router.post(
    "/{case_id}/reconstruction/decisions",
    status_code=201,
    response_model=ReconstructionDecision,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Join or separate message occurrences in the reconstruction (examiner assertion)",
)
def decide_reconstruction(
    case_id: CaseIdPath, body: ReconstructionDecisionRequest, svc: Svc, store: Store
) -> ReconstructionDecision:
    case = _get(store, case_id)
    keys = {(r.file_id, r.row_index) for r in body.refs}
    if len(keys) != len(body.refs):
        raise ApiError(422, "duplicate_refs", "A message is named more than once.")
    for r in body.refs:
        read = resolve_ref(svc, store, case, ArtifactRef.from_message_ref(r))
        if read.exhibit.artifact_kind != "message":
            raise ApiError(422, "not_a_message", "A reference is not a message.")
    current = {s.file_id: s for s in case_snapshot(case).sources}
    with store._lock:
        entries = read_decisions(store, case_id)
        live = [_decision(e, current) for e in entries if e.get("withdrawn_seq") is None]
        if any(
            x.state == "active"
            and x.kind == body.kind
            and {(r.file_id, r.row_index) for r in x.refs} == keys
            for x in live
        ):
            raise ApiError(409, "already_decided", "These messages already have this decision.")
        if len(entries) >= DECISIONS_MAX:
            raise ApiError(409, "decisions_full", "This case holds no more decisions.")
        refs = sorted(body.refs, key=lambda r: (int(r.file_id[1:]), r.row_index))
        decision_id = digest_id(
            {
                "kind": body.kind,
                "refs": [r.model_dump(mode="json") for r in refs],
                "n": len(entries),
            }
        )
        try:
            audit = store.record(
                case_id,
                "reconstruction_decided",
                decision_id=decision_id,
                decision_kind=body.kind,
                decision_basis=body.basis,
                file_ids=sorted({r.file_id for r in refs}, key=lambda f: int(f[1:])),
                n_refs=len(refs),
            )
        except OSError:
            raise _audit_failed() from None
        entry = {
            "decision_id": decision_id,
            "kind": body.kind,
            "refs": [r.model_dump(mode="json") for r in refs],
            "basis": body.basis,
            "declared_seq": audit["seq"],
        }
        try:
            _write_atomic(_decisions_path(store, case_id), json.dumps([*entries, entry]).encode())
        except OSError:
            raise _storage_failed() from None
    return _decision(entry, current)


@cases_router.delete(
    "/{case_id}/reconstruction/decisions/{decision_id}",
    status_code=204,
    responses=error_responses(400, 404, 500),
    summary="Withdraw a reconstruction decision (kept in the audit trail)",
)
def withdraw_reconstruction_decision(
    case_id: CaseIdPath, decision_id: DecisionIdPath, store: Store
) -> Response:
    _get(store, case_id)
    with store._lock:
        entries = read_decisions(store, case_id)
        entry = next(
            (
                e
                for e in entries
                if e["decision_id"] == decision_id and e.get("withdrawn_seq") is None
            ),
            None,
        )
        if entry is None:
            raise ApiError(404, "decision_not_found", "No active decision has that id.")
        try:
            rec = store.record(case_id, "reconstruction_withdrawn", decision_id=decision_id)
        except OSError:
            raise _audit_failed() from None
        entry["withdrawn_seq"] = rec["seq"]
        try:
            _write_atomic(_decisions_path(store, case_id), json.dumps(entries).encode())
        except OSError:
            raise _storage_failed() from None
    return Response(status_code=204)
