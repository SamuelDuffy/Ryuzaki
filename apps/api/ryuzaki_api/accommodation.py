"""Matched conversation windows for one dyad (roadmap ER08): EXPERIMENTAL, descriptive only.

- `GET /v1/cases/{case_id}/accommodation`: every ordered (focal, partner) account pair with an
  explicit reply link in the scoped exhibits, each with the rule that excluded it or with its
  windows built, and the coverage of the selection. `accommodation_windows` AnalysisResult.
- `GET /v1/cases/{case_id}/accommodation/dyad`: one dyad (needs `snapshot_id`): the rule
  trace, every matched and excluded explicit reply, the early and late windows with their
  source messages (focal reply, partner message, matched third-party control) and, per window
  and role, the pooled Phase 09 values of the protocol's four writing features.

The selection rules are Codex's (ported in `ryuzaki_core.accommodation`, parity-tested). Text
is read from the exhibit's hash-checked bytes, used in the request (exact equality, word count,
quote-marked lines, the Phase 09 extractors) and dropped: nothing derived from text other than
counts and feature values is returned, logged or kept. No difference, score, interval, test or
influence statement is computed; topic and exposure alternatives come with every result.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Hashable, Sequence
from dataclasses import dataclass, replace
from typing import Annotated

from fastapi import Query, Response
from pydantic import BaseModel, ConfigDict
from ryuzaki_core.accommodation import (
    ACCOMMODATION_REVISION,
    CONTROL_LENGTH_RATIO,
    DAY_SECONDS,
    MAX_WORDS,
    MIN_CONVERSATION_MESSAGES,
    MIN_GAP_DAYS,
    MIN_MATCHED_REPLIES,
    MIN_WORDS,
    QUOTE_PREFIXES,
    REPLIES_PER_WINDOW,
    DyadSelection,
    MatchedReply,
    Matching,
    Post,
    match_replies,
    message_exclusion,
    select_windows,
)
from ryuzaki_core.ingest import PARSER_VERSION
from ryuzaki_core.ingest.projection import PROJECTION_REVISION, coverage_counts
from ryuzaki_core.schemas import EvidenceEvent, EvidenceScope
from ryuzaki_core.schemas.accommodation import (
    ACCOMMODATION_FEATURE,
    FEATURES,
    AccommodationCoverage,
    AccommodationDyadPayload,
    AccommodationDyadResult,
    AccommodationPayload,
    AccommodationResult,
    AccommodationWindow,
    DyadExclusionReason,
    DyadSummary,
    ExcludedReply,
    FeatureValue,
    MatchedReplyRow,
    MessageExclusionReason,
    ReasonCount,
    ReplyExclusionReason,
    RuleCheck,
    SelectionRules,
    WindowMessage,
    WindowName,
)
from ryuzaki_core.schemas.evidence import DIGEST_ID_PATTERN, CaseSnapshot, digest_id
from ryuzaki_core.writing_features import feature_spec, language_gate, observe

from .audit import canonical, sha256_hex
from .cases import CaseIdPath, Store, _get, cases_router
from .errors import ApiError, error_responses
from .evidence_events import _Loaded, _status, load_scope, resolve_scope
from .routes import Svc
from .transport import EvidenceSourceStatus

FileIds = Annotated[
    list[str] | None, Query(description="Exhibits to include (repeat); omit for all.")
]
IncludeAssumed = Annotated[
    bool, Query(description="Also use times read as UTC from a zoneless source.")
]
Language = Annotated[
    str | None,
    Query(
        pattern=r"^[a-z]{2,3}$",
        description="Declared language (ISO 639 code) for the word-list feature; nothing is "
        "detected.",
    ),
]
Key = tuple[str, int]
"""(file_id, row_index): one message of the scope."""


class _Out(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class CaseAccommodationResponse(_Out):
    """ER08 dyads with explicit reply links and their selection status (EXPERIMENTAL)."""

    snapshot: CaseSnapshot
    sources: list[EvidenceSourceStatus]
    result: AccommodationResult


class CaseAccommodationDyadResponse(_Out):
    """One ER08 dyad: rule trace, matched replies and windows (EXPERIMENTAL)."""

    snapshot: CaseSnapshot
    sources: list[EvidenceSourceStatus]
    result: AccommodationDyadResult


@dataclass(frozen=True)
class _Message:
    event: EvidenceEvent
    text: str
    excluded: MessageExclusionReason | None


@dataclass(frozen=True)
class _Dyad:
    focal: str
    partner: str
    file_id: str
    focal_label: str
    partner_label: str
    replies: list[Key]
    """The focal account's explicit replies to the partner, in evidence order."""
    outcomes: dict[Key, ReplyExclusionReason | None]
    selection: DyadSelection | None
    """None when no reply was matched."""


