"""Case text reuse (roadmap Phase 03, handoffs 1 and 2).

`GET /v1/cases/{case_id}/reuse`: verified exact, normalized and near-copy passages among the
messages of one scope of the case's current snapshot, as an `AnalysisResult`
(`text_reuse`, `algorithmic_candidate`) whose payload is a `ReusePayload`.

- Message text is read from the case's own bytes inside the request (the same parse path as
  the evidence routes), matched in memory and dropped. Nothing derived is stored or cached,
  so nothing outlives case retention, and no text is logged or returned: matches are
  `MessageRef`s with token-aligned spans into the parsed view. Reading a span's text goes
  through the audited message-view route.
- Reuse never feeds scoring: this route reads the case and writes nothing.
- `anchor_file_id` + `anchor_row_index` ask "find matches for this message": only pairs that
  involve that message are listed (same verification, versioning and labels as the full search).
  An anchor under the token floor gives `insufficient` (`anchor_below_index_floor`).

Errors use the repository envelope; no label, text or query value is echoed.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict
from datetime import datetime
from typing import Annotated, Any

from fastapi import Query, Response
from textstyle_core.ingest import PARSER_VERSION
from textstyle_core.ingest.projection import PROJECTION_REVISION, coverage_counts
from textstyle_core.reuse import (
    REUSE_REVISION,
    Findings,
    Group,
    Hit,
    ReuseParams,
    find_reuse,
    utf16_offset,
)
from textstyle_core.reuse.text import TextView
from textstyle_core.schemas import CoverageCount, EvidenceEvent, MessageRef, UndatedPolicy
from textstyle_core.schemas.evidence import DIGEST_ID_PATTERN, digest_id, exhibit_number
from textstyle_core.schemas.reuse import (
    REUSE_FEATURE,
    REUSE_GROUP_OCCURRENCES_MAX,
    REUSE_GROUPS_MAX,
    REUSE_PAIRS_MAX,
    ReuseConfig,
    ReuseFilters,
    ReuseFirstObserved,
    ReuseGroup,
    ReuseMatchClass,
    ReuseOccurrence,
    ReusePair,
    ReusePayload,
    ReuseResult,
    ReuseSpan,
    ReuseTemplateFilter,
    ReuseWork,
)

from .audit import canonical, sha256_hex
from .cases import CaseIdPath, Store, _get, cases_router
from .errors import ApiError, error_responses
from .evidence_events import _Loaded, _status, load_scope, resolve_scope
from .routes import Svc
from .transport import CaseReuseResponse

REUSE_PARAMS = ReuseParams()
"""The frozen operating point (docs/notes/03-content-reuse.md)."""
_ALL_CLASSES: tuple[ReuseMatchClass, ...] = ("exact", "normalized", "near_copy")


def reuse_config(params: ReuseParams = REUSE_PARAMS) -> ReuseConfig:
    p = asdict(params)
    near = p.pop("near_copy")
    return ReuseConfig(reuse_revision=REUSE_REVISION, near_copy_enabled=near, **p)


def _scoped_messages(
    available: Sequence[_Loaded], admits: Any
) -> tuple[list[EvidenceEvent], list[str], list[str]]:
    """Admitted events in source order, their parsed texts, and notes about the views."""
    events: list[EvidenceEvent] = []
    texts: list[str] = []
    notes: set[str] = set()
    for x in available:
        assert x.parsed is not None
        by_row = {m.index: m.text for m in x.parsed.messages}
        for e in x.events:
            if admits(e):
                events.append(e)
                texts.append(by_row[e.ref.row_index])
                if e.evidence_kind == "email_message":
                    notes.add("email_quotes_and_signatures_trimmed")
    order = sorted(
        range(len(events)),
        key=lambda i: (exhibit_number(events[i].ref.file_id), events[i].ref.row_index),
    )
    return [events[i] for i in order], [texts[i] for i in order], sorted(notes)


def _span(view: TextView, start: int, end: int) -> ReuseSpan:
    s, e = view.display_interval(start, end)
    return ReuseSpan(
        token_start=start,
        token_end=end,
        start=s,
        end=e,
        start_utf16=utf16_offset(view.display, s),
        end_utf16=utf16_offset(view.display, e),
    )


def _occurrence(
    f: Findings, events: Sequence[EvidenceEvent], doc: int, s: int, e: int
) -> ReuseOccurrence:
    ev = events[doc]
    return ReuseOccurrence(
        ref=ev.ref,
        account_ref=ev.account.account_ref,
        timestamp=ev.timestamp,
        span=_span(f.views[doc], s, e),
    )


def first_observed(occurrences: Sequence[ReuseOccurrence | EvidenceEvent]) -> ReuseFirstObserved:
    """Earliest explicit time among the occurrences; assumed and unknown times are counted
    apart and never decide it. Equal earliest explicit times are a tie."""
    explicit = [o for o in occurrences if o.timestamp.status == "explicit"]
    n_assumed = sum(o.timestamp.status == "assumed" for o in occurrences)
    n_undated = sum(o.timestamp.status == "unknown" for o in occurrences)
    if not explicit:
        return ReuseFirstObserved(
            state="none",
            utc=None,
            refs=(),
            n_explicit=0,
            n_assumed=n_assumed,
            n_undated=n_undated,
        )
    utc = min(o.timestamp.utc for o in explicit if o.timestamp.utc is not None)
    refs = tuple(dict.fromkeys(o.ref for o in explicit if o.timestamp.utc == utc))
    return ReuseFirstObserved(
        state="single" if len(refs) == 1 else "tied",
        utc=utc,
        refs=refs,
        n_explicit=len(explicit),
        n_assumed=n_assumed,
        n_undated=n_undated,
    )


def _group_id(g: Group, events: Sequence[EvidenceEvent]) -> str:
    return digest_id(
        {
            "key": g.key,
            "extent": g.extent,
            "refs": [events[o.doc].ref.model_dump(mode="json") for o in g.occurrences],
        }
    )


def _pair(
    f: Findings, events: Sequence[EvidenceEvent], h: Hit, template: bool, group_id: str | None
) -> ReusePair:
    left = _occurrence(f, events, h.a, h.a_start, h.a_end)
    right = _occurrence(f, events, h.b, h.b_start, h.b_end)
    return ReusePair(
        pair_id=digest_id(
            {
                "l": left.ref.model_dump(mode="json"),
                "r": right.ref.model_dump(mode="json"),
                "ls": [h.a_start, h.a_end],
                "rs": [h.b_start, h.b_end],
            }
        ),
        match_class=h.match_class,
        extent=h.extent,
        left=left,
        right=right,
        n_tokens_left=h.a_end - h.a_start,
        n_tokens_right=h.b_end - h.b_start,
        n_token_edits=h.edits,
        longest_exact_run=h.longest_exact_run,
        template=template,
        group_id=group_id,
        first_observed=first_observed((left, right)),
    )


def _group(f: Findings, events: Sequence[EvidenceEvent], g: Group, gid: str) -> ReuseGroup:
    listed = [
        _occurrence(f, events, o.doc, o.start, o.end)
        for o in g.occurrences[:REUSE_GROUP_OCCURRENCES_MAX]
    ]
    all_occ = [events[o.doc] for o in g.occurrences]
    return ReuseGroup(
        group_id=gid,
        match_class=g.match_class,
        extent=g.extent,
        n_tokens=g.n_tokens,
        template=g.template,
        template_basis=g.template_basis,
        pairs_enumerated=g.pairs_enumerated,
        occurrences=tuple(listed),
        n_occurrences=len(g.occurrences),
        occurrences_truncated=len(listed) < len(g.occurrences),
        n_sources=len({e.ref.file_id for e in all_occ}),
        n_accounts=len({e.account.account_ref for e in all_occ}),
        first_observed=first_observed(all_occ),
    )


def _keep_template(template: bool, policy: ReuseTemplateFilter) -> bool:
    return policy == "include" or (policy == "only") == template


def build_payload(
    f: Findings,
    events: Sequence[EvidenceEvent],
    filters: ReuseFilters,
    notes: Sequence[str],
    params: ReuseParams = REUSE_PARAMS,
) -> ReusePayload:
    gids = [_group_id(g, events) for g in f.groups]
    groups = [
        (g, gid)
        for g, gid in zip(f.groups, gids, strict=True)
        if g.match_class in filters.match_classes and _keep_template(g.template, filters.templates)
    ]
    groups.sort(key=lambda t: (-len(t[0].occurrences), -t[0].n_tokens, t[1]))
    hits = []
    for x, h in enumerate(f.hits):
        gx = f.hit_groups.get(x)
        template = gx is not None and f.groups[gx].template
        if h.match_class in filters.match_classes and _keep_template(template, filters.templates):
            hits.append((h, template, None if gx is None else gids[gx]))
    hits.sort(
        key=lambda t: (
            -max(t[0].a_end - t[0].a_start, t[0].b_end - t[0].b_start),
            t[0].edits,
            t[0].a,
            t[0].b,
            t[0].a_start,
        )
    )
    w = f.work
    work = ReuseWork(
        n_messages=w.n_messages,
        n_below_floor=w.n_below_floor,
        n_indexed=w.n_indexed,
        n_distinct_shingles=w.n_distinct_shingles,
        max_shingle_df=w.max_shingle_df,
        n_high_frequency_shingles=w.n_high_frequency_shingles,
        n_postings_skipped=w.n_postings_skipped,
        n_seed_pairs=w.n_seed_pairs,
        n_candidate_pairs=w.n_candidate_pairs,
        n_candidate_regions=w.n_candidate_regions,
        n_verified_hits=w.n_verified_hits,
        seed_budget_exhausted=w.seed_budget_exhausted,
        partial_recall=bool(w.partial_reasons),
        partial_reasons=w.partial_reasons,
    )
    listed_groups = tuple(_group(f, events, g, gid) for g, gid in groups[:REUSE_GROUPS_MAX])
    listed_pairs = tuple(_pair(f, events, h, t, gid) for h, t, gid in hits[:REUSE_PAIRS_MAX])
    return ReusePayload(
        view_notes=tuple(notes),
        config=reuse_config(params),
        filters=filters,
        work=work,
        groups=listed_groups,
        n_groups=len(groups),
        pairs=listed_pairs,
        n_pairs=len(hits),
        truncated=len(listed_groups) < len(groups) or len(listed_pairs) < len(hits),
    )


def _coverage(
    events: Sequence[EvidenceEvent], available: Sequence[_Loaded], work: ReuseWork
) -> tuple[CoverageCount, ...]:
    n = len(events)
    return (
        *coverage_counts(events, (x.n_unparsed for x in available)),
        CoverageCount(
            name="messages_below_index_floor",
            count=work.n_below_floor,
            unit="messages",
            denominator=n,
            denominator_name="events",
        ),
        CoverageCount(
            name="messages_indexed",
            count=work.n_indexed,
            unit="messages",
            denominator=n,
            denominator_name="events",
        ),
    )


def _anchor(
    events: Sequence[EvidenceEvent], file_id: str | None, row_index: int | None
) -> tuple[int | None, MessageRef | None]:
    if file_id is None and row_index is None:
        return None, None
    if file_id is None or row_index is None:
        raise ApiError(400, "invalid_anchor", "An anchor needs both its exhibit and its row.")
    for i, e in enumerate(events):
        if e.ref.file_id == file_id and e.ref.row_index == row_index:
            return i, e.ref
    raise ApiError(422, "anchor_not_in_scope", "The anchor message is not in this scope.")


@cases_router.get(
    "/{case_id}/reuse",
    response_model=CaseReuseResponse,
    responses=error_responses(400, 404, 409, 422),
    summary="Verified repeated or lightly edited passages in the case (refs and spans, no text)",
)
def case_reuse(
    case_id: CaseIdPath,
    response: Response,
    svc: Svc,
    store: Store,
    file_id: Annotated[
        list[str] | None, Query(description="Exhibits to include (repeat); omit for all.")
    ] = None,
    account_ref: Annotated[
        list[str] | None, Query(description="Account refs to include (repeat); omit for all.")
    ] = None,
    start: Annotated[
        datetime | None, Query(description="Inclusive UTC start (needs an offset).")
    ] = None,
    end: Annotated[
        datetime | None, Query(description="Exclusive UTC end (needs an offset).")
    ] = None,
    undated: Annotated[
        UndatedPolicy, Query(description="Undated messages: include, exclude, or only them.")
    ] = "include",
    match_class: Annotated[
        list[ReuseMatchClass] | None,
        Query(description="Match classes to list (repeat); omit for all."),
    ] = None,
    templates: Annotated[
        ReuseTemplateFilter,
        Query(description="Recurring templates: include, exclude, or only them."),
    ] = "include",
    anchor_file_id: Annotated[
        str | None, Query(max_length=8, description="Find matches for this message: exhibit.")
    ] = None,
    anchor_row_index: Annotated[
        int | None, Query(ge=0, le=10_000_000, description="... and its row index.")
    ] = None,
    snapshot_id: Annotated[str | None, Query(pattern=DIGEST_ID_PATTERN)] = None,
) -> CaseReuseResponse:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    snapshot, scope = resolve_scope(
        case, snapshot_id, file_id, account_ref, start=start, end=end, undated=undated
    )
    loaded, available = load_scope(svc, store, case, scope)
    events, texts, notes = _scoped_messages(
        available, lambda e: scope.admits(e.ref.file_id, e.account.account_ref, e.timestamp)
    )
    anchor_index, anchor_ref = _anchor(events, anchor_file_id, anchor_row_index)
    findings = find_reuse(texts, REUSE_PARAMS, anchor_index)
    anchor_short = (
        anchor_index is not None
        and len(findings.views[anchor_index].tokens) < REUSE_PARAMS.min_index_tokens
    )
    del texts  # text stays inside the request; only spans and refs leave
    classes = tuple(c for c in _ALL_CLASSES if match_class is None or c in match_class)
    filters = ReuseFilters(match_classes=classes, templates=templates, anchor=anchor_ref)
    payload = build_payload(findings, events, filters, notes)
    reasons: list[str] = []
    if len(loaded) > len(available):
        reasons.append("source_unavailable")
    reasons.extend(payload.work.partial_reasons)
    status: Any = "partial" if reasons else "ready"
    if payload.work.n_indexed < 2:
        status, reasons = "insufficient", [*reasons, "fewer_than_two_indexed_messages"]
    elif anchor_short:
        # The anchor is under the token floor: it is not searched, so "no matches" would be a
        # guess. Say so instead.
        status, reasons = "insufficient", [*reasons, "anchor_below_index_floor"]
    result = ReuseResult.seal(
        feature=REUSE_FEATURE,
        feature_revision=REUSE_REVISION,
        case_id=case_id,
        snapshot_id=snapshot.snapshot_id,
        scope=scope,
        config_sha256=sha256_hex(
            canonical(
                {
                    "reuse": payload.config.model_dump(mode="json"),
                    "projection": PROJECTION_REVISION,
                    "parser_version": PARSER_VERSION,
                }
            )
        ),
        status=status,
        reasons=tuple(reasons),
        observation_class="algorithmic_candidate",
        coverage=_coverage(events, available, payload.work),
        payload=payload,
    )
    return CaseReuseResponse(snapshot=snapshot, sources=[_status(x) for x in loaded], result=result)
