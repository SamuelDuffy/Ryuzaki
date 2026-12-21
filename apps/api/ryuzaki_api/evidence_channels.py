"""Evidence channels of the scoped messages (roadmap Phase 07, case side; descriptive only).

`GET /v1/cases/{case_id}/evidence-channels`: for every message in the scope, which channels the
source states (eligible text, a known time, a resolved reply link in either direction, linked
media attachments) and the facts behind each, read from the same per-request projection as the
Timeline (`EvidenceEvent`: timestamp, reply link, text eligibility) and the same context reader
as the Thread view (RP06 attachments). Nothing is recomputed: the facts are those modules',
unchanged. Channels are never compared, weighted or combined; the result carries no similarity,
score, likelihood ratio or threshold (the Phase 07 fusion gate is unmet).

A bounded page of items (offset/limit) with an optional filter (messages that have, or lack, one
channel), plus the scope's per-channel counts and availability patterns. Metadata only: never
message text. Errors use the repository envelope. Refused while an ER07 review session is active
(not listed as session-safe).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from typing import Annotated, get_args

from fastapi import Query, Response
from ryuzaki_core.ingest import PARSER_VERSION
from ryuzaki_core.ingest.context_readers import CONTEXT_READER_VERSION
from ryuzaki_core.ingest.projection import PROJECTION_REVISION, coverage_counts
from ryuzaki_core.schemas import CaseSnapshot
from ryuzaki_core.schemas.context import AttachmentEntry
from ryuzaki_core.schemas.evidence import DIGEST_ID_PATTERN, EvidenceEvent
from ryuzaki_core.schemas.evidence_channels import (
    CHANNELS,
    EVIDENCE_CHANNELS_FEATURE,
    AttachmentSupport,
    ChannelCoverage,
    ChannelFilter,
    ChannelItem,
    ChannelName,
    ChannelState,
    ChannelStates,
    EvidenceChannelsPayload,
    EvidenceChannelsResult,
    PatternCount,
    StateCount,
)

from .audit import canonical, sha256_hex
from .cases import CaseIdPath, Store, _get, cases_router
from .context_views import _attachments, _exhibit
from .errors import ApiError, error_responses
from .evidence_events import _Loaded, _status, load_scope, resolve_scope, scoped_events
from .routes import Svc
from .timeline import AccountRefs, End, FileIds, Start, _cached_load
from .transport import EVIDENCE_PAGE_MAX, EvidenceSourceStatus, _Out

EVIDENCE_CHANNELS_REVISION = "1"
"""Bump when a channel rule changes."""

_ALL_STATES: tuple[ChannelState, ...] = get_args(ChannelState)
_PREFIX: dict[ChannelName, str] = {
    "lexical_text": "text_",
    "timing": "time_",
    "reply_structure": "repl",
    "media_attachments": "attachments_",
}


class CaseEvidenceChannelsResponse(_Out):
    """Channel availability of the scoped messages (metadata only, never message text)."""

    snapshot: CaseSnapshot
    sources: list[EvidenceSourceStatus]
    result: EvidenceChannelsResult


_RowKey = tuple[str, int]
_Media = tuple[AttachmentSupport, dict[_RowKey, list[AttachmentEntry]]]


def _media(store: Store, case_id: str, x: _Loaded) -> _Media:
    """The RP06 attachments the exhibit's context reader links to each message, by row."""
    ex = _exhibit(store, case_id, x)
    if ex.context is None:
        return ("context_unreadable" if ex.unreadable else "unsupported_by_reader"), {}
    linked: dict[_RowKey, list[AttachmentEntry]] = {}
    for _, a in _attachments(ex):
        if a.parent is not None:
            linked.setdefault((a.parent.file_id, a.parent.row_index), []).append(a)
    return "available", linked


def _replied_to(available: Sequence[_Loaded]) -> Counter[_RowKey]:
    """Resolved reply links per target message, over every event of the readable exhibits."""
    out: Counter[_RowKey] = Counter()
    for x in available:
        for e in x.events:
            if e.reply is not None and e.reply.target is not None:
                out[(e.reply.target.file_id, e.reply.target.row_index)] += 1
    return out


def _states(
    e: EvidenceEvent, n_received: int, support: AttachmentSupport, n_att: int
) -> ChannelStates:
    reply: ChannelState
    if e.reply is not None and e.reply.status == "resolved":
        reply = "reply_resolved"
    elif n_received:
        reply = "replied_to_only"
    elif e.reply is None:
        reply = "reply_not_stated"
    else:
        reply = "reply_ambiguous" if e.reply.status == "ambiguous" else "reply_target_missing"
    media: ChannelState
    if support == "unsupported_by_reader":
        media = "attachments_unsupported_by_reader"
    elif support == "context_unreadable":
        media = "attachments_context_unreadable"
    else:
        media = "attachments_linked" if n_att else "attachments_none_linked"
    return ChannelStates(
        lexical_text="text_eligible" if e.text.eligible else "text_excluded",
        timing="time_explicit"
        if e.timestamp.status == "explicit"
        else "time_assumed"
        if e.timestamp.status == "assumed"
        else "time_unknown",
        reply_structure=reply,
        media_attachments=media,
    )