@dataclass(frozen=True)
class _Built:
    messages: dict[Key, _Message]
    matching: Matching
    dyads: dict[tuple[str, str], _Dyad]


def _key(e: EvidenceEvent) -> Key:
    return (e.ref.file_id, e.ref.row_index)


def _rules(include_assumed: bool) -> SelectionRules:
    return SelectionRules(
        revision=ACCOMMODATION_REVISION,
        quote_prefixes=QUOTE_PREFIXES,
        min_words=MIN_WORDS,
        max_words=MAX_WORDS,
        min_conversation_messages=MIN_CONVERSATION_MESSAGES,
        control_length_ratio=CONTROL_LENGTH_RATIO,
        min_matched_replies=MIN_MATCHED_REPLIES,
        replies_per_window=REPLIES_PER_WINDOW,
        min_gap_days=MIN_GAP_DAYS,
        include_assumed=include_assumed,
    )


def _exclusion(e: EvidenceEvent, text: str, include_assumed: bool) -> MessageExclusionReason | None:
    ts = e.timestamp
    usable = ts.utc is not None and (ts.status == "explicit" or include_assumed)
    seconds = ts.utc.timestamp() if usable and ts.utc is not None else None
    conv = e.conversation.conversation_ref if e.conversation else None
    reason = message_exclusion(text, seconds, conv)
    if reason == "undated" and ts.status == "assumed":
        return "assumed_time"
    return reason


def _build(available: Sequence[_Loaded], include_assumed: bool) -> _Built:
    """Apply the message, reply and dyad rules to every readable exhibit in scope."""
    messages: dict[Key, _Message] = {}
    threads: dict[Hashable, dict[Hashable, Post]] = {}
    for x in available:
        if x.parsed is None:
            continue
        texts = {m.index: m.text for m in x.parsed.messages}
        for e in x.events:
            text = texts.get(e.ref.row_index, "")
            reason = _exclusion(e, text, include_assumed)
            messages[_key(e)] = _Message(e, text, reason)
            if reason is not None or e.conversation is None or e.timestamp.utc is None:
                continue
            target = e.reply.target if e.reply and e.reply.status == "resolved" else None
            parent = None if target is None else (target.file_id, target.row_index)
            threads.setdefault(e.conversation.conversation_ref, {})[_key(e)] = Post(
                _key(e), e.account.account_ref, e.timestamp.utc.timestamp(), text.strip(), parent
            )
    matching = match_replies(threads)
    dyads: dict[tuple[str, str], _Dyad] = {}
    for key, m in messages.items():
        e = m.event
        target = e.reply.target if e.reply and e.reply.status == "resolved" else None
        pmsg = messages.get((target.file_id, target.row_index)) if target else None
        if pmsg is None or pmsg.event.account.account_ref == e.account.account_ref:
            continue
        pair = (e.account.account_ref, pmsg.event.account.account_ref)
        d = dyads.setdefault(
            pair,
            _Dyad(*pair, e.ref.file_id, e.account_label, pmsg.event.account_label, [], {}, None),
        )
        d.replies.append(key)
        outcome: ReplyExclusionReason | None
        if m.excluded is not None:
            outcome = "focal_message_excluded"
        elif pmsg.excluded is not None:
            outcome = "partner_message_excluded"
        elif pmsg.event.conversation != e.conversation:
            outcome = "partner_in_other_conversation"
        else:
            found = matching.outcomes[key]
            outcome = None if found == "matched" else found
        d.outcomes[key] = outcome
    for pair, d in dyads.items():
        rows = matching.rows.get(pair)
        if rows:
            dyads[pair] = replace(d, selection=select_windows(rows))
    return _Built(messages, matching, dyads)


def _counts(values: Sequence[str | None]) -> tuple[ReasonCount, ...]:
    c = Counter(v for v in values if v is not None)
    return tuple(ReasonCount(reason=r, count=n) for r, n in sorted(c.items()))


