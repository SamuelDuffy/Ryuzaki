"""The shared citation resolver and originals-first gate (foundation "Citations and release gate").

Every assisted feature calls this module; none resolves or gates citations on its own:

- `resolve_citation(svc, store, case, raw)` resolves one cited ref (an `ArtifactRef`, or the raw
  JSON an agent or a stored result carried) in its case, against the exhibit's exact revision
  and the locator's position, through RP01's `case_manifest.resolve_ref` (same check order),
  then, for a derivative, against the RP04 derivative store or the RP07 preview store.
  A ref that does not resolve comes back `unavailable` with its reason (see
  `ryuzaki_core.schemas.citations`): stale, fabricated, cross-case and revoked refs alike.
- `opens(event, ref, view_ids)` says whether one audited `content_viewed` event showed the
  cited ORIGINAL: same exhibit, hash and parse revision, the locator's own view kind, and no
  derivative (a preview or a redacted copy is not the original).
- `citation_gate(svc, store, case, refs, after)` resolves every citation and counts which
  originals were opened in `after` (the trail after the feature's own start event; `None`:
  not started). Assisted interpretation may be shown only when `satisfied`.

The gate reads the audit trail, never client state (AI-3's mechanism, generalized here; lead
review calls it). Route: `POST /v1/cases/{id}/citations/resolve {citations, opened_since_seq}`
returns the `CitationGate` (metadata only, nothing recorded, `no-store`).
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from fastapi import Response
from pydantic import ValidationError
from ryuzaki_core.schemas.artifacts import (
    ArtifactRef,
    AudioRangeLocator,
    ImageLocator,
    MessageLocator,
    RecordLocator,
)
from ryuzaki_core.schemas.citations import (
    CitationGate,
    CitationGateBlock,
    CitationOpenKind,
    CitationUnavailableReason,
    ResolvedCitation,
)

from .audit import sha256_hex
from .case_manifest import ExhibitRead, resolve_ref
from .cases import CaseIdPath, CaseStore, Store, _get, cases_router
from .errors import ApiError, error_responses
from .routes import Services, Svc
from .transport_citations import CitationResolveIn

_REASON: dict[str, CitationUnavailableReason] = {
    "ref_other_case": "ref_other_case",
    "source_deleted": "source_deleted",
    "revision_incompatible": "revision_incompatible",
    "source_unavailable": "source_unavailable",
    "locator_unsupported": "locator_unsupported",
    "ref_not_found": "locator_out_of_range",
}

DETAIL: dict[CitationUnavailableReason, str] = {
    "ref_malformed": "The citation is not a valid reference.",
    "ref_other_case": "The citation belongs to another case.",
    "source_deleted": "The cited exhibit is no longer in the case.",
    "revision_incompatible": "The citation names another revision of this exhibit.",
    "source_unavailable": "The cited exhibit can't be read now.",
    "locator_unsupported": "The cited exhibit's reader has no position of that kind.",
    "locator_out_of_range": "The cited position is not in the exhibit.",
    "derivative_not_found": "The cited derivative is not kept for this exhibit revision.",
    "derivative_changed": "The cited derivative's bytes differ from the cited ones.",
    "derivative_not_approved": "The cited derivative is not approved by the examiner.",
    "derivative_revoked": "The cited derivative was revoked.",
}


def opens_with(ref: ArtifactRef) -> CitationOpenKind | None:
    """The audited view that shows a citation's original (by the locator: a derivative's
    position is cited, but the original is what is opened)."""
    loc = ref.locator
    if isinstance(loc, MessageLocator):
        return "evidence_message"
    if isinstance(loc, RecordLocator):
        return "artifact_record"
    if isinstance(loc, ImageLocator):
        return "artifact_image"  # the whole image is shown; a region is an overlay on it
    if isinstance(loc, AudioRangeLocator):
        return "artifact_audio"  # the whole recording is played; a range plays inside it
    return None  # page, video frame, whole file: no audited view of the original yet


class _Unavailable(Exception):
    def __init__(self, reason: CitationUnavailableReason) -> None:
        self.reason = reason


def _derivative(store: CaseStore, ref: ArtifactRef) -> None:
    """Check a cited derivative against the store that keeps it (raises `_Unavailable`)."""
    d = ref.derivative
    assert d is not None
    if d.kind == "preview":
        from .previews import preview_derivative_id

        base = ref.model_copy(update={"derivative": None})
        folder = store._case_dir(ref.case_id) / "derivatives" / "preview" / ref.file_id
        if d.derivative_id != preview_derivative_id(base):
            raise _Unavailable("derivative_not_found")
        try:
            meta = json.loads((folder / f"{d.derivative_id}.json").read_text(encoding="utf-8"))
            png = (folder / f"{d.derivative_id}.png").read_bytes()
        except (OSError, ValueError):
            raise _Unavailable("derivative_not_found") from None
        if meta.get("status") != "ready":
            raise _Unavailable("derivative_not_found")
        if meta.get("derivative_sha256") != d.derivative_sha256 or sha256_hex(png) != (
            d.derivative_sha256
        ):
            raise _Unavailable("derivative_changed")
        return
    from .derivatives import records

    rec = next(
        (
            r
            for r in records(store, ref.case_id)
            if r.derivative_id == d.derivative_id
            and r.kind == d.kind
            and (r.file_id, r.file_sha256, r.parse_revision)
            == (ref.file_id, ref.file_sha256, ref.parse_revision)
        ),
        None,
    )
    if rec is None:
        raise _Unavailable("derivative_not_found")
    if rec.status == "revoked":
        raise _Unavailable("derivative_revoked")
    if rec.derivative_sha256 != d.derivative_sha256:
        raise _Unavailable("derivative_changed")
    if rec.status != "approved":
        raise _Unavailable("derivative_not_approved")


def resolve_read(
    svc: Services, store: CaseStore, case: dict[str, Any], ref: ArtifactRef
) -> ExhibitRead:
    """The exhibit a citation resolves in, or `ApiError` with its reason as `code` (the RP01
    codes, plus the derivative reasons as 409)."""
    read = resolve_ref(svc, store, case, ref.model_copy(update={"derivative": None}))
    if ref.derivative is not None:
        try:
            _derivative(store, ref)
        except _Unavailable as e:
            raise ApiError(409, e.reason, DETAIL[e.reason]) from None
    return read


def resolve_citation(
    svc: Services,
    store: CaseStore,
    case: dict[str, Any],
    raw: ArtifactRef | Mapping[str, Any] | Any,
    index: int = 0,
) -> ResolvedCitation:
    """One citation, resolved now. Never raises for a bad citation: it is `unavailable`."""
    if isinstance(raw, ArtifactRef):
        ref = raw
    else:
        try:
            ref = ArtifactRef.model_validate(raw)
        except ValidationError:
            return _unavailable(index, None, "ref_malformed")
    try:
        read = resolve_read(svc, store, case, ref)
    except ApiError as e:
        return _unavailable(index, ref, _REASON.get(e.code) or _derivative_reason(e.code))
    return ResolvedCitation(
        index=index,
        artifact_id=ref.artifact_id(),
        ref=ref,
        status="available",
        artifact_kind=read.exhibit.artifact_kind,
        opens_with=opens_with(ref),
    )


def _derivative_reason(code: str) -> CitationUnavailableReason:
    if code in DETAIL:
        return code
    return "source_unavailable"


def _unavailable(
    index: int, ref: ArtifactRef | None, reason: CitationUnavailableReason
) -> ResolvedCitation:
    return ResolvedCitation(
        index=index,
        artifact_id=ref.artifact_id() if ref is not None else None,
        ref=ref,
        status="unavailable",
        reason=reason,
        detail=DETAIL[reason],
        opens_with=opens_with(ref) if ref is not None else None,
    )


# -- opening originals ------------------------------------------------------------------------


def view_ids(svc: Services, store: CaseStore, case: dict[str, Any], ref: ArtifactRef) -> set[str]:
    """The ids a view of the cited original can carry: the cited ref's own and, for a record,
    the same record as the artifact table refers to it (its locator with the reader's line,
    native id and time), which is the ref the detail view sends."""
    base = ref.model_copy(update={"derivative": None})
    ids = {base.artifact_id()}
    loc = ref.locator
    if isinstance(loc, RecordLocator):
        try:
            read = resolve_ref(svc, store, case, base)
        except ApiError:
            return ids
        e = read.records[loc.record_index]
        table = RecordLocator(
            record_index=e.record_index,
            source_line=e.source_line,
            native_record_id=e.native_record_id,
            native_time=e.native_time,
        )
        ids.add(base.model_copy(update={"locator": table}).artifact_id())
    return ids


def opens(e: Mapping[str, Any], ref: ArtifactRef, ids: set[str]) -> bool:
    """Whether one trail event is an audited view of the cited original."""
    if e.get("event") != "content_viewed" or e.get("derivative_id") is not None:
        return False  # a preview or a redacted copy is not the original
    if (e.get("file_id"), e.get("file_sha256"), e.get("parse_revision")) != (
        ref.file_id,
        ref.file_sha256,
        ref.parse_revision,
    ):
        return False
    kind = opens_with(ref)
    if kind is None or e.get("kind") != kind:
        return False
    if kind == "evidence_message":
        return e.get("row_index") == ref.locator.row_index  # type: ignore[union-attr]
    if kind == "artifact_record":
        return e.get("artifact_id") in ids
    return True  # an image or a recording: the whole original was shown


def citation_gate(
    svc: Services,
    store: CaseStore,
    case: dict[str, Any],
    refs: Sequence[ArtifactRef | Mapping[str, Any] | Any],
    after: Iterable[Mapping[str, Any]] | None,
) -> CitationGate:
    """Resolve every citation and count the originals opened in `after` (module docstring)."""
    events = list(after) if after is not None else None
    out: list[ResolvedCitation] = []
    for i, raw in enumerate(refs):
        c = resolve_citation(svc, store, case, raw, i)
        if events is not None and c.ref is not None:
            opened = c.status == "available" and c.opens_with is not None
            if opened:
                ids = view_ids(svc, store, case, c.ref)
                opened = any(opens(e, c.ref, ids) for e in events)
            c = c.model_copy(update={"opened": opened})
        out.append(c)
    n_available = sum(c.status == "available" for c in out)
    n_opened = sum(bool(c.opened) for c in out)
    blocked: CitationGateBlock | None = None
    if not out:
        blocked = "no_citations"
    elif n_available < len(out):
        blocked = "citation_unavailable"
    elif any(c.opens_with is None for c in out):
        blocked = "not_openable"
    elif n_opened < len(out):
        blocked = "originals_not_opened"
    return CitationGate(
        satisfied=blocked is None,
        blocked_by=blocked,
        n_cited=len(out),
        n_available=n_available,
        n_opened=n_opened,
        citations=out,
    )


def events_after(history: Sequence[Mapping[str, Any]], seq: int | None) -> list[Any] | None:
    """The trail events recorded after position `seq` (None: no start, nothing counts)."""
    if seq is None:
        return None
    return [e for e in history if int(e.get("seq", -1)) > seq]


# -- route ------------------------------------------------------------------------------------


@cases_router.post(
    "/{case_id}/citations/resolve",
    response_model=CitationGate,
    responses=error_responses(400, 404, 422),
    summary="Resolve cited refs in this case and say whether their originals were opened",
)
def resolve_citations(
    case_id: CaseIdPath, body: CitationResolveIn, response: Response, svc: Svc, store: Store
) -> CitationGate:
    """Metadata only: each citation's status, reason, position and opening view, and (with
    `opened_since_seq`) whether its original was viewed after that trail position. Nothing is
    recorded and no content is returned."""
    response.headers["Cache-Control"] = "no-store"
    with store._lock:
        case = _get(store, case_id)
        history = store.history(case_id) if body.opened_since_seq is not None else []
        return citation_gate(
            svc, store, case, body.citations, events_after(history, body.opened_since_seq)
        )