def build_items(
    store: Store,
    case_id: str,
    available: Sequence[_Loaded],
    events: Sequence[EvidenceEvent],
) -> list[ChannelItem]:
    """Every scoped message with its channel facts, in the evidence order of `events`."""
    wanted = {e.ref.file_id for e in events}
    media = {
        x.source.file_id: _media(store, case_id, x) for x in available if x.source.file_id in wanted
    }
    received = _replied_to([x for x in available if x.source.file_id in wanted])
    items = []
    for e in events:
        support, linked = media[e.ref.file_id]
        key = (e.ref.file_id, e.ref.row_index)
        attachments = tuple(linked.get(key, ()))
        states = _states(e, received[key], support, len(attachments))
        items.append(
            ChannelItem(
                ref=e.ref,
                account=e.account,
                account_label=e.account_label,
                conversation=e.conversation,
                timestamp=e.timestamp,
                text=e.text,
                reply=e.reply,
                n_replies_received=received[key],
                attachment_support=support,
                attachments=attachments,
                states=states,
                available=states.available(),
            )
        )
    return items


def coverage(
    items: Sequence[ChannelItem],
) -> tuple[tuple[ChannelCoverage, ...], tuple[PatternCount, ...]]:
    """Per-channel state counts and the availability patterns of the scope."""
    rows = []
    for channel in CHANNELS:
        counts = Counter(i.states.get(channel) for i in items)
        states = tuple(
            StateCount(state=s, count=counts[s])
            for s in _ALL_STATES
            if s.startswith(_PREFIX[channel])
        )
        rows.append(
            ChannelCoverage(
                channel=channel,
                n_available=sum(channel in i.available for i in items),
                n_messages=len(items),
                states=states,
            )
        )
    patterns = Counter(i.available for i in items)
    ordered = sorted(
        patterns.items(), key=lambda kv: (-kv[1], -len(kv[0]), [CHANNELS.index(c) for c in kv[0]])
    )
    return tuple(rows), tuple(PatternCount(channels=p, count=n) for p, n in ordered)


@cases_router.get(
    "/{case_id}/evidence-channels",
    response_model=CaseEvidenceChannelsResponse,
    responses=error_responses(400, 404, 409, 422),
    summary="Which evidence channels each scoped message has (descriptive, no message text)",
)
def case_evidence_channels(
    case_id: CaseIdPath,
    response: Response,
    svc: Svc,
    store: Store,
    file_id: FileIds = None,
    account_ref: AccountRefs = None,
    start: Start = None,
    end: End = None,
    channel: Annotated[
        ChannelName | None, Query(description="List only messages that have or lack it.")
    ] = None,
    filter: Annotated[
        ChannelFilter | None, Query(description="`available` or `missing` (with `channel`).")
    ] = None,
    offset: Annotated[int, Query(ge=0, le=10_000_000)] = 0,
    limit: Annotated[int, Query(ge=1, le=EVIDENCE_PAGE_MAX)] = 50,
    snapshot_id: Annotated[str | None, Query(pattern=DIGEST_ID_PATTERN)] = None,
) -> CaseEvidenceChannelsResponse:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    snapshot, scope = resolve_scope(
        case, snapshot_id, file_id, account_ref, start=start, end=end, undated="include"
    )
    if (channel is None) != (filter is None):
        raise ApiError(400, "invalid_filter", "A channel filter needs both its channel and mode.")
    loaded, available = load_scope(svc, store, case, scope, _cached_load)
    events = scoped_events(available, scope)
    items = build_items(store, case_id, available, events)
    channels, patterns = coverage(items)
    picked = (
        items
        if channel is None
        else [i for i in items if (channel in i.available) == (filter == "available")]
    )
    page = tuple(picked[offset : offset + limit])
    unavailable = len(loaded) - len(available)
    unreadable_context = any(i.attachment_support == "context_unreadable" for i in items)
    reasons = tuple(
        r
        for r, on in (
            ("source_unavailable", unavailable),
            ("context_unreadable", unreadable_context),
        )
        if on
    )
    result = EvidenceChannelsResult.seal(
        feature=EVIDENCE_CHANNELS_FEATURE,
        feature_revision=EVIDENCE_CHANNELS_REVISION,
        case_id=snapshot.case_id,
        snapshot_id=snapshot.snapshot_id,
        scope=scope,
        config_sha256=sha256_hex(
            canonical(
                {
                    "evidence_channels": EVIDENCE_CHANNELS_REVISION,
                    "context_reader": CONTEXT_READER_VERSION,
                    "projection": PROJECTION_REVISION,
                    "parser_version": PARSER_VERSION,
                }
            )
        ),
        status="partial" if reasons else ("ready" if events else "insufficient"),
        reasons=reasons or (() if events else ("no_messages_in_scope",)),
        observation_class="observed_fact",
        coverage=coverage_counts(events, (x.n_unparsed for x in available)),
        evidence_refs=tuple(i.ref for i in page),
        payload=EvidenceChannelsPayload(
            n_messages=len(items),
            channels=channels,
            patterns=patterns,
            filter_channel=channel,
            filter=filter,
            n_items=len(picked),
            offset=min(offset, len(picked)),
            items=page,
        ),
    )
    return CaseEvidenceChannelsResponse(
        snapshot=snapshot, sources=[_status(x) for x in loaded], result=result
    )