def _excluded_by(d: _Dyad) -> DyadExclusionReason | None:
    if d.selection is None:
        return "no_matched_reply"
    return d.selection.excluded_by


def _summary(d: _Dyad) -> DyadSummary:
    excluded = _excluded_by(d)
    sel = d.selection
    return DyadSummary(
        dyad_id=digest_id({"file": d.file_id, "focal": d.focal, "partner": d.partner}),
        file_id=d.file_id,
        focal_account_ref=d.focal,
        focal_label=d.focal_label,
        partner_account_ref=d.partner,
        partner_label=d.partner_label,
        status="excluded" if excluded else "windows_built",
        excluded_by=excluded,
        n_explicit_replies=len(d.replies),
        n_matched_replies=0 if sel is None else len(sel.replies),
        replies_excluded=_counts(list(d.outcomes.values())),
        gap_days=None if sel is None or sel.gap_seconds is None else sel.gap_seconds / DAY_SECONDS,
    )


def _config(include_assumed: bool, language: str | None) -> str:
    return sha256_hex(
        canonical(
            {
                "rules": _rules(include_assumed).model_dump(mode="json"),
                "features": list(FEATURES),
                "language": language,
                "projection": PROJECTION_REVISION,
                "parser_version": PARSER_VERSION,
            }
        )
    )


def _scoped(
    case_id: str, snapshot_id: str | None, file_id: list[str] | None, svc: Svc, store: Store
) -> tuple[CaseSnapshot, EvidenceScope, list[_Loaded], list[_Loaded]]:
    case = _get(store, case_id)
    snapshot, scope = resolve_scope(
        case, snapshot_id, file_id, None, start=None, end=None, undated="include"
    )
    loaded, available = load_scope(svc, store, case, scope)
    return snapshot, scope, loaded, available


def _events(available: Sequence[_Loaded]) -> list[EvidenceEvent]:
    return [e for x in available for e in x.events]


@cases_router.get(
    "/{case_id}/accommodation",
    response_model=CaseAccommodationResponse,
    responses=error_responses(400, 404, 409, 422),
    summary="Experimental: dyads with explicit reply links and their matched-window status "
    "(no claim, no message text)",
)
def case_accommodation(
    case_id: CaseIdPath,
    response: Response,
    svc: Svc,
    store: Store,
    file_id: FileIds = None,
    include_assumed: IncludeAssumed = False,
    snapshot_id: Annotated[str | None, Query(pattern=DIGEST_ID_PATTERN)] = None,
) -> CaseAccommodationResponse:
    response.headers["Cache-Control"] = "no-store"
    snapshot, scope, loaded, available = _scoped(case_id, snapshot_id, file_id, svc, store)
    b = _build(available, include_assumed)
    summaries = sorted(
        (_summary(d) for d in b.dyads.values()),
        key=lambda s: (s.status != "windows_built", s.file_id, s.focal_label, s.partner_label),
    )
    coverage = AccommodationCoverage(
        n_messages=len(b.messages),
        n_messages_eligible=sum(m.excluded is None for m in b.messages.values()),
        messages_excluded=_counts([m.excluded for m in b.messages.values()]),
        n_explicit_replies=sum(s.n_explicit_replies for s in summaries),
        n_dyads_considered=len(summaries),
        n_dyads_windows_built=sum(s.status == "windows_built" for s in summaries),
        dyads_excluded=_counts([s.excluded_by for s in summaries]),
    )
    payload = AccommodationPayload(
        rules=_rules(include_assumed), coverage=coverage, dyads=tuple(summaries)
    )
    result = AccommodationResult.seal(
        feature=ACCOMMODATION_FEATURE,
        feature_revision=ACCOMMODATION_REVISION,
        case_id=case_id,
        snapshot_id=snapshot.snapshot_id,
        scope=scope,
        config_sha256=_config(include_assumed, None),
        status="ready" if summaries else "insufficient",
        reasons=() if summaries else ("no_explicit_replies",),
        observation_class="derived_measurement",
        coverage=coverage_counts(_events(available), tuple(x.n_unparsed for x in available)),
        evidence_refs=(),
        payload=payload,
    )
    return CaseAccommodationResponse(
        snapshot=snapshot, sources=[_status(x) for x in loaded], result=result
    )


