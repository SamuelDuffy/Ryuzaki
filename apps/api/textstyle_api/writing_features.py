"""Case writing-feature profile and its drilldown (roadmap Phase 09, handoff 1).

- `GET /v1/cases/{case_id}/writing-features`: a descriptive profile of the observable writing
  habits of one account / source / date scope, as an `AnalysisResult` (`writing_features`,
  `derived_measurement`) whose payload is a `WritingFeaturesPayload`. It states that it is
  descriptive only and that no comparable reference exists. It returns numbers, never text.
- `GET /v1/cases/{case_id}/writing-features/records`: the messages behind one feature row, as
  bounded metadata pages with each message's numerator and denominator. `snapshot_id` is
  required so a row and its table can never come from different snapshots. Message text is read
  one message at a time through the audited message view.

Measuring needs message text, so this route reads each exhibit's bytes (hash-checked) and keeps
no projection of it: the timeline's metadata projection cache is not used, because nothing
derived from text is kept between requests. Errors use the repository envelope; no label,
language or query value is echoed.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated

from fastapi import Query, Response
from textstyle_core.ingest import PARSER_VERSION
from textstyle_core.ingest.projection import PROJECTION_REVISION, coverage_counts
from textstyle_core.normalize import classify
from textstyle_core.reuse import find_reuse
from textstyle_core.schemas import EvidenceEvent, EvidenceScope
from textstyle_core.schemas.evidence import DIGEST_ID_PATTERN, digest_id
from textstyle_core.schemas.writing_features import (
    SENSITIVITY_VERSION,
    WRITING_FEATURES_FEATURE,
    Applicability,
    EligibilityPolicy,
    ReuseExclusionClass,
    SensitivityExclusion,
    SensitivityMode,
    SensitivityPolicy,
    SensitivitySlice,
    WritingFeaturesResult,
    WritingPolicy,
    WritingSensitivity,
)
from textstyle_core.writing_features import (
    ENABLED,
    INTERVAL_LEVEL,
    MIN_MESSAGES_PER_BLOCK,
    MIN_MESSAGES_PER_HALF,
    REPLICATES,
    SEED,
    THIN_BELOW,
    WRITING_FEATURES_REVISION,
    Observation,
    build_payload,
    feature_records,
    feature_spec,
    language_gate,
    observe,
)

from .audit import canonical, sha256_hex
from .cases import CaseIdPath, Store, _get, cases_router
from .errors import ApiError, error_responses
from .evidence_events import (
    _encode_cursor,
    _load,
    _Loaded,
    _sort_key,
    _status,
    check_availability,
    cursor_position,
    load_scope,
    resolve_scope,
)
from .reuse import REUSE_PARAMS, _scoped_messages, reuse_config
from .routes import Svc
from .transport import (
    EVIDENCE_PAGE_MAX,
    CaseWritingFeaturesResponse,
    CaseWritingFeaturesSensitivityResponse,
    WritingFeatureRecordsPage,
)

FileIds = Annotated[
    list[str] | None, Query(description="Exhibits to include (repeat); omit for all.")
]
AccountRefs = Annotated[
    list[str] | None, Query(description="Account refs to include (repeat); omit for all.")
]
Start = Annotated[datetime | None, Query(description="Inclusive UTC start (needs an offset).")]
End = Annotated[datetime | None, Query(description="Exclusive UTC end (needs an offset).")]
Policy = Annotated[
    EligibilityPolicy,
    Query(
        description="Which messages are measured: those the style pipeline would score, or "
        "every parsed message."
    ),
]
IncludeAssumed = Annotated[
    bool,
    Query(description="Let messages with an assumed time (zoneless, read as UTC) form halves."),
]
Language = Annotated[
    str | None,
    Query(
        pattern=r"^[a-z]{2,3}$",
        description="Declared language (ISO 639 code). Language-bound features need it; "
        "nothing is detected.",
    ),
]


Sensitivity = Annotated[
    SensitivityMode | None,
    Query(
        description="Optional, separately versioned sensitivity view: also return the profile "
        "recomputed without complete messages that carry verified reused passages. The baseline "
        "is unchanged by it."
    ),
]


@dataclass(frozen=True)
class _Measured:
    pairs: list[tuple[EvidenceEvent, Observation]]
    """In-scope eligible events with their observations, in evidence order."""
    n_parsed: int
    exclusions: Counter[str]
    in_scope: list[EvidenceEvent]


def _measure(
    available: Sequence[_Loaded], scope: EvidenceScope, eligibility: EligibilityPolicy
) -> _Measured:
    """Measure the in-scope messages of the readable exhibits. Text is used here and dropped."""
    pairs: list[tuple[EvidenceEvent, Observation]] = []
    exclusions: Counter[str] = Counter()
    in_scope: list[EvidenceEvent] = []
    for x in available:
        if x.parsed is None:
            continue
        raw = {m.index: m for m in x.parsed.messages}
        for e in x.events:
            if not scope.admits(e.ref.file_id, e.account.account_ref, e.timestamp):
                continue
            in_scope.append(e)
            m = raw[e.ref.row_index]
            if eligibility == "scoring_eligible":
                if not e.text.eligible:
                    exclusions[e.text.exclusion_reason or "excluded"] += 1
                    continue
                text = classify(m.text, m.speaker).text
            else:
                text = m.text
            pairs.append((e, observe(text, e.ref, e.account.account_ref, e.timestamp)))
    pairs.sort(key=lambda p: _sort_key(p[0]))
    return _Measured(pairs, len(in_scope), exclusions, in_scope)


@cases_router.get(
    "/{case_id}/writing-features",
    response_model=CaseWritingFeaturesSensitivityResponse | CaseWritingFeaturesResponse,
    responses=error_responses(400, 404, 409, 422),
    summary="Descriptive writing-feature profile of a scope (numbers only, no message text)",
)
def case_writing_features(
    case_id: CaseIdPath,
    response: Response,
    svc: Svc,
    store: Store,
    file_id: FileIds = None,
    account_ref: AccountRefs = None,
    start: Start = None,
    end: End = None,
    eligibility: Policy = "scoring_eligible",
    include_assumed: IncludeAssumed = False,
    language: Language = None,
    sensitivity: Sensitivity = None,
    snapshot_id: Annotated[str | None, Query(pattern=DIGEST_ID_PATTERN)] = None,
) -> CaseWritingFeaturesSensitivityResponse | CaseWritingFeaturesResponse:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    snapshot, scope = resolve_scope(
        case, snapshot_id, file_id, account_ref, start=start, end=end, undated="include"
    )
    loaded, available = load_scope(svc, store, case, scope, _load)
    measured = _measure(available, scope, eligibility)
    payload = build_payload(
        [o for _, o in measured.pairs],
        n_parsed_in_scope=measured.n_parsed,
        exclusions=measured.exclusions,
        policy=WritingPolicy(
            eligibility=eligibility, include_assumed_times=include_assumed, language=language
        ),
    )
    unavailable = len(loaded) - len(available)
    reasons = (("source_unavailable",) if unavailable else ()) + (
        ("no_eligible_messages",) if not measured.pairs else ()
    )
    result = WritingFeaturesResult.seal(
        feature=WRITING_FEATURES_FEATURE,
        feature_revision=WRITING_FEATURES_REVISION,
        case_id=case_id,
        snapshot_id=snapshot.snapshot_id,
        scope=scope,
        config_sha256=_config_sha256(
            payload.registry_version, eligibility, include_assumed, language
        ),
        status="insufficient" if not measured.pairs else "partial" if unavailable else "ready",
        reasons=reasons,
        observation_class="derived_measurement",
        coverage=coverage_counts(measured.in_scope, (x.n_unparsed for x in available)),
        payload=payload,
    )
    baseline = CaseWritingFeaturesResponse(
        snapshot=snapshot, sources=[_status(x) for x in loaded], result=result
    )
    if sensitivity is None:
        return baseline
    view = _sensitivity(
        available,
        scope,
        measured,
        WritingPolicy(
            eligibility=eligibility, include_assumed_times=include_assumed, language=language
        ),
    )
    return CaseWritingFeaturesSensitivityResponse(**dict(baseline), sensitivity=view)


_PRECEDENCE: tuple[ReuseExclusionClass, ...] = ("exact", "normalized", "near_copy", "template")


def _sensitivity(
    available: Sequence[_Loaded],
    scope: EvidenceScope,
    measured: _Measured,
    policy: WritingPolicy,
) -> WritingSensitivity:
    """The profile without complete messages that carry verified reused passages (Phase 03
    engine, same snapshot and scope). Text is used inside the reuse search and dropped."""
    events, texts, _ = _scoped_messages(
        available, lambda e: scope.admits(e.ref.file_id, e.account.account_ref, e.timestamp)
    )
    findings = find_reuse(texts, REUSE_PARAMS, None)
    del texts
    found: dict[int, set[str]] = {}
    for h in findings.hits:
        for doc in (h.a, h.b):
            found.setdefault(doc, set()).add(h.match_class)
    for g in findings.groups:
        if g.template:
            for o in g.occurrences:
                found.setdefault(o.doc, set()).add("template")
    reused: dict[tuple[str, int], ReuseExclusionClass] = {}
    for doc, classes in found.items():
        reused[(events[doc].ref.file_id, events[doc].ref.row_index)] = next(
            c for c in _PRECEDENCE if c in classes
        )
    kept = [(e, o) for e, o in measured.pairs if (e.ref.file_id, e.ref.row_index) not in reused]
    dropped = [
        (e, reused[(e.ref.file_id, e.ref.row_index)])
        for e, _ in measured.pairs
        if (e.ref.file_id, e.ref.row_index) in reused
    ]
    exclusions = Counter(measured.exclusions)
    if dropped:
        exclusions["verified_reuse"] += len(dropped)
    profile = build_payload(
        [o for _, o in kept],
        n_parsed_in_scope=measured.n_parsed,
        exclusions=exclusions,
        policy=policy,
    )
    cfg = reuse_config()
    w = findings.work
    sens_policy = SensitivityPolicy(
        reuse_revision=cfg.reuse_revision,
        near_copy_enabled=cfg.near_copy_enabled,
        reuse_partial=bool(w.partial_reasons),
        reuse_partial_reasons=tuple(w.partial_reasons),
    )
    by_account: dict[str | None, list[ReuseExclusionClass]] = {None: [c for _, c in dropped]}
    retained: dict[str | None, int] = {None: len(kept)}
    for e, _ in kept:
        retained[e.account.account_ref] = retained.get(e.account.account_ref, 0) + 1
    for e, c in dropped:
        by_account.setdefault(e.account.account_ref, []).append(c)
    accounts = sorted({e.account.account_ref for e, _ in measured.pairs})
    slices = tuple(_slice(a, retained.get(a, 0), by_account.get(a, [])) for a in (None, *accounts))
    return WritingSensitivity(
        policy=sens_policy,
        config_sha256=sha256_hex(
            canonical(
                {
                    "sensitivity": SENSITIVITY_VERSION,
                    "policy": sens_policy.model_dump(mode="json"),
                    "reuse": cfg.model_dump(mode="json"),
                    "baseline": _config_sha256(
                        profile.registry_version,
                        policy.eligibility,
                        policy.include_assumed_times,
                        policy.language,
                    ),
                }
            )
        ),
        slices=slices,
        profile=profile,
    )


def _slice(
    account_ref: str | None, n_retained: int, classes: Sequence[ReuseExclusionClass]
) -> SensitivitySlice:
    counts = Counter(classes)
    return SensitivitySlice(
        account_ref=account_ref,
        n_baseline_eligible=n_retained + len(classes),
        n_excluded=len(classes),
        n_retained=n_retained,
        exclusions=tuple(
            SensitivityExclusion(reuse_class=c, count=counts[c]) for c in _PRECEDENCE if counts[c]
        ),
    )


def _config_sha256(
    registry_version: str, eligibility: str, include_assumed: bool, language: str | None
) -> str:
    return sha256_hex(
        canonical(
            {
                "writing_features": WRITING_FEATURES_REVISION,
                "registry": registry_version,
                "features": [f"{f.name}:{f.version}" for f in ENABLED],
                "projection": PROJECTION_REVISION,
                "parser_version": PARSER_VERSION,
                "eligibility": eligibility,
                "include_assumed": include_assumed,
                "language": language,
                "thin_below": THIN_BELOW,
                "stability": [MIN_MESSAGES_PER_HALF, MIN_MESSAGES_PER_BLOCK, INTERVAL_LEVEL],
                "replicates": REPLICATES,
                "seed": SEED,
            }
        )
    )


@cases_router.get(
    "/{case_id}/writing-features/records",
    response_model=WritingFeatureRecordsPage,
    responses=error_responses(400, 404, 409, 422),
    summary="The messages behind a writing-feature row, as metadata pages (never message text)",
)
def case_writing_feature_records(
    case_id: CaseIdPath,
    response: Response,
    svc: Svc,
    store: Store,
    snapshot_id: Annotated[
        str,
        Query(
            pattern=DIGEST_ID_PATTERN,
            description="The snapshot of the profile being drilled into (409 if it changed).",
        ),
    ],
    feature: Annotated[str, Query(max_length=60, description="A feature row's name.")],
    applicability: Applicability = "applicable",
    file_id: FileIds = None,
    account_ref: AccountRefs = None,
    start: Start = None,
    end: End = None,
    eligibility: Policy = "scoring_eligible",
    language: Language = None,
    limit: Annotated[int, Query(ge=1, le=EVIDENCE_PAGE_MAX)] = 50,
    cursor: Annotated[str | None, Query(max_length=400)] = None,
) -> WritingFeatureRecordsPage:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    spec = feature_spec(feature)
    if spec is None:
        raise ApiError(422, "unknown_feature", "That feature is not part of the profile.")
    if language_gate(spec, language) is not None:
        raise ApiError(
            400,
            "feature_language_gate",
            "That feature needs a declared language its word list supports.",
        )
    snapshot, scope = resolve_scope(
        case, snapshot_id, file_id, account_ref, start=start, end=end, undated="include"
    )
    query = digest_id(
        {
            "scope": scope.digest(),
            "feature": feature,
            "applicability": applicability,
            "eligibility": eligibility,
            "language": language,
            "revision": WRITING_FEATURES_REVISION,
        }
    )
    position, c_availability = (
        (0, None) if cursor is None else cursor_position(cursor, snapshot.snapshot_id, query)
    )
    loaded, available = load_scope(svc, store, case, scope, _load)
    availability = check_availability(loaded, cursor, c_availability)
    measured = _measure(available, scope, eligibility)
    rows = [
        r
        for r in feature_records((o for _, o in measured.pairs), feature)
        if applicability == "all" or r.applicable == (applicability == "applicable")
    ]
    page = rows[position : position + limit]
    end_pos = position + len(page)
    return WritingFeatureRecordsPage(
        snapshot_id=snapshot.snapshot_id,
        scope=scope,
        feature=feature,
        eligibility=eligibility,
        applicability=applicability,
        sources=[_status(x) for x in loaded],
        records=page,
        n_records=len(rows),
        next_cursor=_encode_cursor(snapshot.snapshot_id, query, availability, end_pos)
        if end_pos < len(rows)
        else None,
    )