def _trace(d: _Dyad | None) -> tuple[RuleCheck, ...]:
    n_explicit = 0 if d is None else len(d.replies)
    sel = None if d is None else d.selection
    n_matched = 0 if sel is None else len(sel.replies)
    failed = None if d is None else _excluded_by(d)
    order: list[tuple[str, float | None, float]] = [
        ("explicit_replies", float(n_explicit), 1.0),
        ("matched_replies", float(n_matched), 1.0),
        ("four_matched_replies", float(n_matched), float(MIN_MATCHED_REPLIES)),
        (
            "minimum_gap",
            None if sel is None or sel.gap_seconds is None else sel.gap_seconds / DAY_SECONDS,
            float(MIN_GAP_DAYS),
        ),
        (
            "distinct_texts",
            None if sel is None else sel.n_distinct_texts,
            float(3 * 2 * REPLIES_PER_WINDOW),
        ),
    ]
    stop = {
        "no_explicit_replies": "explicit_replies",
        "no_matched_reply": "matched_replies",
        "fewer_than_four_matched_replies": "four_matched_replies",
        "gap_below_minimum": "minimum_gap",
        "repeated_text": "distinct_texts",
        None: None,
    }[failed if d is not None else "no_explicit_replies"]
    out: list[RuleCheck] = []
    reached = True
    for rule, observed, required in order:
        if not reached:
            out.append(RuleCheck(rule=rule, state="not_reached"))
            continue
        state = "failed" if rule == stop else "passed"
        out.append(
            RuleCheck(
                rule=rule,
                state=state,
                observed=None if observed is None else float(observed),
                required=required,
            )
        )
        reached = state == "passed"
    return tuple(out)


def _features(
    b: _Built, windows: Sequence[tuple[WindowName, Sequence[MatchedReply]]], language: str | None
) -> tuple[FeatureValue, ...]:
    out: list[FeatureValue] = []
    for name, rows in windows:
        for role in ("focal", "partner", "control"):
            keys = [
                (r.focal if role == "focal" else r.parent if role == "partner" else r.control).key
                for r in rows
            ]
            obs = []
            for k in keys:
                m = b.messages[k]  # type: ignore[index]
                obs.append(
                    observe(m.text, m.event.ref, m.event.account.account_ref, m.event.timestamp)
                )
            for feature in FEATURES:
                spec = feature_spec(feature)
                assert spec is not None
                gate = language_gate(spec, language)
                num = sum(o.values[feature][0] for o in obs)
                den = sum(o.values[feature][1] for o in obs)
                missing = gate or (None if den > 0 else "not_applicable")
                out.append(
                    FeatureValue(
                        feature=feature,
                        units=spec.units[:60],
                        window=name,
                        role=role,
                        numerator=None if gate else num,
                        denominator=None if gate else den,
                        value=None if missing else num / den,
                        unavailable=missing,
                    )
                )
    return tuple(out)


def _window(
    b: _Built, name: WindowName, rows: Sequence[MatchedReply], first: int
) -> AccommodationWindow:
    msgs: list[WindowMessage] = []
    for i, r in enumerate(rows):
        for role, post in (("focal", r.focal), ("partner", r.parent), ("control", r.control)):
            e = b.messages[post.key].event  # type: ignore[index]
            assert e.conversation is not None
            msgs.append(
                WindowMessage(
                    role=role,
                    ref=e.ref,
                    account_ref=e.account.account_ref,
                    conversation_ref=e.conversation.conversation_ref,
                    timestamp=e.timestamp,
                    reply_index=first + i,
                )
            )
    return AccommodationWindow(
        window=name, messages=tuple(msgs), n_conversations=len({r.conversation for r in rows})
    )


@cases_router.get(
    "/{case_id}/accommodation/dyad",
    response_model=CaseAccommodationDyadResponse,
    responses=error_responses(400, 404, 409, 422),
    summary="Experimental: one dyad's rule trace, matched replies and windows with Phase 09 "
    "values (no claim, no message text)",
)
def case_accommodation_dyad(
    case_id: CaseIdPath,
    response: Response,
    svc: Svc,
    store: Store,
    snapshot_id: Annotated[str, Query(pattern=DIGEST_ID_PATTERN)],
    focal_account_ref: Annotated[
        str, Query(pattern=DIGEST_ID_PATTERN, description="The account that replies.")
    ],
    partner_account_ref: Annotated[
        str, Query(pattern=DIGEST_ID_PATTERN, description="The account replied to.")
    ],
    file_id: FileIds = None,
    include_assumed: IncludeAssumed = False,
    language: Language = None,
) -> CaseAccommodationDyadResponse:
    response.headers["Cache-Control"] = "no-store"
    snapshot, scope, loaded, available = _scoped(case_id, snapshot_id, file_id, svc, store)
    events = _events(available)
    owner = {e.account.account_ref: e for e in events}
    if focal_account_ref not in owner or partner_account_ref not in owner:
        raise ApiError(422, "unknown_account_ref", "A selected account is not in these exhibits.")
    if focal_account_ref == partner_account_ref:
        raise ApiError(400, "invalid_selection", "The focal and partner accounts must differ.")
    b = _build(available, include_assumed)
    d = b.dyads.get((focal_account_ref, partner_account_ref))
    if d is None:
        f, p = owner[focal_account_ref], owner[partner_account_ref]
        summary = DyadSummary(
            dyad_id=digest_id(
                {"file": f.ref.file_id, "focal": focal_account_ref, "partner": partner_account_ref}
            ),
            file_id=f.ref.file_id,
            focal_account_ref=focal_account_ref,
            focal_label=f.account_label,
            partner_account_ref=partner_account_ref,
            partner_label=p.account_label,
            status="excluded",
            excluded_by="no_explicit_replies",
            n_explicit_replies=0,
            n_matched_replies=0,
        )
    else:
        summary = _summary(d)
    sel = None if d is None else d.selection
    built = sel is not None and sel.excluded_by is None
    early = list(sel.early) if sel and built else []
    late = list(sel.late) if sel and built else []
    window_of: dict[int, WindowName] = {}
    if sel and built:
        n = len(sel.replies)
        for i in range(REPLIES_PER_WINDOW):
            window_of[i] = "early"
            window_of[n - 1 - i] = "late"
    replies = tuple(
        MatchedReplyRow(
            reply_index=i,
            window=window_of.get(i),
            conversation_ref=str(r.conversation),
            focal=b.messages[r.focal.key].event.ref,  # type: ignore[index]
            partner=b.messages[r.parent.key].event.ref,  # type: ignore[index]
            control=b.messages[r.control.key].event.ref,  # type: ignore[index]
            control_account_ref=r.control.account,
            focal_time=b.messages[r.focal.key].event.timestamp,  # type: ignore[index]
        )
        for i, r in enumerate(sel.replies if sel else ())
    )
    excluded = tuple(
        ExcludedReply(
            focal=b.messages[k].event.ref, reason=o, timestamp=b.messages[k].event.timestamp
        )
        for k, o in (d.outcomes.items() if d else ())
        if o is not None
    )
    windows: tuple[AccommodationWindow, ...] = ()
    features: tuple[FeatureValue, ...] = ()
    if sel and built:
        windows = (
            _window(b, "early", early, 0),
            _window(b, "late", late, len(sel.replies) - REPLIES_PER_WINDOW),
        )
        features = _features(b, (("early", early), ("late", late)), language)
    payload = AccommodationDyadPayload(
        rules=_rules(include_assumed),
        dyad=summary,
        trace=_trace(d),
        replies=replies,
        excluded_replies=excluded,
        windows=windows,
        features=features,
        language=language,
    )
    refs = tuple(m.ref for w in windows for m in w.messages)
    scoped = EvidenceScope.model_validate({**scope.model_dump(), "file_ids": (summary.file_id,)})
    result = AccommodationDyadResult.seal(
        feature=ACCOMMODATION_FEATURE,
        feature_revision=ACCOMMODATION_REVISION,
        case_id=case_id,
        snapshot_id=snapshot.snapshot_id,
        scope=scoped,
        config_sha256=_config(include_assumed, language),
        status="ready" if built else "insufficient",
        reasons=() if built else (summary.excluded_by or "no_explicit_replies",),
        observation_class="derived_measurement",
        coverage=coverage_counts(events, tuple(x.n_unparsed for x in available)),
        evidence_refs=refs,
        payload=payload,
    )
    return CaseAccommodationDyadResponse(
        snapshot=snapshot, sources=[_status(x) for x in loaded], result=result
    )
